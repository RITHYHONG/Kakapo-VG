"""Local disk usage telemetry and safe cache cleanup strictly confined to data_dir."""

from __future__ import annotations

import shutil
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.contracts.schemas import StorageCleanupData, StorageSummaryData
from kakapo_vg_engine.db.models import (
    ExtractedFrame,
    FrameEmbedding,
    IndexVersion,
    Report,
    Video,
    VideoAsset,
)


def _dir_usage(directory: Path) -> tuple[int, int]:
    """Return (total_bytes, regular_file_count) inside directory without following symlinks."""
    if not directory.is_dir():
        return 0, 0
    total_bytes = 0
    file_count = 0
    for entry in directory.rglob("*"):
        if entry.is_symlink():
            continue
        if entry.is_file():
            try:
                total_bytes += entry.stat().st_size
                file_count += 1
            except OSError:
                continue
    return total_bytes, file_count


def compute_storage_summary(config: EngineConfig, session: Session) -> StorageSummaryData:
    db_bytes, _ = _dir_usage(config.db_dir)
    thumbnails_bytes, _ = _dir_usage(config.artifacts_dir / "thumbnails")
    frames_bytes, _ = _dir_usage(config.artifacts_dir / "frames")
    previews_bytes, _ = _dir_usage(config.artifacts_dir / "previews")
    embeddings_bytes, _ = _dir_usage(config.artifacts_dir / "embeddings")
    indexes_bytes, _ = _dir_usage(config.artifacts_dir / "indexes")
    reports_bytes, _ = _dir_usage(config.artifacts_dir / "reports")
    models_bytes, _ = _dir_usage(config.models_dir)
    temp_bytes, temp_entry_count = _dir_usage(config.temp_dir)

    thumbnail_count = int(
        session.scalar(
            select(func.count(VideoAsset.id)).where(VideoAsset.asset_type == "thumbnail")
        )
        or 0
    )
    preview_proxy_count = int(
        session.scalar(
            select(func.count(VideoAsset.id)).where(VideoAsset.asset_type == "preview_proxy")
        )
        or 0
    )
    extracted_frame_count = int(session.scalar(select(func.count(ExtractedFrame.id))) or 0)
    embedding_count = int(session.scalar(select(func.count(FrameEmbedding.id))) or 0)
    indexed_vector_count = int(
        session.scalar(
            select(func.coalesce(func.sum(IndexVersion.entry_count), 0)).where(
                IndexVersion.index_type == "visual_vector",
                IndexVersion.status == "active",
            )
        )
        or 0
    )
    report_count = int(session.scalar(select(func.count(Report.id))) or 0)

    total_bytes = (
        db_bytes
        + thumbnails_bytes
        + frames_bytes
        + previews_bytes
        + embeddings_bytes
        + indexes_bytes
        + reports_bytes
        + models_bytes
        + temp_bytes
    )
    return StorageSummaryData(
        data_dir=str(config.data_dir),
        db_bytes=db_bytes,
        thumbnails_bytes=thumbnails_bytes,
        frames_bytes=frames_bytes,
        previews_bytes=previews_bytes,
        embeddings_bytes=embeddings_bytes,
        indexes_bytes=indexes_bytes,
        reports_bytes=reports_bytes,
        models_bytes=models_bytes,
        temp_bytes=temp_bytes,
        total_bytes=total_bytes,
        thumbnail_count=thumbnail_count,
        extracted_frame_count=extracted_frame_count,
        preview_proxy_count=preview_proxy_count,
        embedding_count=embedding_count,
        indexed_vector_count=indexed_vector_count,
        report_count=report_count,
        temp_entry_count=temp_entry_count,
    )


def cleanup_storage(
    config: EngineConfig,
    session: Session,
    *,
    active_job_ids: set[str],
    clean_temp: bool = True,
    clean_previews: bool = False,
    clean_orphan_artifacts: bool = False,
) -> StorageCleanupData:
    """Safely remove selected local scratch/cache files without ever touching user source videos."""
    freed_bytes = 0
    removed_files = 0

    if clean_temp and config.temp_dir.is_dir():
        resolved_temp = config.temp_dir.resolve()
        for child in list(resolved_temp.iterdir()):
            if child.name in active_job_ids:
                continue
            if child.is_symlink():
                child.unlink(missing_ok=True)
                removed_files += 1
            elif child.is_dir():
                b, c = _dir_usage(child)
                shutil.rmtree(child, ignore_errors=True)
                freed_bytes += b
                removed_files += c
            elif child.is_file():
                try:
                    freed_bytes += child.stat().st_size
                    child.unlink(missing_ok=True)
                    removed_files += 1
                except OSError:
                    pass

    if clean_previews:
        previews_dir = config.artifacts_dir / "previews"
        if previews_dir.is_dir():
            b, c = _dir_usage(previews_dir)
            for child in list(previews_dir.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
                elif child.is_file() or child.is_symlink():
                    child.unlink(missing_ok=True)
            freed_bytes += b
            removed_files += c
        session.execute(delete(VideoAsset).where(VideoAsset.asset_type == "preview_proxy"))
        session.commit()

    if clean_orphan_artifacts:
        known_video_ids = set(session.scalars(select(Video.id)).all())
        for category in ("thumbnails", "frames", "previews", "embeddings"):
            cat_dir = config.artifacts_dir / category
            if not cat_dir.is_dir():
                continue
            for child in list(cat_dir.iterdir()):
                if child.is_dir() and not child.is_symlink() and child.name not in known_video_ids:
                    b, c = _dir_usage(child)
                    shutil.rmtree(child, ignore_errors=True)
                    freed_bytes += b
                    removed_files += c

        known_report_ids = set(session.scalars(select(Report.id)).all())
        reports_dir = config.artifacts_dir / "reports"
        if reports_dir.is_dir():
            for child in list(reports_dir.iterdir()):
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and child.name not in known_report_ids
                ):
                    b, c = _dir_usage(child)
                    shutil.rmtree(child, ignore_errors=True)
                    freed_bytes += b
                    removed_files += c

    summary = compute_storage_summary(config, session)
    return StorageCleanupData(
        freed_bytes=freed_bytes,
        removed_files=removed_files,
        summary=summary,
    )
