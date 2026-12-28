"""Streaming SHA-256 hashing with O(1) memory footprint and cooperative cancellation."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

CHUNK_SIZE_BYTES = 1024 * 1024  # 1 MiB


class OperationCancelledError(RuntimeError):
    """Raised when a cooperative cancellation signal interrupts a media operation."""


def compute_file_sha256(
    path: Path,
    *,
    cancel_check: Callable[[], bool] | None = None,
    chunk_size: int = CHUNK_SIZE_BYTES,
) -> str:
    """Compute SHA-256 hex digest streaming 1 MiB chunks so multi-GB files stay low-RAM."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            if cancel_check is not None and cancel_check():
                raise OperationCancelledError("Hashing cancelled by user request.")
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
