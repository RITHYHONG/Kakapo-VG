"""Local versioned vector indexing engine (USearch backend + swappable protocol)."""

from kakapo_vg_engine.indexing.backend import (
    USearchBackend,
    VectorIndexBackend,
    VectorSearchHit,
)
from kakapo_vg_engine.indexing.manager import (
    IndexBackupReport,
    IndexManagerError,
    IndexRebuildResult,
    IndexStatusReport,
    IndexVerifyReport,
    LibrarySearchResult,
    LibraryVideoMatch,
    VideoIndexResult,
    VisualIndexManager,
)

__all__ = [
    "IndexBackupReport",
    "IndexManagerError",
    "IndexRebuildResult",
    "IndexStatusReport",
    "IndexVerifyReport",
    "LibrarySearchResult",
    "LibraryVideoMatch",
    "USearchBackend",
    "VectorIndexBackend",
    "VectorSearchHit",
    "VideoIndexResult",
    "VisualIndexManager",
]
