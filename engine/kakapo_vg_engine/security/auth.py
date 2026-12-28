"""Loopback IPC authentication and anti-DNS-rebinding guards."""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from kakapo_vg_engine.contracts.schemas import ApiEnvelope, ApiError

TOKEN_HEADER = "X-KakapoVG-Token"  # noqa: S105
REQUEST_ID_HEADER = "X-Request-ID"
CORRELATION_ID_HEADER = "X-Correlation-ID"

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost"})


def verify_token_constant_time(provided: str | None, expected: str) -> bool:
    """Compare bearer token in constant time to resist timing side channels."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def is_valid_loopback_host_header(host_header: str | None, expected_port: int | None) -> bool:
    """Reject non-loopback Host headers to mitigate DNS rebinding attacks."""
    if not host_header:
        return False
    normalized = host_header.strip().lower()
    host_only, sep, port_str = normalized.partition(":")
    if host_only not in LOOPBACK_HOSTS:
        return False
    if expected_port is not None and expected_port > 0:
        if not sep:
            return False
        try:
            return int(port_str) == expected_port
        except ValueError:
            return False
    return True


def build_auth_middleware(
    expected_token: str,
    bound_port_getter: Callable[[], int | None],
    allow_test_client: bool = False,
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """Enforce loopback-only client IP, valid Host header, and X-KakapoVG-Token on ALL routes."""

    async def auth_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or "unknown"
        correlation_id = request.headers.get(CORRELATION_ID_HEADER) or request_id

        client_host = request.client.host if request.client else None
        allowed_clients = {"127.0.0.1"}
        if allow_test_client:
            allowed_clients.add("testclient")

        if client_host not in allowed_clients:
            envelope = ApiEnvelope[None](
                ok=False,
                request_id=request_id,
                correlation_id=correlation_id,
                operation="security.guard",
                error=ApiError(
                    code="FORBIDDEN_ORIGIN",
                    message="Local engine accepts loopback connections only.",
                    retryable=False,
                ),
            )
            return JSONResponse(status_code=403, content=envelope.model_dump())

        bound_port = bound_port_getter()
        host_header = request.headers.get("host")
        if not (allow_test_client and host_header == "testserver") and (
            not is_valid_loopback_host_header(host_header, bound_port)
        ):
                envelope = ApiEnvelope[None](
                    ok=False,
                    request_id=request_id,
                    correlation_id=correlation_id,
                    operation="security.guard",
                    error=ApiError(
                        code="INVALID_HOST_HEADER",
                        message="Request Host header is not authorized for local IPC.",
                        retryable=False,
                    ),
                )
                return JSONResponse(status_code=403, content=envelope.model_dump())

        provided_token = request.headers.get(TOKEN_HEADER)
        if not verify_token_constant_time(provided_token, expected_token):
            envelope = ApiEnvelope[None](
                ok=False,
                request_id=request_id,
                correlation_id=correlation_id,
                operation="security.auth",
                error=ApiError(
                    code="UNAUTHORIZED",
                    message="Missing or invalid local IPC authentication token.",
                    retryable=False,
                ),
            )
            return JSONResponse(status_code=401, content=envelope.model_dump())

        return await call_next(request)

    return auth_middleware
