"""Optional, strictly opt-in online source discovery modules (M9)."""

from kakapo_vg_engine.discovery.http_client import (
    ALLOWED_DISCOVERY_HOSTS,
    DiscoveryError,
    DiscoveryHttpClient,
    validate_public_https_url,
)
from kakapo_vg_engine.discovery.providers import (
    YOUTUBE_SEARCH_QUOTA_UNITS,
    YOUTUBE_VIDEOS_QUOTA_UNITS,
    DiscoveryHit,
    InspectedUrlResult,
    canonicalize_source_url,
    extract_vimeo_video_id,
    extract_youtube_video_id,
    inspect_reference_url,
    lookup_acoustid_recording,
    search_youtube_metadata,
)

__all__ = [
    "ALLOWED_DISCOVERY_HOSTS",
    "DiscoveryError",
    "DiscoveryHit",
    "DiscoveryHttpClient",
    "InspectedUrlResult",
    "YOUTUBE_SEARCH_QUOTA_UNITS",
    "YOUTUBE_VIDEOS_QUOTA_UNITS",
    "canonicalize_source_url",
    "extract_vimeo_video_id",
    "extract_youtube_video_id",
    "inspect_reference_url",
    "lookup_acoustid_recording",
    "search_youtube_metadata",
    "validate_public_https_url",
]
