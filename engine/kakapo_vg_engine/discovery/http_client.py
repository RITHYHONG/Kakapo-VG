"""SSRF-hardened HTTPS client and public URL validation for optional M9 online discovery."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from kakapo_vg_engine import __version__

ALLOWED_DISCOVERY_HOSTS: frozenset[str] = frozenset(
    {
        "www.googleapis.com",
        "www.youtube.com",
        "vimeo.com",
        "api.acoustid.org",
    }
)

MAX_URL_LENGTH = 2048
MAX_RESPONSE_BYTES = 512 * 1024  # 512 KiB safety cap per external API response
USER_AGENT = f"Kakapo-VG/{__version__} (Local-First Desktop Video Investigator)"

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
    }
)
_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (".local", ".localhost", ".internal", ".home.arpa")


@dataclass
class DiscoveryError(Exception):
    """Sanitized, typed exception raised by optional online discovery providers."""

    code: str
    message: str
    retryable: bool = False
    status_code: int = 400
    details: dict[str, Any] | None = None

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def _is_forbidden_ip(raw_host: str) -> bool:
    """Return True if raw_host parses as a non-global IP literal (loopback/private/link-local)."""
    host = raw_host.strip("[]")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return not addr.ipv4_mapped.is_global
    return not addr.is_global


def validate_public_https_url(raw_url: str) -> str:
    """Validate and normalize a public HTTPS URL, rejecting private/local/unsafe targets."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise DiscoveryError(
            "INVALID_URL",
            "Reference URL cannot be empty.",
            status_code=400,
        )
    if len(cleaned) > MAX_URL_LENGTH:
        raise DiscoveryError(
            "INVALID_URL",
            f"Reference URL exceeds the {MAX_URL_LENGTH}-character limit.",
            status_code=400,
        )
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in cleaned):
        raise DiscoveryError(
            "INVALID_URL",
            "Reference URL contains disallowed whitespace or control characters.",
            status_code=400,
        )

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme != "https":
        raise DiscoveryError(
            "UNSAFE_URL_SCHEME",
            "Only public https:// URLs are permitted for reference links.",
            status_code=400,
        )
    if parsed.username is not None or parsed.password is not None:
        raise DiscoveryError(
            "UNSAFE_URL_CREDENTIALS",
            "URLs containing embedded username or password credentials are not permitted.",
            status_code=400,
        )

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise DiscoveryError(
            "INVALID_URL",
            "Reference URL must include a valid public hostname.",
            status_code=400,
        )

    try:
        ascii_host = hostname.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise DiscoveryError(
            "INVALID_URL",
            "Reference URL hostname could not be normalized safely.",
            status_code=400,
        ) from exc

    if (
        ascii_host in _BLOCKED_HOSTNAMES
        or any(ascii_host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES)
        or _is_forbidden_ip(ascii_host)
    ):
        raise DiscoveryError(
            "PRIVATE_HOST_BLOCKED",
            "Localhost, private network, and non-public hosts are not permitted.",
            status_code=400,
        )

    # Reject bare single-label hostnames (e.g. intranet) that lack a public dot-separated domain
    is_ip = False
    try:
        ipaddress.ip_address(ascii_host.strip("[]"))
        is_ip = True
    except ValueError:
        pass
    if not is_ip and "." not in ascii_host:
        raise DiscoveryError(
            "INVALID_URL",
            "Reference URL must point to a fully qualified public domain.",
            status_code=400,
        )

    try:
        port = parsed.port
    except ValueError as exc:
        raise DiscoveryError(
            "INVALID_URL",
            "Reference URL contains an invalid port number.",
            status_code=400,
        ) from exc

    if port is not None and port != 443:
        raise DiscoveryError(
            "UNSAFE_URL_PORT",
            "Only standard HTTPS port 443 URLs are permitted.",
            status_code=400,
        )

    netloc = f"[{ascii_host}]" if ":" in ascii_host else ascii_host
    return urlunsplit(("https", netloc, parsed.path or "", parsed.query, ""))


class DiscoveryHttpClient:
    """Strict allowlisted HTTPS client with TLS verification, no redirects, and size caps."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self._transport = transport
        self._timeout_sec = timeout_sec

    @staticmethod
    def _assert_allowlisted(url: str) -> str:
        normalized = validate_public_https_url(url)
        host = (urlsplit(normalized).hostname or "").lower()
        if host not in ALLOWED_DISCOVERY_HOSTS:
            raise DiscoveryError(
                "DISCOVERY_HOST_NOT_ALLOWED",
                "Outbound discovery request targeted a host outside the verified API allowlist.",
                status_code=403,
            )
        return normalized

    def _read_bounded_json(self, response: httpx.Response) -> tuple[int, dict[str, Any]]:
        status = int(response.status_code)
        if 300 <= status < 400:
            raise DiscoveryError(
                "PROVIDER_REDIRECT_BLOCKED",
                "External discovery endpoint attempted an unsupported redirect.",
                retryable=False,
                status_code=502,
            )

        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                raise DiscoveryError(
                    "PROVIDER_RESPONSE_TOO_LARGE",
                    "External discovery response exceeded the 512 KiB safety limit.",
                    retryable=False,
                    status_code=502,
                )
            chunks.append(chunk)

        raw_bytes = b"".join(chunks)
        if not raw_bytes:
            return status, {}

        try:
            payload = httpx.Response(status_code=status, content=raw_bytes).json()
        except ValueError as exc:
            raise DiscoveryError(
                "PROVIDER_INVALID_RESPONSE",
                "External discovery endpoint returned malformed JSON.",
                retryable=True,
                status_code=502,
            ) from exc

        if not isinstance(payload, dict):
            raise DiscoveryError(
                "PROVIDER_INVALID_RESPONSE",
                "External discovery endpoint returned an unexpected JSON structure.",
                retryable=True,
                status_code=502,
            )
        return status, payload

    def get_json(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        safe_url = self._assert_allowlisted(url)
        req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if headers:
            req_headers.update(headers)

        try:
            with httpx.Client(
                verify=True,
                follow_redirects=False,
                timeout=httpx.Timeout(self._timeout_sec, connect=5.0),
                transport=self._transport,
            ) as client, client.stream(
                "GET", safe_url, params=params, headers=req_headers
            ) as response:
                return self._read_bounded_json(response)
        except DiscoveryError:
            raise
        except httpx.TimeoutException as exc:
            raise DiscoveryError(
                "PROVIDER_TIMEOUT",
                "External discovery request timed out. Local offline features remain unaffected.",
                retryable=True,
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise DiscoveryError(
                "NETWORK_UNAVAILABLE",
                "Unable to reach the external discovery service. Check your connection — "
                "all offline analysis remains available.",
                retryable=True,
                status_code=503,
            ) from exc

    def post_form_json(
        self,
        url: str,
        *,
        data: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        safe_url = self._assert_allowlisted(url)
        req_headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        if headers:
            req_headers.update(headers)

        try:
            with httpx.Client(
                verify=True,
                follow_redirects=False,
                timeout=httpx.Timeout(self._timeout_sec, connect=5.0),
                transport=self._transport,
            ) as client, client.stream(
                "POST", safe_url, data=data, headers=req_headers
            ) as response:
                return self._read_bounded_json(response)
        except DiscoveryError:
            raise
        except httpx.TimeoutException as exc:
            raise DiscoveryError(
                "PROVIDER_TIMEOUT",
                "External discovery request timed out. Local offline features remain unaffected.",
                retryable=True,
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise DiscoveryError(
                "NETWORK_UNAVAILABLE",
                "Unable to reach the external discovery service. Check your connection — "
                "all offline analysis remains available.",
                retryable=True,
                status_code=503,
            ) from exc
