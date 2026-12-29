"""Optional public metadata discovery providers: oEmbed, YouTube Data API v3, AcoustID v2."""

from __future__ import annotations

import html
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

from kakapo_vg_engine.discovery.http_client import (
    DiscoveryError,
    DiscoveryHttpClient,
    validate_public_https_url,
)

YOUTUBE_OEMBED_ENDPOINT = "https://www.youtube.com/oembed"
VIMEO_OEMBED_ENDPOINT = "https://vimeo.com/api/oembed.json"
YOUTUBE_SEARCH_ENDPOINT = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEOS_ENDPOINT = "https://www.googleapis.com/youtube/v3/videos"
ACOUSTID_LOOKUP_ENDPOINT = "https://api.acoustid.org/v2/lookup"

YOUTUBE_SEARCH_QUOTA_UNITS = 100
YOUTUBE_VIDEOS_QUOTA_UNITS = 1

_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_VIMEO_ID_RE = re.compile(r"^[0-9]{1,15}$")
_UUID_LIKE_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
_RFC3339_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2}))?$")

_YOUTUBE_HOSTS: frozenset[str] = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
)
_VIMEO_HOSTS: frozenset[str] = frozenset({"vimeo.com", "www.vimeo.com", "player.vimeo.com"})

_ACOUSTID_RATE_LOCK = threading.Lock()
_ACOUSTID_LAST_CALL_MONO = 0.0
_ACOUSTID_MIN_INTERVAL_SEC = 0.35


@dataclass(frozen=True)
class InspectedUrlResult:
    provider: str
    source_url: str
    title: str | None
    channel_or_author: str | None
    published_at: str | None
    metadata_fetched: bool
    metadata_note: str | None


@dataclass(frozen=True)
class DiscoveryHit:
    provider: str
    source_url: str
    title: str | None
    channel_or_author: str | None
    published_at: str | None
    score: float | None = None
    summary: str | None = None


def _clean_text(value: Any, *, max_len: int = 300) -> str | None:
    if not isinstance(value, str):
        return None
    unescaped = " ".join(html.unescape(value).split()).strip()
    if not unescaped:
        return None
    return unescaped[:max_len]


def extract_youtube_video_id(normalized_url: str) -> str | None:
    """Extract a validated 11-character YouTube video ID from standard YouTube URLs."""
    parsed = urlsplit(normalized_url)
    host = (parsed.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return None

    segments = [seg for seg in parsed.path.split("/") if seg]
    candidate: str | None = None
    if host == "youtu.be":
        candidate = segments[0] if segments else None
    elif segments and segments[0] == "watch":
        qs = parse_qs(parsed.query)
        vals = qs.get("v")
        candidate = vals[0] if vals else None
    elif len(segments) >= 2 and segments[0] in {"shorts", "embed", "live"}:
        candidate = segments[1]

    if candidate and _YOUTUBE_ID_RE.match(candidate):
        return candidate
    return None


def extract_vimeo_video_id(normalized_url: str) -> str | None:
    """Extract a validated numeric Vimeo video ID from standard Vimeo URLs."""
    parsed = urlsplit(normalized_url)
    host = (parsed.hostname or "").lower()
    if host not in _VIMEO_HOSTS:
        return None

    segments = [seg for seg in parsed.path.split("/") if seg]
    candidate: str | None = None
    if host == "player.vimeo.com" and len(segments) >= 2 and segments[0] == "video":
        candidate = segments[1]
    elif segments:
        candidate = segments[0]

    if candidate and _VIMEO_ID_RE.match(candidate):
        return candidate
    return None


def canonicalize_source_url(raw_url: str) -> tuple[str, str | None, str | None]:
    """Validate a public HTTPS URL and return (canonical_url, platform_kind, platform_video_id)."""
    normalized = validate_public_https_url(raw_url)
    yt_id = extract_youtube_video_id(normalized)
    if yt_id:
        return f"https://www.youtube.com/watch?v={yt_id}", "youtube", yt_id

    vimeo_id = extract_vimeo_video_id(normalized)
    if vimeo_id:
        return f"https://vimeo.com/{vimeo_id}", "vimeo", vimeo_id

    return normalized, None, None


def _map_youtube_error(status: int, payload: dict[str, Any]) -> DiscoveryError:
    raw_error_obj = payload.get("error")
    error_obj: dict[str, Any] = raw_error_obj if isinstance(raw_error_obj, dict) else {}
    reasons: set[str] = set()
    raw_errors = error_obj.get("errors")
    if isinstance(raw_errors, list):
        for item in raw_errors:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                reasons.add(item["reason"])
    raw_details = error_obj.get("details")
    if isinstance(raw_details, list):
        for item in raw_details:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                reasons.add(item["reason"])

    if status == 429 or "rateLimitExceeded" in reasons:
        return DiscoveryError(
            "PROVIDER_RATE_LIMITED",
            "YouTube Data API rate limit reached. Wait briefly before trying again.",
            retryable=True,
            status_code=429,
        )
    if reasons & {"quotaExceeded", "dailyLimitExceeded"}:
        return DiscoveryError(
            "YOUTUBE_QUOTA_EXCEEDED",
            "YouTube Data API daily project quota has been exhausted (search.list uses 100 "
            "units out of the 10,000-unit default daily pool). Local analysis remains unaffected.",
            retryable=False,
            status_code=429,
        )
    if reasons & {"keyInvalid", "API_KEY_INVALID", "badRequest"} and status in {400, 403}:
        return DiscoveryError(
            "YOUTUBE_INVALID_API_KEY",
            "YouTube Data API rejected the configured API key. Verify or replace it in "
            "Settings → Storage & Privacy.",
            retryable=False,
            status_code=401,
        )
    if "accessNotConfigured" in reasons:
        return DiscoveryError(
            "YOUTUBE_API_NOT_ENABLED",
            "YouTube Data API v3 is not enabled for the Google Cloud project owning this key.",
            retryable=False,
            status_code=403,
        )
    return DiscoveryError(
        "YOUTUBE_API_ERROR",
        f"YouTube Data API request failed (HTTP {status}).",
        retryable=status >= 500,
        status_code=502 if status >= 500 else 400,
    )


def inspect_reference_url(
    http_client: DiscoveryHttpClient,
    *,
    raw_url: str,
    fetch_metadata: bool = True,
    user_title: str | None = None,
    user_author: str | None = None,
    youtube_api_key: str | None = None,
) -> InspectedUrlResult:
    """Validate a user-supplied reference URL and optionally fetch allowlisted oEmbed metadata."""
    canonical_url, platform_kind, platform_id = canonicalize_source_url(raw_url)
    fallback_title = _clean_text(user_title)
    fallback_author = _clean_text(user_author)

    if not fetch_metadata:
        return InspectedUrlResult(
            provider="manual_url",
            source_url=canonical_url,
            title=fallback_title,
            channel_or_author=fallback_author,
            published_at=None,
            metadata_fetched=False,
            metadata_note="Attached manually offline without making any external network request.",
        )

    if platform_kind == "youtube" and platform_id:
        status, payload = http_client.get_json(
            YOUTUBE_OEMBED_ENDPOINT,
            params={"url": canonical_url, "format": "json"},
        )
        if status == 404:
            raise DiscoveryError(
                "SOURCE_URL_NOT_FOUND",
                "YouTube oEmbed reported that this video is unavailable, private, or removed.",
                retryable=False,
                status_code=404,
            )
        if status == 401 or status == 403:
            raise DiscoveryError(
                "SOURCE_METADATA_RESTRICTED",
                "YouTube restricted oEmbed metadata for this video. You can still save it "
                "manually without metadata lookup.",
                retryable=False,
                status_code=403,
            )
        if status != 200:
            raise DiscoveryError(
                "OEMBED_LOOKUP_FAILED",
                f"YouTube public oEmbed endpoint returned HTTP {status}.",
                retryable=status >= 500,
                status_code=502,
            )

        # Deliberately ignore raw `html` iframe embeds from oEmbed responses (XSS prevention)
        title = _clean_text(payload.get("title")) or fallback_title
        author = _clean_text(payload.get("author_name")) or fallback_author
        published_at: str | None = None
        note = "Public metadata fetched via YouTube oEmbed (no API key required)."

        # Optional 1-unit YouTube Data API videos.list enrichment for publishedAt when key provided
        if youtube_api_key and youtube_api_key.strip():
            try:
                v_status, v_payload = http_client.get_json(
                    YOUTUBE_VIDEOS_ENDPOINT,
                    params={"part": "snippet", "id": platform_id},
                    headers={"X-goog-api-key": youtube_api_key.strip()},
                )
                if v_status == 200 and isinstance(v_payload.get("items"), list):
                    first_item = v_payload["items"][0] if v_payload["items"] else None
                    if isinstance(first_item, dict) and isinstance(first_item.get("snippet"), dict):
                        snippet = first_item["snippet"]
                        published_at = _clean_text(snippet.get("publishedAt"), max_len=64)
                        title = _clean_text(snippet.get("title")) or title
                        author = _clean_text(snippet.get("channelTitle")) or author
                        note = (
                            "Public metadata fetched via YouTube oEmbed and enriched via "
                            "YouTube Data API v3 videos.list (1 quota unit)."
                        )
            except DiscoveryError:
                # Non-fatal: retain successful oEmbed metadata
                pass

        return InspectedUrlResult(
            provider="youtube_oembed",
            source_url=canonical_url,
            title=title,
            channel_or_author=author,
            published_at=published_at,
            metadata_fetched=True,
            metadata_note=note,
        )

    if platform_kind == "vimeo" and platform_id:
        status, payload = http_client.get_json(
            VIMEO_OEMBED_ENDPOINT,
            params={"url": canonical_url},
        )
        if status == 404:
            raise DiscoveryError(
                "SOURCE_URL_NOT_FOUND",
                "Vimeo oEmbed reported that this video is unavailable or removed.",
                retryable=False,
                status_code=404,
            )
        if status in {401, 403}:
            raise DiscoveryError(
                "SOURCE_METADATA_RESTRICTED",
                "Vimeo restricted public oEmbed metadata for this video (private or "
                "domain-locked).",
                retryable=False,
                status_code=403,
            )
        if status != 200:
            raise DiscoveryError(
                "OEMBED_LOOKUP_FAILED",
                f"Vimeo public oEmbed endpoint returned HTTP {status}.",
                retryable=status >= 500,
                status_code=502,
            )

        title = _clean_text(payload.get("title")) or fallback_title
        author = _clean_text(payload.get("author_name")) or fallback_author
        published_at = _clean_text(payload.get("upload_date"), max_len=64)
        return InspectedUrlResult(
            provider="vimeo_oembed",
            source_url=canonical_url,
            title=title,
            channel_or_author=author,
            published_at=published_at,
            metadata_fetched=True,
            metadata_note="Public metadata fetched via Vimeo oEmbed (no API key required).",
        )

    # Never scrape arbitrary websites (SSRF & ToS compliance per PROJECT_SPEC Section 9)
    return InspectedUrlResult(
        provider="manual_url",
        source_url=canonical_url,
        title=fallback_title,
        channel_or_author=fallback_author,
        published_at=None,
        metadata_fetched=False,
        metadata_note=(
            "Automatic public oEmbed metadata is supported for YouTube and Vimeo URLs only. "
            "Saved cleanly as a manual reference URL without scraping the destination page."
        ),
    )


def search_youtube_metadata(
    http_client: DiscoveryHttpClient,
    *,
    api_key: str,
    query: str,
    max_results: int = 5,
    published_before: str | None = None,
    published_after: str | None = None,
) -> list[DiscoveryHit]:
    """Search public YouTube video metadata via YouTube Data API v3 search.list (100 units)."""
    clean_key = api_key.strip()
    if not clean_key:
        raise DiscoveryError(
            "API_KEY_NOT_CONFIGURED",
            "Configure a YouTube Data API v3 key in Settings → Storage & Privacy first.",
            status_code=400,
        )
    clean_query = " ".join(query.split()).strip()
    if not clean_query:
        raise DiscoveryError(
            "INVALID_QUERY",
            "Enter keywords to search public YouTube metadata.",
            status_code=400,
        )

    bounded_max = max(1, min(10, int(max_results)))
    params: dict[str, str] = {
        "part": "snippet",
        "type": "video",
        "q": clean_query[:256],
        "maxResults": str(bounded_max),
    }
    if published_before and published_before.strip():
        pb = published_before.strip()
        if not _RFC3339_RE.match(pb):
            raise DiscoveryError(
                "INVALID_DATE_FILTER",
                "published_before must be an ISO-8601 date or RFC 3339 timestamp.",
                status_code=400,
            )
        params["publishedBefore"] = pb if "T" in pb else f"{pb}T23:59:59Z"

    if published_after and published_after.strip():
        pa = published_after.strip()
        if not _RFC3339_RE.match(pa):
            raise DiscoveryError(
                "INVALID_DATE_FILTER",
                "published_after must be an ISO-8601 date or RFC 3339 timestamp.",
                status_code=400,
            )
        params["publishedAfter"] = pa if "T" in pa else f"{pa}T00:00:00Z"

    # Send API key strictly in X-goog-api-key header (never query string) to avoid URL leakage
    status, payload = http_client.get_json(
        YOUTUBE_SEARCH_ENDPOINT,
        params=params,
        headers={"X-goog-api-key": clean_key},
    )
    if status != 200:
        raise _map_youtube_error(status, payload)

    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return []

    hits: list[DiscoveryHit] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        id_obj = item.get("id")
        snippet = item.get("snippet")
        if not isinstance(id_obj, dict) or not isinstance(snippet, dict):
            continue
        vid_id = id_obj.get("videoId")
        if not isinstance(vid_id, str) or not _YOUTUBE_ID_RE.match(vid_id) or vid_id in seen_ids:
            continue
        seen_ids.add(vid_id)
        hits.append(
            DiscoveryHit(
                provider="youtube_data_api",
                source_url=f"https://www.youtube.com/watch?v={vid_id}",
                title=_clean_text(snippet.get("title")),
                channel_or_author=_clean_text(snippet.get("channelTitle")),
                published_at=_clean_text(snippet.get("publishedAt"), max_len=64),
                score=None,
                summary=_clean_text(snippet.get("description"), max_len=240),
            )
        )
    return hits


def _throttle_acoustid(min_interval_sec: float) -> None:
    """Enforce AcoustID's official <= 3 requests/second client spacing."""
    global _ACOUSTID_LAST_CALL_MONO
    if min_interval_sec <= 0.0:
        return
    with _ACOUSTID_RATE_LOCK:
        now = time.monotonic()
        wait = (_ACOUSTID_LAST_CALL_MONO + min_interval_sec) - now
        if wait > 0.0:
            time.sleep(wait)
        _ACOUSTID_LAST_CALL_MONO = time.monotonic()


def lookup_acoustid_recording(
    http_client: DiscoveryHttpClient,
    *,
    api_key: str,
    duration_seconds: float,
    encoded_fingerprint: str,
    min_score: float = 0.5,
    min_interval_sec: float = _ACOUSTID_MIN_INTERVAL_SEC,
) -> list[DiscoveryHit]:
    """Query AcoustID v2 API using a compressed Chromaprint fingerprint (non-commercial tier)."""
    clean_key = api_key.strip()
    if not clean_key:
        raise DiscoveryError(
            "API_KEY_NOT_CONFIGURED",
            "Configure an AcoustID API key in Settings → Storage & Privacy first.",
            status_code=400,
        )
    clean_fp = encoded_fingerprint.strip()
    if not clean_fp:
        raise DiscoveryError(
            "MISSING_AUDIO_FINGERPRINT",
            "Compressed Chromaprint fingerprint is unavailable for this video.",
            status_code=400,
        )

    _throttle_acoustid(min_interval_sec)

    status, payload = http_client.post_form_json(
        ACOUSTID_LOOKUP_ENDPOINT,
        data={
            "client": clean_key,
            "duration": str(max(1, int(round(duration_seconds)))),
            "fingerprint": clean_fp,
            "meta": "recordings recordingids",
        },
    )
    if status == 429:
        raise DiscoveryError(
            "PROVIDER_RATE_LIMITED",
            "AcoustID rate limit exceeded (limit: 3 requests/second). Wait briefly before "
            "retrying.",
            retryable=True,
            status_code=429,
        )

    api_status = payload.get("status")
    if status != 200 or api_status == "error":
        raw_err = payload.get("error")
        err_obj: dict[str, Any] = raw_err if isinstance(raw_err, dict) else {}
        err_code = err_obj.get("code")
        if err_code == 4:
            raise DiscoveryError(
                "ACOUSTID_INVALID_API_KEY",
                "AcoustID rejected the configured application API key. Verify or replace it in "
                "Settings → Storage & Privacy.",
                retryable=False,
                status_code=401,
            )
        if err_code == 14:
            raise DiscoveryError(
                "PROVIDER_RATE_LIMITED",
                "AcoustID throttled this request (too_many_requests). Wait briefly before "
                "retrying.",
                retryable=True,
                status_code=429,
            )
        raise DiscoveryError(
            "ACOUSTID_LOOKUP_ERROR",
            f"AcoustID lookup failed (HTTP {status}).",
            retryable=status >= 500,
            status_code=502 if status >= 500 else 400,
        )

    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []

    hits: list[DiscoveryHit] = []
    seen_urls: set[str] = set()
    for res in raw_results:
        if not isinstance(res, dict):
            continue
        raw_score = res.get("score")
        score = float(raw_score) if isinstance(raw_score, (int, float)) else 0.0
        if score < min_score:
            continue
        track_id = res.get("id")
        recordings = res.get("recordings")
        added_recording = False
        if isinstance(recordings, list):
            for rec in recordings:
                if not isinstance(rec, dict):
                    continue
                mbid = rec.get("id")
                if not isinstance(mbid, str) or not _UUID_LIKE_RE.match(mbid):
                    continue
                url = f"https://musicbrainz.org/recording/{mbid}"
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                artists_list: list[str] = []
                raw_artists = rec.get("artists")
                if isinstance(raw_artists, list):
                    for art in raw_artists:
                        if isinstance(art, dict):
                            name = _clean_text(art.get("name"), max_len=120)
                            if name:
                                artists_list.append(name)
                artist_str = ", ".join(artists_list) if artists_list else None
                title = _clean_text(rec.get("title")) or f"MusicBrainz Recording {mbid[:8]}"
                hits.append(
                    DiscoveryHit(
                        provider="acoustid",
                        source_url=url,
                        title=title,
                        channel_or_author=artist_str,
                        published_at=None,
                        score=round(min(1.0, max(0.0, score)), 4),
                        summary=(
                            f"AcoustID acoustic fingerprint match ({score * 100:.1f}% score) "
                            "linked to public MusicBrainz recording metadata."
                        ),
                    )
                )
                added_recording = True

        if not added_recording and isinstance(track_id, str) and _UUID_LIKE_RE.match(track_id):
            url = f"https://acoustid.org/track/{track_id}"
            if url not in seen_urls:
                seen_urls.add(url)
                hits.append(
                    DiscoveryHit(
                        provider="acoustid",
                        source_url=url,
                        title=f"AcoustID Track {track_id[:8]}",
                        channel_or_author=None,
                        published_at=None,
                        score=round(min(1.0, max(0.0, score)), 4),
                        summary=(
                            f"AcoustID acoustic fingerprint match ({score * 100:.1f}% score); "
                            "no MusicBrainz recording metadata attached."
                        ),
                    )
                )

    hits.sort(key=lambda h: h.score or 0.0, reverse=True)
    return hits[:10]
