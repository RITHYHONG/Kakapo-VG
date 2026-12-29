"""Versioned visual vector index lifecycle, incremental indexing, integrity, backup & search."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine.contracts.schemas import VideoRole, utc_now_iso
from kakapo_vg_engine.db.models import (
    ApplicationSetting,
    CollectionVideo,
    ExtractedFrame,
    FrameEmbedding,
    FrameFingerprint,
    IndexVersion,
    ModelRegistry,
    ModelVersion,
    ReferenceCollection,
    Video,
)
from kakapo_vg_engine.indexing.backend import USearchBackend
from kakapo_vg_engine.media.hashing import OperationCancelledError
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    resolve_confined_artifact_path,
)
from kakapo_vg_engine.vision.embedder import load_video_embedding_matrix
from kakapo_vg_engine.vision.model_manager import compute_sha256_file
from kakapo_vg_engine.vision.perceptual import (
    PERCEPTUAL_ALGORITHM_VERSION,
    ComputedFrameFingerprint,
    compute_frame_fingerprint,
)
from kakapo_vg_engine.vision.similarity import (
    FrameMatchPair,
    FrameVisualInput,
    compare_video_frames,
)


class IndexManagerError(RuntimeError):
    """Sanitized operational error raised by local vector index management."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class VideoIndexResult:
    video_id: str
    index_version_id: str
    model_version_id: str
    indexed_vector_count: int
    total_index_entries: int
    skipped_unchanged: bool


@dataclass(frozen=True)
class IndexVersionSummary:
    id: str
    index_type: str
    model_version_id: str | None
    model_key: str | None
    model_format: str | None
    schema_version: int
    backend_engine: str
    relative_path: str
    entry_count: int
    checksum_sha256: str | None
    status: str
    file_size_bytes: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class IndexStatusReport:
    health: str  # healthy | stale | corrupted | uninitialized
    active_index: IndexVersionSummary | None
    all_indexes: list[IndexVersionSummary]
    active_model_version_id: str | None
    active_model_key: str | None
    active_model_format: str | None
    total_reference_videos: int
    indexed_reference_videos: int
    stale_reference_videos: int
    unindexed_reference_videos: int
    total_indexed_vectors: int


@dataclass(frozen=True)
class IndexVerifyReport:
    healthy: bool
    status: str
    index_version_id: str | None
    checksum_valid: bool
    loadable: bool
    expected_vector_count: int
    actual_vector_count: int
    missing_key_count: int
    orphan_key_count: int
    issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IndexBackupReport:
    index_version_id: str
    backup_path: str
    manifest_path: str
    size_bytes: int
    checksum_sha256: str
    entry_count: int
    created_at: str


@dataclass(frozen=True)
class IndexRebuildResult:
    index_version_id: str
    model_version_id: str
    indexed_video_count: int
    skipped_unembedded_count: int
    total_vector_count: int
    checksum_sha256: str


@dataclass(frozen=True)
class LibraryVideoMatch:
    reference_video_id: str
    reference_video_name: str
    collections: list[tuple[str, str]]
    exact_file_match: bool
    exact_frame_match_count: int
    notable_pair_count: int
    strong_visual_pair_count: int
    max_phash_similarity: float | None
    max_dhash_similarity: float | None
    max_color_hist_similarity: float | None
    max_clip_cosine: float | None
    top_pairs: list[FrameMatchPair]


@dataclass(frozen=True)
class LibrarySearchResult:
    query_video_id: str
    query_video_name: str
    collection_id: str | None
    collection_name: str | None
    searched_reference_count: int
    indexed_reference_count: int
    index_version_id: str | None
    search_mode: str  # vector_index | perceptual_fallback
    perceptual_algorithm_version: str
    embedding_model_key: str | None
    embedding_model_version_tag: str | None
    embedding_model_format: str | None
    matches: list[LibraryVideoMatch]
    limitations: list[str]


def _get_active_model_version_id(session: Session) -> str | None:
    row = session.get(ApplicationSetting, "processing.active_visual_model")
    if row is None:
        return None
    val = json.loads(row.value_json)
    return str(val) if isinstance(val, str) and val.strip() else None


class VisualIndexManager:
    """Thread-safe coordinator for versioned local USearch indexes in artifacts/indexes/."""

    def __init__(
        self,
        *,
        artifacts_dir: Path,
        backup_dir: Path,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._artifacts_dir = artifacts_dir
        self._indexes_dir = artifacts_dir / "indexes"
        self._index_backup_dir = backup_dir / "indexes"
        self._session_factory = session_factory
        self._lock = threading.RLock()
        # Keep at most one USearch backend resident in memory (8 GB RAM budget)
        self._cached_index_id: str | None = None
        self._cached_backend: USearchBackend | None = None

    def close(self) -> None:
        with self._lock:
            if self._cached_backend is not None:
                self._cached_backend.close()
                self._cached_backend = None
            self._cached_index_id = None

    def _evict_cache(self, index_version_id: str | None = None) -> None:
        if index_version_id is not None and self._cached_index_id != index_version_id:
            return
        if self._cached_backend is not None:
            self._cached_backend.close()
            self._cached_backend = None
        self._cached_index_id = None

    def _load_backend(self, idx_row: IndexVersion) -> USearchBackend:
        if self._cached_index_id == idx_row.id and self._cached_backend is not None:
            return self._cached_backend

        self._evict_cache()
        resolved = resolve_confined_artifact_path(
            self._artifacts_dir, idx_row.relative_path, must_exist=True
        )
        backend = USearchBackend.load(resolved)
        self._cached_index_id = idx_row.id
        self._cached_backend = backend
        return backend

    def _persist_backend_atomic(
        self,
        session: Session,
        idx_row: IndexVersion,
        backend: USearchBackend,
    ) -> str:
        """Atomically save a USearch snapshot, compute SHA-256, and update index_versions."""
        self._indexes_dir.mkdir(parents=True, exist_ok=True)
        final_path = resolve_confined_artifact_path(
            self._artifacts_dir, idx_row.relative_path, must_exist=False
        )
        final_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = final_path.with_suffix(".usearch.tmp")

        try:
            backend.save(tmp_path)
            checksum = compute_sha256_file(tmp_path)
            if os.name == "posix":
                with contextlib.suppress(OSError):
                    os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, final_path)
        except OSError as exc:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise IndexManagerError(
                "INDEX_PERSIST_ERROR",
                "Failed to persist local vector index snapshot to disk.",
                retryable=True,
            ) from exc

        idx_row.entry_count = backend.size()
        idx_row.checksum_sha256 = checksum
        idx_row.updated_at = utc_now_iso()
        session.commit()

        self._cached_index_id = idx_row.id
        self._cached_backend = backend
        return checksum

    def reconcile_on_startup(self) -> int:
        """Clean crashed 'building' rows and verify active index checksums without crashing boot."""
        issues_found = 0
        with self._lock, self._session_factory() as session:
            rows = list(
                session.scalars(
                    select(IndexVersion).where(IndexVersion.index_type == "visual_vector")
                ).all()
            )
            now = utc_now_iso()
            for row in rows:
                if row.status == "building":
                    row.status = "archived"
                    row.updated_at = now
                    issues_found += 1
                    continue
                if row.status != "active":
                    continue
                try:
                    resolved = resolve_confined_artifact_path(
                        self._artifacts_dir, row.relative_path, must_exist=True
                    )
                    if row.checksum_sha256:
                        actual_sha = compute_sha256_file(resolved)
                        if actual_sha.lower() != row.checksum_sha256.lower():
                            row.status = "corrupted"
                            row.updated_at = now
                            issues_found += 1
                except (PathSecurityError, OSError):
                    row.status = "corrupted"
                    row.updated_at = now
                    issues_found += 1
            session.commit()

            # Remove any stray .tmp index files left by an abrupt power loss
            if self._indexes_dir.is_dir():
                for tmp_file in self._indexes_dir.glob("*.tmp"):
                    if tmp_file.is_file() and not tmp_file.is_symlink():
                        with contextlib.suppress(OSError):
                            tmp_file.unlink()
        return issues_found

    def _get_or_create_active_index(
        self,
        session: Session,
        *,
        model_version_id: str,
        embedding_dim: int,
    ) -> tuple[IndexVersion, USearchBackend]:
        idx_row = session.scalar(
            select(IndexVersion)
            .where(
                IndexVersion.index_type == "visual_vector",
                IndexVersion.model_version_id == model_version_id,
                IndexVersion.status == "active",
            )
            .order_by(IndexVersion.updated_at.desc())
            .limit(1)
        )
        if idx_row is not None:
            try:
                backend = self._load_backend(idx_row)
                if backend.ndim == embedding_dim:
                    return idx_row, backend
                idx_row.status = "corrupted"
                idx_row.updated_at = utc_now_iso()
                session.commit()
            except (PathSecurityError, ValueError, OSError, RuntimeError):
                idx_row.status = "corrupted"
                idx_row.updated_at = utc_now_iso()
                session.commit()
                raise IndexManagerError(
                    "INDEX_CORRUPTED",
                    "The active local vector index is corrupted. Run Rebuild Index to recover.",
                    retryable=True,
                ) from None

        now = utc_now_iso()
        new_id = str(uuid.uuid4())
        rel_path = f"indexes/visual_{new_id}.usearch"
        idx_row = IndexVersion(
            id=new_id,
            index_type="visual_vector",
            model_version_id=model_version_id,
            schema_version=1,
            backend_engine="usearch",
            relative_path=rel_path,
            entry_count=0,
            checksum_sha256=None,
            status="active",
            created_at=now,
            updated_at=now,
        )
        session.add(idx_row)
        session.flush()

        backend = USearchBackend(ndim=embedding_dim)
        self._persist_backend_atomic(session, idx_row, backend)
        return idx_row, backend

    def index_reference_video(
        self,
        session: Session,
        *,
        video_id: str,
        model_version_id: str,
        force: bool = False,
    ) -> VideoIndexResult:
        """Incrementally add or update a reference video's embeddings in the USearch index."""
        with self._lock:
            video = session.get(Video, video_id)
            if video is None:
                raise IndexManagerError("VIDEO_NOT_FOUND", "Target reference video does not exist.")
            if video.role != VideoRole.REFERENCE.value:
                raise IndexManagerError(
                    "NOT_A_REFERENCE_VIDEO",
                    "Only Reference Library videos can be indexed into the reference vector index.",
                )

            emb_rows = list(
                session.scalars(
                    select(FrameEmbedding)
                    .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                    .where(
                        ExtractedFrame.video_id == video_id,
                        FrameEmbedding.model_version_id == model_version_id,
                    )
                    .order_by(ExtractedFrame.frame_index.asc())
                ).all()
            )
            if not emb_rows:
                raise IndexManagerError(
                    "NO_EMBEDDINGS_AVAILABLE",
                    "Generate visual AI embeddings for this reference clip before indexing.",
                )

            dim = int(emb_rows[0].embedding_dim)
            idx_row, backend = self._get_or_create_active_index(
                session,
                model_version_id=model_version_id,
                embedding_dim=dim,
            )

            # True incremental check: skip disk/index writes if unchanged & already present
            if (
                not force
                and video.indexing_status == "indexed"
                and all(row.index_version_id == idx_row.id for row in emb_rows)
                and all(backend.contains(int(row.vector_key)) for row in emb_rows)
            ):
                return VideoIndexResult(
                    video_id=video_id,
                    index_version_id=idx_row.id,
                    model_version_id=model_version_id,
                    indexed_vector_count=len(emb_rows),
                    total_index_entries=backend.size(),
                    skipped_unchanged=True,
                )

            raw_tuples = [
                (
                    row.frame_id,
                    int(row.embedding_dim),
                    int(row.storage_offset_bytes),
                    row.storage_relative_path,
                )
                for row in emb_rows
            ]
            loaded_frame_ids, matrix = load_video_embedding_matrix(
                artifacts_dir=self._artifacts_dir,
                embedding_rows=raw_tuples,
            )
            if not loaded_frame_ids or matrix.size == 0:
                raise IndexManagerError(
                    "EMBEDDING_FILE_MISSING",
                    "Persisted binary embeddings are missing for this video. Re-embed first.",
                )

            key_by_frame = {row.frame_id: int(row.vector_key) for row in emb_rows}
            keys_to_add = [key_by_frame[fid] for fid in loaded_frame_ids]
            backend.add_batch(keys_to_add, matrix)
            self._persist_backend_atomic(session, idx_row, backend)

            now = utc_now_iso()
            for row in emb_rows:
                row.index_version_id = idx_row.id
            video.indexing_status = "indexed"
            video.updated_at = now
            session.commit()

            return VideoIndexResult(
                video_id=video_id,
                index_version_id=idx_row.id,
                model_version_id=model_version_id,
                indexed_vector_count=len(keys_to_add),
                total_index_entries=backend.size(),
                skipped_unchanged=False,
            )

    def remove_video_vectors(self, session: Session, video_id: str) -> int:
        """Remove a deleted video's vectors from all active USearch indexes cleanly."""
        with self._lock:
            rows = session.execute(
                select(FrameEmbedding.index_version_id, FrameEmbedding.vector_key)
                .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                .where(
                    ExtractedFrame.video_id == video_id,
                    FrameEmbedding.index_version_id.is_not(None),
                )
            ).all()
            if not rows:
                return 0

            keys_by_index: dict[str, list[int]] = {}
            for idx_id, vkey in rows:
                if idx_id is not None:
                    keys_by_index.setdefault(str(idx_id), []).append(int(vkey))

            total_removed = 0
            for idx_id, vkeys in keys_by_index.items():
                idx_row = session.get(IndexVersion, idx_id)
                if idx_row is None or idx_row.status != "active":
                    continue
                try:
                    backend = self._load_backend(idx_row)
                    removed = backend.remove_keys(vkeys)
                    if removed > 0:
                        self._persist_backend_atomic(session, idx_row, backend)
                        total_removed += removed
                except (PathSecurityError, ValueError, OSError, RuntimeError):
                    idx_row.status = "corrupted"
                    idx_row.updated_at = utc_now_iso()
                    session.commit()

            return total_removed

    def _resolve_target_index_row(
        self, session: Session, model_version_id: str | None = None
    ) -> IndexVersion | None:
        target_mv = model_version_id or _get_active_model_version_id(session)
        if target_mv:
            row = session.scalar(
                select(IndexVersion)
                .where(
                    IndexVersion.index_type == "visual_vector",
                    IndexVersion.model_version_id == target_mv,
                    IndexVersion.status.in_(["active", "corrupted", "stale"]),
                )
                .order_by(IndexVersion.updated_at.desc())
                .limit(1)
            )
            if row is not None:
                return row

        return session.scalar(
            select(IndexVersion)
            .where(
                IndexVersion.index_type == "visual_vector",
                IndexVersion.status.in_(["active", "corrupted", "stale"]),
            )
            .order_by(IndexVersion.updated_at.desc())
            .limit(1)
        )

    def verify_active_index(
        self, session: Session, *, model_version_id: str | None = None
    ) -> IndexVerifyReport:
        """Verify on-disk SHA-256, USearch readability, and SQLite-to-index vector key parity."""
        with self._lock:
            idx_row = self._resolve_target_index_row(session, model_version_id)
            if idx_row is None:
                return IndexVerifyReport(
                    healthy=True,
                    status="uninitialized",
                    index_version_id=None,
                    checksum_valid=True,
                    loadable=True,
                    expected_vector_count=0,
                    actual_vector_count=0,
                    missing_key_count=0,
                    orphan_key_count=0,
                    issues=[],
                )

            expected_keys = {
                int(k)
                for k in session.scalars(
                    select(FrameEmbedding.vector_key)
                    .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                    .join(Video, Video.id == ExtractedFrame.video_id)
                    .where(
                        FrameEmbedding.index_version_id == idx_row.id,
                        Video.role == VideoRole.REFERENCE.value,
                    )
                ).all()
            }

            issues: list[str] = []
            checksum_valid = False
            loadable = False
            actual_keys: set[int] = set()

            try:
                resolved = resolve_confined_artifact_path(
                    self._artifacts_dir, idx_row.relative_path, must_exist=True
                )
                actual_sha = compute_sha256_file(resolved)
                if (
                    idx_row.checksum_sha256
                    and actual_sha.lower() == idx_row.checksum_sha256.lower()
                ):
                    checksum_valid = True
                else:
                    issues.append("Index file SHA-256 checksum does not match database record.")

                # Always load fresh from disk during explicit verification
                self._evict_cache(idx_row.id)
                backend = USearchBackend.load(resolved)
                loadable = True
                actual_keys = backend.all_keys()
                self._cached_index_id = idx_row.id
                self._cached_backend = backend
            except PathSecurityError:
                issues.append("Index binary file is missing from local artifacts storage.")
            except Exception:  # noqa: BLE001
                issues.append("Index binary could not be decoded by USearch.")

            missing_keys = expected_keys - actual_keys
            orphan_keys = actual_keys - expected_keys
            if missing_keys:
                issues.append(
                    f"{len(missing_keys)} indexed frame vectors are missing from the index binary."
                )
            if orphan_keys:
                issues.append(
                    f"{len(orphan_keys)} unexpected orphan vectors exist inside the index binary."
                )

            healthy = checksum_valid and loadable and not missing_keys and not orphan_keys
            idx_row.status = "active" if healthy else "corrupted"
            idx_row.updated_at = utc_now_iso()
            session.commit()

            return IndexVerifyReport(
                healthy=healthy,
                status=idx_row.status,
                index_version_id=idx_row.id,
                checksum_valid=checksum_valid,
                loadable=loadable,
                expected_vector_count=len(expected_keys),
                actual_vector_count=len(actual_keys),
                missing_key_count=len(missing_keys),
                orphan_key_count=len(orphan_keys),
                issues=issues,
            )

    def backup_active_index(
        self, session: Session, *, model_version_id: str | None = None
    ) -> IndexBackupReport:
        """Verify and snapshot the active USearch index + JSON manifest into db/backups/indexes/."""
        with self._lock:
            verification = self.verify_active_index(session, model_version_id=model_version_id)
            if verification.index_version_id is None:
                raise IndexManagerError(
                    "INDEX_UNINITIALIZED",
                    "No active local vector index exists yet to back up.",
                )
            if not verification.healthy:
                raise IndexManagerError(
                    "INDEX_CORRUPTED",
                    "Active index failed integrity verification. Rebuild Index before backing up.",
                )

            idx_row = session.get(IndexVersion, verification.index_version_id)
            assert idx_row is not None
            source_path = resolve_confined_artifact_path(
                self._artifacts_dir, idx_row.relative_path, must_exist=True
            )

            self._index_backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            short_id = idx_row.id[:8]
            backup_file = self._index_backup_dir / f"visual_{stamp}_{short_id}.usearch"
            manifest_file = self._index_backup_dir / f"visual_{stamp}_{short_id}.manifest.json"
            tmp_backup = backup_file.with_suffix(".usearch.tmp")

            try:
                shutil.copyfile(source_path, tmp_backup)
                copied_sha = compute_sha256_file(tmp_backup)
                if (
                    idx_row.checksum_sha256
                    and copied_sha.lower() != idx_row.checksum_sha256.lower()
                ):
                    raise IndexManagerError(
                        "BACKUP_VERIFICATION_FAILED",
                        "Backup copy SHA-256 verification failed.",
                        retryable=True,
                    )
                if os.name == "posix":
                    with contextlib.suppress(OSError):
                        os.chmod(tmp_backup, 0o600)
                os.replace(tmp_backup, backup_file)

                created_at = utc_now_iso()
                manifest_payload = {
                    "index_version_id": idx_row.id,
                    "model_version_id": idx_row.model_version_id,
                    "backend_engine": idx_row.backend_engine,
                    "schema_version": idx_row.schema_version,
                    "entry_count": idx_row.entry_count,
                    "checksum_sha256": copied_sha,
                    "backup_filename": backup_file.name,
                    "created_at": created_at,
                }
                manifest_file.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")
                if os.name == "posix":
                    with contextlib.suppress(OSError):
                        os.chmod(manifest_file, 0o600)
            except IndexManagerError:
                with contextlib.suppress(OSError):
                    tmp_backup.unlink(missing_ok=True)
                raise
            except OSError as exc:
                with contextlib.suppress(OSError):
                    tmp_backup.unlink(missing_ok=True)
                raise IndexManagerError(
                    "INDEX_BACKUP_ERROR",
                    "Unable to write verified local vector index backup.",
                    retryable=True,
                ) from exc

            return IndexBackupReport(
                index_version_id=idx_row.id,
                backup_path=str(backup_file),
                manifest_path=str(manifest_file),
                size_bytes=backup_file.stat().st_size,
                checksum_sha256=copied_sha,
                entry_count=idx_row.entry_count,
                created_at=created_at,
            )

    def rebuild_index_for_model(
        self,
        session: Session,
        *,
        model_version_id: str,
        embedding_dim: int,
        cancel_check: Callable[[], bool] | None = None,
        progress_callback: Callable[[float], None] | None = None,
    ) -> IndexRebuildResult:
        """Rebuild a clean versioned USearch index from persisted .bin embeddings."""
        with self._lock:
            ref_videos = list(
                session.scalars(
                    select(Video)
                    .where(Video.role == VideoRole.REFERENCE.value)
                    .order_by(Video.created_at.asc())
                ).all()
            )
            now = utc_now_iso()
            new_id = str(uuid.uuid4())
            rel_path = f"indexes/visual_{new_id}.usearch"
            new_idx = IndexVersion(
                id=new_id,
                index_type="visual_vector",
                model_version_id=model_version_id,
                schema_version=1,
                backend_engine="usearch",
                relative_path=rel_path,
                entry_count=0,
                checksum_sha256=None,
                status="building",
                created_at=now,
                updated_at=now,
            )
            session.add(new_idx)
            session.commit()

            backend = USearchBackend(ndim=embedding_dim)
            indexed_video_ids: set[str] = set()
            unembedded_video_ids: set[str] = set()
            indexed_emb_ids: list[str] = []

            try:
                total_refs = len(ref_videos)
                for idx_i, ref_vid in enumerate(ref_videos):
                    if cancel_check is not None and cancel_check():
                        raise OperationCancelledError("Reference library index rebuild cancelled.")

                    emb_rows = list(
                        session.scalars(
                            select(FrameEmbedding)
                            .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                            .where(
                                ExtractedFrame.video_id == ref_vid.id,
                                FrameEmbedding.model_version_id == model_version_id,
                            )
                            .order_by(ExtractedFrame.frame_index.asc())
                        ).all()
                    )
                    if not emb_rows:
                        unembedded_video_ids.add(ref_vid.id)
                    else:
                        raw_tuples = [
                            (
                                row.frame_id,
                                int(row.embedding_dim),
                                int(row.storage_offset_bytes),
                                row.storage_relative_path,
                            )
                            for row in emb_rows
                        ]
                        try:
                            loaded_ids, matrix = load_video_embedding_matrix(
                                artifacts_dir=self._artifacts_dir,
                                embedding_rows=raw_tuples,
                            )
                        except PathSecurityError:
                            loaded_ids = []
                            matrix = np.zeros((0, embedding_dim), dtype=np.float32)

                        if loaded_ids and matrix.size > 0 and matrix.shape[1] == embedding_dim:
                            key_by_frame = {row.frame_id: int(row.vector_key) for row in emb_rows}
                            keys = [key_by_frame[fid] for fid in loaded_ids]
                            backend.add_batch(keys, matrix)
                            indexed_video_ids.add(ref_vid.id)
                            indexed_emb_ids.extend(row.id for row in emb_rows)
                        else:
                            unembedded_video_ids.add(ref_vid.id)

                    if progress_callback is not None and total_refs > 0:
                        progress_callback(((idx_i + 1) / total_refs) * 90.0)

                if cancel_check is not None and cancel_check():
                    raise OperationCancelledError("Reference library index rebuild cancelled.")

                # Persist new index snapshot before archiving old ones
                self._evict_cache()
                checksum = self._persist_backend_atomic(session, new_idx, backend)

                old_rows = list(
                    session.scalars(
                        select(IndexVersion).where(
                            IndexVersion.index_type == "visual_vector",
                            IndexVersion.model_version_id == model_version_id,
                            IndexVersion.id != new_id,
                            IndexVersion.status != "archived",
                        )
                    ).all()
                )
                done_ts = utc_now_iso()
                old_paths: list[str] = []
                for old in old_rows:
                    old.status = "archived"
                    old.updated_at = done_ts
                    old_paths.append(old.relative_path)

                new_idx.status = "active"
                new_idx.updated_at = done_ts

                # Reset index links for this model version and bind all rebuilt embeddings
                session.execute(
                    update(FrameEmbedding)
                    .where(FrameEmbedding.model_version_id == model_version_id)
                    .values(index_version_id=None)
                )
                if indexed_emb_ids:
                    session.execute(
                        update(FrameEmbedding)
                        .where(FrameEmbedding.id.in_(indexed_emb_ids))
                        .values(index_version_id=new_id)
                    )

                for ref_vid in ref_videos:
                    if ref_vid.id in indexed_video_ids:
                        ref_vid.indexing_status = "indexed"
                    elif ref_vid.id in unembedded_video_ids:
                        ref_vid.indexing_status = "not_indexed"
                    ref_vid.updated_at = done_ts

                session.commit()

                # Clean superseded archived .usearch files safely
                for old_rel in old_paths:
                    with contextlib.suppress(PathSecurityError, OSError):
                        old_file = resolve_confined_artifact_path(
                            self._artifacts_dir, old_rel, must_exist=True
                        )
                        old_file.unlink(missing_ok=True)

                if progress_callback is not None:
                    progress_callback(100.0)

                return IndexRebuildResult(
                    index_version_id=new_id,
                    model_version_id=model_version_id,
                    indexed_video_count=len(indexed_video_ids),
                    skipped_unembedded_count=len(unembedded_video_ids),
                    total_vector_count=backend.size(),
                    checksum_sha256=checksum,
                )
            except Exception:
                backend.close()
                self._evict_cache(new_id)
                new_idx.status = "archived"
                new_idx.updated_at = utc_now_iso()
                session.commit()
                with contextlib.suppress(PathSecurityError, OSError):
                    aborted = resolve_confined_artifact_path(
                        self._artifacts_dir, rel_path, must_exist=False
                    )
                    aborted.unlink(missing_ok=True)
                raise

    def get_index_status(
        self, session: Session, *, active_model_version_id: str | None = None
    ) -> IndexStatusReport:
        """Compute live Reference Library vector index health and coverage counts."""
        with self._lock:
            active_mv_id = active_model_version_id or _get_active_model_version_id(session)
            active_model_key: str | None = None
            active_model_format: str | None = None
            if active_mv_id:
                mv = session.get(ModelVersion, active_mv_id)
                if mv is not None:
                    reg = session.get(ModelRegistry, mv.model_id)
                    active_model_format = mv.format
                    active_model_key = reg.model_key if reg else None

            idx_rows = session.execute(
                select(IndexVersion, ModelVersion, ModelRegistry)
                .outerjoin(ModelVersion, ModelVersion.id == IndexVersion.model_version_id)
                .outerjoin(ModelRegistry, ModelRegistry.id == ModelVersion.model_id)
                .where(IndexVersion.index_type == "visual_vector")
                .order_by(IndexVersion.updated_at.desc())
            ).all()

            summaries: list[IndexVersionSummary] = []
            active_summary: IndexVersionSummary | None = None
            has_corrupted = False
            for idx_row, mv_row, reg_row in idx_rows:
                fsize = 0
                with contextlib.suppress(PathSecurityError, OSError):
                    fsize = resolve_confined_artifact_path(
                        self._artifacts_dir, idx_row.relative_path, must_exist=True
                    ).stat().st_size

                summary = IndexVersionSummary(
                    id=idx_row.id,
                    index_type=idx_row.index_type,
                    model_version_id=idx_row.model_version_id,
                    model_key=reg_row.model_key if reg_row else None,
                    model_format=mv_row.format if mv_row else None,
                    schema_version=idx_row.schema_version,
                    backend_engine=idx_row.backend_engine,
                    relative_path=idx_row.relative_path,
                    entry_count=idx_row.entry_count,
                    checksum_sha256=idx_row.checksum_sha256,
                    status=idx_row.status,
                    file_size_bytes=fsize,
                    created_at=idx_row.created_at,
                    updated_at=idx_row.updated_at,
                )
                summaries.append(summary)
                if idx_row.status == "corrupted":
                    has_corrupted = True
                if (
                    active_summary is None
                    and idx_row.status in {"active", "corrupted", "stale"}
                    and (active_mv_id is None or idx_row.model_version_id == active_mv_id)
                ):
                    active_summary = summary

            if active_summary is None:
                active_summary = next(
                    (s for s in summaries if s.status in {"active", "corrupted"}), None
                )

            ref_counts = dict(
                session.execute(
                    select(Video.indexing_status, func.count(Video.id))
                    .where(Video.role == VideoRole.REFERENCE.value)
                    .group_by(Video.indexing_status)
                ).all()
            )
            total_refs = sum(int(c) for c in ref_counts.values())
            indexed_refs = int(ref_counts.get("indexed", 0))
            stale_refs = int(ref_counts.get("stale", 0))
            unindexed_refs = max(0, total_refs - indexed_refs - stale_refs)

            if has_corrupted or (
                active_summary is not None and active_summary.status == "corrupted"
            ):
                health = "corrupted"
            elif active_summary is None:
                health = "uninitialized"
            elif stale_refs > 0 or (
                active_mv_id is not None and active_summary.model_version_id != active_mv_id
            ):
                health = "stale"
            else:
                health = "healthy"

            return IndexStatusReport(
                health=health,
                active_index=active_summary,
                all_indexes=summaries,
                active_model_version_id=active_mv_id,
                active_model_key=active_model_key,
                active_model_format=active_model_format,
                total_reference_videos=total_refs,
                indexed_reference_videos=indexed_refs,
                stale_reference_videos=stale_refs,
                unindexed_reference_videos=unindexed_refs,
                total_indexed_vectors=active_summary.entry_count if active_summary else 0,
            )

    def _load_video_visual_inputs(
        self, session: Session, video_id: str
    ) -> list[FrameVisualInput]:
        rows = session.execute(
            select(ExtractedFrame, FrameFingerprint)
            .outerjoin(FrameFingerprint, FrameFingerprint.frame_id == ExtractedFrame.id)
            .where(ExtractedFrame.video_id == video_id)
            .order_by(ExtractedFrame.frame_index.asc())
        ).all()

        missing_fps: list[ComputedFrameFingerprint] = []
        for frame, fp in rows:
            if fp is None:
                try:
                    img_path = resolve_confined_artifact_path(
                        self._artifacts_dir, frame.relative_path, must_exist=True
                    )
                    missing_fps.append(compute_frame_fingerprint(frame.id, img_path))
                except (PathSecurityError, ValueError):
                    continue

        if missing_fps:
            now = utc_now_iso()
            for cfp in missing_fps:
                session.add(
                    FrameFingerprint(
                        id=str(uuid.uuid4()),
                        frame_id=cfp.frame_id,
                        phash_hex=cfp.phash_hex,
                        dhash_hex=cfp.dhash_hex,
                        color_hist_blob=cfp.color_hist_blob,
                        algorithm_version=cfp.algorithm_version,
                        created_at=now,
                    )
                )
            session.commit()
            rows = session.execute(
                select(ExtractedFrame, FrameFingerprint)
                .outerjoin(FrameFingerprint, FrameFingerprint.frame_id == ExtractedFrame.id)
                .where(ExtractedFrame.video_id == video_id)
                .order_by(ExtractedFrame.frame_index.asc())
            ).all()

        return [
            FrameVisualInput(
                frame_id=frame.id,
                frame_index=frame.frame_index,
                timestamp_sec=frame.timestamp_sec,
                sha256_checksum=frame.sha256_checksum,
                phash_hex=fp.phash_hex if fp else None,
                dhash_hex=fp.dhash_hex if fp else None,
                color_hist_blob=fp.color_hist_blob if fp else None,
            )
            for frame, fp in rows
        ]

    def search_library(
        self,
        session: Session,
        *,
        query_video_id: str,
        collection_id: str | None = None,
        model_version_id: str | None = None,
        top_k_per_frame: int = 10,
        max_results: int = 10,
        max_pairs_per_video: int = 6,
    ) -> LibrarySearchResult:
        """Search a query video against multiple indexed local references via USearch."""
        with self._lock:
            query_video = session.get(Video, query_video_id)
            if query_video is None:
                raise IndexManagerError("VIDEO_NOT_FOUND", "Query video record does not exist.")

            collection_name: str | None = None
            ref_stmt = select(Video).where(
                Video.role == VideoRole.REFERENCE.value,
                Video.id != query_video_id,
            )
            if collection_id:
                col = session.get(ReferenceCollection, collection_id)
                if col is None:
                    raise IndexManagerError(
                        "COLLECTION_NOT_FOUND", "Selected reference collection does not exist."
                    )
                collection_name = col.name
                ref_stmt = ref_stmt.join(
                    CollectionVideo, CollectionVideo.video_id == Video.id
                ).where(CollectionVideo.collection_id == collection_id)

            scoped_refs = list(session.scalars(ref_stmt.order_by(Video.created_at.desc())).all())
            scoped_by_id = {v.id: v for v in scoped_refs}
            scoped_ids = set(scoped_by_id.keys())

            # Map collections for every scoped reference video
            collections_by_video: dict[str, list[tuple[str, str]]] = {}
            if scoped_ids:
                col_rows = session.execute(
                    select(
                        CollectionVideo.video_id,
                        ReferenceCollection.id,
                        ReferenceCollection.name,
                    )
                    .join(
                        ReferenceCollection,
                        ReferenceCollection.id == CollectionVideo.collection_id,
                    )
                    .where(CollectionVideo.video_id.in_(scoped_ids))
                    .order_by(ReferenceCollection.name.asc())
                ).all()
                for vid, cid, cname in col_rows:
                    collections_by_video.setdefault(str(vid), []).append((str(cid), str(cname)))

            query_inputs = self._load_video_visual_inputs(session, query_video_id)

            # Resolve active visual index & query embeddings for sub-linear USearch retrieval
            target_mv_id = model_version_id or _get_active_model_version_id(session)
            active_idx: IndexVersion | None = None
            if target_mv_id:
                active_idx = session.scalar(
                    select(IndexVersion)
                    .where(
                        IndexVersion.index_type == "visual_vector",
                        IndexVersion.model_version_id == target_mv_id,
                        IndexVersion.status == "active",
                    )
                    .order_by(IndexVersion.updated_at.desc())
                    .limit(1)
                )
            if active_idx is None and model_version_id is None:
                active_idx = session.scalar(
                    select(IndexVersion)
                    .where(
                        IndexVersion.index_type == "visual_vector",
                        IndexVersion.status == "active",
                    )
                    .order_by(IndexVersion.updated_at.desc())
                    .limit(1)
                )

            emb_model_key: str | None = None
            emb_model_tag: str | None = None
            emb_model_fmt: str | None = None
            use_vector_index = False
            query_embs: tuple[list[str], np.ndarray[Any, np.dtype[np.float32]]] | None = None
            candidate_ref_ids: set[str] = set()
            indexed_ref_count = 0

            # Stage 1: Always detect exact SHA-256 file matches across scoped references
            for ref_vid in scoped_refs:
                if ref_vid.sha256_checksum == query_video.sha256_checksum:
                    candidate_ref_ids.add(ref_vid.id)

            # Stage 2: Sub-linear USearch retrieval when active index + query embeddings exist
            if active_idx is not None and active_idx.model_version_id and scoped_ids:
                idx_mv = session.get(ModelVersion, active_idx.model_version_id)
                idx_reg = session.get(ModelRegistry, idx_mv.model_id) if idx_mv else None
                if idx_mv and idx_reg:
                    emb_model_key = idx_reg.model_key
                    emb_model_tag = idx_mv.version_tag
                    emb_model_fmt = idx_mv.format

                indexed_ref_ids = set(
                    session.scalars(
                        select(ExtractedFrame.video_id)
                        .join(FrameEmbedding, FrameEmbedding.frame_id == ExtractedFrame.id)
                        .where(
                            FrameEmbedding.index_version_id == active_idx.id,
                            ExtractedFrame.video_id.in_(scoped_ids),
                        )
                        .distinct()
                    ).all()
                )
                indexed_ref_count = len(indexed_ref_ids)

                q_emb_rows = [
                    (str(fid), int(dim), int(off), str(rel))
                    for fid, dim, off, rel in session.execute(
                        select(
                            FrameEmbedding.frame_id,
                            FrameEmbedding.embedding_dim,
                            FrameEmbedding.storage_offset_bytes,
                            FrameEmbedding.storage_relative_path,
                        )
                        .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                        .where(
                            ExtractedFrame.video_id == query_video_id,
                            FrameEmbedding.model_version_id == active_idx.model_version_id,
                        )
                        .order_by(ExtractedFrame.frame_index.asc())
                    ).all()
                ]

                if q_emb_rows and indexed_ref_count > 0:
                    try:
                        query_embs = load_video_embedding_matrix(
                            artifacts_dir=self._artifacts_dir,
                            embedding_rows=q_emb_rows,
                        )
                        backend = self._load_backend(active_idx)
                        if query_embs[1].size > 0 and backend.size() > 0:
                            oversample = (
                                max(top_k_per_frame * 3, 30)
                                if collection_id
                                else max(top_k_per_frame, 10)
                            )
                            batch_hits = backend.search_batch(query_embs[1], top_k=oversample)
                            hit_keys = {
                                hit.vector_key
                                for row_hits in batch_hits
                                for hit in row_hits
                                if hit.cosine_similarity >= 0.68
                            }
                            if hit_keys:
                                key_to_vid = session.execute(
                                    select(FrameEmbedding.vector_key, ExtractedFrame.video_id)
                                    .join(
                                        ExtractedFrame,
                                        ExtractedFrame.id == FrameEmbedding.frame_id,
                                    )
                                    .where(
                                        FrameEmbedding.index_version_id == active_idx.id,
                                        FrameEmbedding.vector_key.in_(hit_keys),
                                        ExtractedFrame.video_id.in_(scoped_ids),
                                    )
                                ).all()
                                for _, ref_vid_id in key_to_vid:
                                    candidate_ref_ids.add(str(ref_vid_id))
                            use_vector_index = True
                    except (PathSecurityError, ValueError, OSError, RuntimeError):
                        use_vector_index = False

            # Stage 3: Perceptual fallback when no vector index is usable yet
            search_mode = "vector_index" if use_vector_index else "perceptual_fallback"
            if not use_vector_index:
                candidate_ref_ids.update(scoped_ids)

            matches: list[LibraryVideoMatch] = []
            for ref_id in candidate_ref_ids:
                ref_vid = scoped_by_id[ref_id]
                ref_inputs = self._load_video_visual_inputs(session, ref_id)
                ref_embs = None
                emb_status = "unavailable_no_model"
                if (
                    use_vector_index
                    and active_idx is not None
                    and active_idx.model_version_id
                    and query_embs is not None
                ):
                    r_emb_rows = [
                        (str(fid), int(dim), int(off), str(rel))
                        for fid, dim, off, rel in session.execute(
                            select(
                                FrameEmbedding.frame_id,
                                FrameEmbedding.embedding_dim,
                                FrameEmbedding.storage_offset_bytes,
                                FrameEmbedding.storage_relative_path,
                            )
                            .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                            .where(
                                ExtractedFrame.video_id == ref_id,
                                FrameEmbedding.model_version_id == active_idx.model_version_id,
                            )
                            .order_by(ExtractedFrame.frame_index.asc())
                        ).all()
                    ]
                    if r_emb_rows:
                        with contextlib.suppress(PathSecurityError):
                            ref_embs = load_video_embedding_matrix(
                                artifacts_dir=self._artifacts_dir,
                                embedding_rows=r_emb_rows,
                            )
                            if ref_embs[1].size > 0:
                                emb_status = "used"
                            else:
                                emb_status = "unavailable_missing_embeddings"
                    else:
                        emb_status = "unavailable_missing_embeddings"

                exact_file = query_video.sha256_checksum == ref_vid.sha256_checksum
                cmp = compare_video_frames(
                    exact_file_match=exact_file,
                    query_frames=query_inputs,
                    target_frames=ref_inputs,
                    query_embeddings=query_embs if emb_status == "used" else None,
                    target_embeddings=ref_embs if emb_status == "used" else None,
                    embedding_layer_status=emb_status,
                    embedding_model_key=emb_model_key,
                    embedding_model_version_tag=emb_model_tag,
                    embedding_model_format=emb_model_fmt,
                    max_pairs=max_pairs_per_video,
                )

                if not exact_file and cmp.summary.notable_pair_count == 0:
                    continue

                matches.append(
                    LibraryVideoMatch(
                        reference_video_id=ref_vid.id,
                        reference_video_name=ref_vid.display_name,
                        collections=collections_by_video.get(ref_vid.id, []),
                        exact_file_match=exact_file,
                        exact_frame_match_count=cmp.summary.exact_frame_match_count,
                        notable_pair_count=cmp.summary.notable_pair_count,
                        strong_visual_pair_count=cmp.summary.strong_visual_pair_count,
                        max_phash_similarity=cmp.summary.max_phash_similarity,
                        max_dhash_similarity=cmp.summary.max_dhash_similarity,
                        max_color_hist_similarity=cmp.summary.max_color_hist_similarity,
                        max_clip_cosine=cmp.summary.max_clip_cosine,
                        top_pairs=cmp.pairs,
                    )
                )

            matches.sort(
                key=lambda m: (
                    1 if m.exact_file_match else 0,
                    m.max_clip_cosine if m.max_clip_cosine is not None else -1.0,
                    m.strong_visual_pair_count,
                    m.max_phash_similarity if m.max_phash_similarity is not None else -1.0,
                ),
                reverse=True,
            )

            limitations: list[str] = [
                (
                    f"Searched strictly against {len(scoped_refs)} local reference "
                    f"{'video' if len(scoped_refs) == 1 else 'videos'}"
                    + (f" in collection '{collection_name}'." if collection_name else ".")
                ),
                (
                    "Visual similarity against local references does not establish copyright "
                    "ownership, licensing, or legal clearance."
                ),
                (
                    "Quick visual library search compares representative keyframes directly; run "
                    "Match Segments for temporal alignment, transformation checks, and audio "
                    "fusion."
                ),
            ]
            if not use_vector_index:
                limitations.append(
                    "Vector index search was unavailable (no active ONNX index or query "
                    "embeddings); fell back to local exact & perceptual frame hashing."
                )
            elif indexed_ref_count < len(scoped_refs):
                unindexed = len(scoped_refs) - indexed_ref_count
                noun_verb = "video is" if unindexed == 1 else "videos are"
                limitations.append(
                    f"{unindexed} scoped reference {noun_verb} "
                    "not yet indexed under the active AI model and could only be checked for exact "
                    "file matches."
                )

            return LibrarySearchResult(
                query_video_id=query_video_id,
                query_video_name=query_video.display_name,
                collection_id=collection_id,
                collection_name=collection_name,
                searched_reference_count=len(scoped_refs),
                indexed_reference_count=indexed_ref_count,
                index_version_id=active_idx.id if active_idx and use_vector_index else None,
                search_mode=search_mode,
                perceptual_algorithm_version=PERCEPTUAL_ALGORITHM_VERSION,
                embedding_model_key=emb_model_key if use_vector_index else None,
                embedding_model_version_tag=emb_model_tag if use_vector_index else None,
                embedding_model_format=emb_model_fmt if use_vector_index else None,
                matches=matches[:max_results],
                limitations=limitations,
            )

    def retrieve_candidate_video_ids(
        self,
        session: Session,
        *,
        index_version: IndexVersion,
        query_matrices: list[np.ndarray[Any, np.dtype[np.float32]]],
        scoped_video_ids: set[str],
        top_k_per_frame: int = 12,
        min_cosine: float = 0.68,
    ) -> list[str]:
        """Retrieve ranked candidate reference video IDs from the active USearch index.

        Accepts one or more query matrices (e.g., original frames + horizontally mirrored frames)
        so query-time augmentation reuses the single 1x reference index without duplicating vectors.
        """
        if not scoped_video_ids or not query_matrices:
            return []

        with self._lock:
            backend = self._load_backend(index_version)
            if backend.size() == 0:
                return []

            oversample = max(top_k_per_frame * 2, 24)
            key_best_sim: dict[int, float] = {}
            for mat in query_matrices:
                if mat.size == 0:
                    continue
                batch_hits = backend.search_batch(mat, top_k=oversample)
                for row_hits in batch_hits:
                    for hit in row_hits:
                        if hit.cosine_similarity < min_cosine:
                            continue
                        prev = key_best_sim.get(hit.vector_key)
                        if prev is None or hit.cosine_similarity > prev:
                            key_best_sim[hit.vector_key] = float(hit.cosine_similarity)

            if not key_best_sim:
                return []

            rows = session.execute(
                select(FrameEmbedding.vector_key, ExtractedFrame.video_id)
                .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                .where(
                    FrameEmbedding.index_version_id == index_version.id,
                    FrameEmbedding.vector_key.in_(list(key_best_sim.keys())),
                    ExtractedFrame.video_id.in_(list(scoped_video_ids)),
                )
            ).all()

            video_scores: dict[str, tuple[int, float]] = {}
            for vector_key, vid_id in rows:
                vid_str = str(vid_id)
                sim = key_best_sim.get(int(vector_key), 0.0)
                cnt, best = video_scores.get(vid_str, (0, 0.0))
                video_scores[vid_str] = (cnt + 1, max(best, sim))

            ranked = sorted(
                video_scores.items(),
                key=lambda kv: (kv[1][1], kv[1][0]),
                reverse=True,
            )
            return [vid_id for vid_id, _ in ranked]
