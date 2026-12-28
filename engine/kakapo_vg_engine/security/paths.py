"""Safe filesystem path validation and isolated temporary scratch directories."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
from pathlib import Path

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")


class PathSecurityError(ValueError):
    """Raised when a user-supplied filesystem path fails security validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_import_video_path(raw_path: str) -> Path:
    """Validate and canonicalize an imported local video path.

    Rules:
    - Non-empty, no null bytes or control characters.
    - Must resolve to an existing regular file (never a directory, FIFO, socket, or device).
    - Must be readable and non-empty (> 0 bytes).
    - Never trusts file extension alone; actual media validation happens in ffprobe.
    """
    if not raw_path or not raw_path.strip():
        raise PathSecurityError("INVALID_PATH", "Video file path must not be empty.")

    if "\x00" in raw_path or any(ord(ch) < 32 for ch in raw_path):
        raise PathSecurityError(
            "INVALID_PATH", "Video file path contains disallowed control characters."
        )

    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        raise PathSecurityError("INVALID_PATH", "Video file path must be an absolute local path.")

    try:
        resolved = candidate.resolve(strict=True)
    except (FileNotFoundError, OSError) as exc:
        raise PathSecurityError("FILE_NOT_FOUND", "Selected video file does not exist.") from exc

    try:
        file_stat = resolved.stat()
    except OSError as exc:
        raise PathSecurityError("FILE_UNREADABLE", "Unable to inspect selected file.") from exc

    if not stat.S_ISREG(file_stat.st_mode):
        raise PathSecurityError("INVALID_PATH", "Selected path must be a regular file.")

    if file_stat.st_size <= 0:
        raise PathSecurityError("EMPTY_FILE", "Selected file is empty (0 bytes).")

    if not os.access(resolved, os.R_OK):
        raise PathSecurityError("FILE_UNREADABLE", "Selected file cannot be read.")

    return resolved


def create_safe_job_temp_dir(temp_root: Path, job_id: str) -> Path:
    """Create a strictly confined temporary directory for a single processing job."""
    if not _SAFE_ID_RE.match(job_id):
        raise PathSecurityError("INVALID_JOB_ID", "Invalid job identifier for temp directory.")

    resolved_root = temp_root.resolve()
    resolved_root.mkdir(parents=True, exist_ok=True)

    target = (resolved_root / job_id).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise PathSecurityError(
            "PATH_TRAVERSAL", "Temp directory escapes configured root."
        ) from exc

    target.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        with contextlib.suppress(OSError):
            os.chmod(target, 0o700)
    return target


def cleanup_temp_dir(path: Path, temp_root: Path) -> None:
    """Safely remove a temporary job directory strictly contained inside temp_root."""
    resolved_root = temp_root.resolve()
    resolved_target = path.resolve()
    try:
        resolved_target.relative_to(resolved_root)
    except ValueError:
        return
    if resolved_target == resolved_root:
        return
    shutil.rmtree(resolved_target, ignore_errors=True)


def ensure_confined_artifact_dir(artifacts_root: Path, category: str, video_id: str) -> Path:
    """Create and return an artifact subdirectory strictly confined inside artifacts_root."""
    if category not in {"thumbnails", "frames", "previews", "embeddings", "indexes", "reports"}:
        raise PathSecurityError("INVALID_ARTIFACT_CATEGORY", "Disallowed artifact category.")
    if not _SAFE_ID_RE.match(video_id):
        raise PathSecurityError("INVALID_VIDEO_ID", "Invalid video identifier for artifact path.")

    resolved_root = artifacts_root.resolve()
    target = (resolved_root / category / video_id).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise PathSecurityError(
            "PATH_TRAVERSAL", "Artifact directory escapes configured root."
        ) from exc

    target.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        with contextlib.suppress(OSError):
            os.chmod(target, 0o700)
    return target


def resolve_confined_artifact_path(
    artifacts_root: Path,
    relative_path: str,
    *,
    must_exist: bool = True,
) -> Path:
    """Resolve a relative artifact path and guarantee it cannot escape artifacts_root."""
    if not relative_path or "\x00" in relative_path or any(ord(ch) < 32 for ch in relative_path):
        raise PathSecurityError("INVALID_PATH", "Artifact path contains invalid characters.")

    normalized = relative_path.replace("\\", "/").strip()
    if normalized.startswith("/") or re.match(r"^[a-zA-Z]:", normalized):
        raise PathSecurityError("PATH_TRAVERSAL", "Artifact path must be relative.")

    resolved_root = artifacts_root.resolve()
    candidate = resolved_root / normalized
    try:
        resolved = candidate.resolve(strict=must_exist)
    except (FileNotFoundError, OSError) as exc:
        raise PathSecurityError("FILE_NOT_FOUND", "Artifact file does not exist.") from exc

    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise PathSecurityError(
            "PATH_TRAVERSAL", "Artifact path escapes configured artifacts directory."
        ) from exc

    if must_exist:
        file_stat = resolved.stat()
        if not stat.S_ISREG(file_stat.st_mode):
            raise PathSecurityError("INVALID_PATH", "Artifact path must point to a regular file.")

    return resolved


def cleanup_video_artifacts(artifacts_root: Path, video_id: str) -> int:
    """Delete derived thumbnails, frames, and preview proxies for a video ID safely."""
    if not _SAFE_ID_RE.match(video_id):
        return 0

    resolved_root = artifacts_root.resolve()
    removed = 0
    for category in ("thumbnails", "frames", "previews"):
        target = (resolved_root / category / video_id).resolve()
        try:
            target.relative_to(resolved_root)
        except ValueError:
            continue
        if target.is_dir():
            for entry in target.rglob("*"):
                if entry.is_file() and not entry.is_symlink():
                    removed += 1
            shutil.rmtree(target, ignore_errors=True)
    return removed
