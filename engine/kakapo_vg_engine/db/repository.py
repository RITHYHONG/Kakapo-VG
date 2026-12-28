"""Transactional repository layer for Kakapo VG SQLite persistence."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from kakapo_vg_engine.config import DEFAULT_SETTINGS
from kakapo_vg_engine.contracts.schemas import (
    TERMINAL_JOB_STATUSES,
    DashboardStatsData,
    JobEventDTO,
    JobRecordDTO,
    JobStatus,
    ProcessingProfile,
    VideoMetadataDTO,
    VideoRecordDTO,
    VideoRole,
    utc_now_iso,
)
from kakapo_vg_engine.db.models import (
    ApplicationSetting,
    IndexVersion,
    Match,
    ScanJob,
    Video,
    VideoMetadata,
)
from kakapo_vg_engine.media.ffprobe import ProbedMediaInfo

ALLOWED_SETTING_KEYS: frozenset[str] = frozenset(DEFAULT_SETTINGS.keys())


def seed_default_settings(session: Session) -> None:
    """Populate default application_settings rows without overwriting existing user preferences."""
    now = utc_now_iso()
    existing_keys = set(session.scalars(select(ApplicationSetting.key)).all())
    added = False
    for key, (category, value) in DEFAULT_SETTINGS.items():
        if key not in existing_keys:
            session.add(
                ApplicationSetting(
                    key=key,
                    value_json=json.dumps(value),
                    category=category,
                    updated_at=now,
                )
            )
            added = True
    if added:
        session.commit()


def get_settings(session: Session) -> tuple[dict[str, Any], dict[str, str]]:
    rows = session.scalars(select(ApplicationSetting).order_by(ApplicationSetting.key)).all()
    settings: dict[str, Any] = {}
    categories: dict[str, str] = {}
    for row in rows:
        settings[row.key] = json.loads(row.value_json)
        categories[row.key] = row.category
    return settings, categories


def update_settings(
    session: Session, updates: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    unknown = [k for k in updates if k not in ALLOWED_SETTING_KEYS]
    if unknown:
        raise ValueError(f"Unsupported setting keys: {', '.join(sorted(unknown))}")

    now = utc_now_iso()
    for key, value in updates.items():
        category = DEFAULT_SETTINGS[key][0]
        existing = session.get(ApplicationSetting, key)
        if existing is None:
            session.add(
                ApplicationSetting(
                    key=key,
                    value_json=json.dumps(value),
                    category=category,
                    updated_at=now,
                )
            )
        else:
            existing.value_json = json.dumps(value)
            existing.updated_at = now
    session.commit()
    return get_settings(session)


def _to_metadata_dto(meta: VideoMetadata | None) -> VideoMetadataDTO | None:
    if meta is None:
        return None
    return VideoMetadataDTO(
        duration_seconds=meta.duration_seconds,
        width=meta.width,
        height=meta.height,
        fps=meta.fps,
        video_codec=meta.video_codec,
        video_profile=meta.video_profile,
        pixel_format=meta.pixel_format,
        audio_codec=meta.audio_codec,
        audio_sample_rate=meta.audio_sample_rate,
        audio_channels=meta.audio_channels,
        bitrate_bps=meta.bitrate_bps,
        stream_count=meta.stream_count,
        video_stream_count=meta.video_stream_count,
        audio_stream_count=meta.audio_stream_count,
        has_audio=bool(meta.has_audio),
        creation_time_utc=meta.creation_time_utc,
        ffprobe_version=meta.ffprobe_version,
        extracted_at=meta.extracted_at,
    )


def _to_video_dto(video: Video, duplicate_count: int = 0) -> VideoRecordDTO:
    return VideoRecordDTO(
        id=video.id,
        role=VideoRole(video.role),
        display_name=video.display_name,
        original_filename=video.original_filename,
        source_path=video.source_path,
        file_size_bytes=video.file_size_bytes,
        sha256_checksum=video.sha256_checksum,
        mime_type=video.mime_type,
        container_format=video.container_format,
        import_status=video.import_status,
        indexing_status=video.indexing_status,
        notes=video.notes,
        created_at=video.created_at,
        updated_at=video.updated_at,
        metadata=_to_metadata_dto(video.video_metadata),
        duplicate_count=duplicate_count,
    )


def to_job_dto(
    job: ScanJob, video_name: str | None = None, include_events: bool = False
) -> JobRecordDTO:
    events_dto: list[JobEventDTO] = []
    if include_events:
        for ev in job.events:
            details = json.loads(ev.details_json) if ev.details_json else None
            events_dto.append(
                JobEventDTO(
                    id=ev.id,
                    job_id=ev.job_id,
                    from_status=ev.from_status,
                    to_status=ev.to_status,
                    level=ev.level,
                    message=ev.message,
                    progress_percent=ev.progress_percent,
                    details=details,
                    created_at=ev.created_at,
                )
            )
    return JobRecordDTO(
        id=job.id,
        video_id=job.video_id,
        video_name=video_name,
        job_type=job.job_type,
        status=JobStatus(job.status),
        profile=ProcessingProfile(job.profile),
        progress_percent=job.progress_percent,
        current_step_message=job.current_step_message,
        correlation_id=job.correlation_id,
        error_code=job.error_code,
        error_message=job.error_message,
        recoverable=bool(job.recoverable),
        retry_of_job_id=job.retry_of_job_id,
        started_at=job.started_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        events=events_dto,
    )


def create_video_with_metadata(
    session: Session,
    *,
    role: VideoRole,
    display_name: str,
    original_filename: str,
    source_path: str,
    file_size_bytes: int,
    sha256_checksum: str,
    probed: ProbedMediaInfo,
    notes: str | None = None,
) -> tuple[VideoRecordDTO, list[str]]:
    """Persist a validated video and its technical FFprobe metadata atomically."""
    now = utc_now_iso()
    video_id = str(uuid.uuid4())

    existing_duplicate_ids = list(
        session.scalars(
            select(Video.id).where(Video.sha256_checksum == sha256_checksum)
        ).all()
    )

    video = Video(
        id=video_id,
        role=role.value,
        display_name=display_name,
        original_filename=original_filename,
        source_path=source_path,
        managed_copy_path=None,
        file_size_bytes=file_size_bytes,
        sha256_checksum=sha256_checksum,
        mime_type=probed.mime_type,
        container_format=probed.container_format,
        import_status="imported",
        indexing_status="not_indexed",
        notes=notes,
        created_at=now,
        updated_at=now,
    )
    metadata = VideoMetadata(
        video_id=video_id,
        duration_seconds=probed.duration_seconds,
        width=probed.width,
        height=probed.height,
        fps=probed.fps,
        video_codec=probed.video_codec,
        video_profile=probed.video_profile,
        pixel_format=probed.pixel_format,
        audio_codec=probed.audio_codec,
        audio_sample_rate=probed.audio_sample_rate,
        audio_channels=probed.audio_channels,
        bitrate_bps=probed.bitrate_bps,
        stream_count=probed.stream_count,
        video_stream_count=probed.video_stream_count,
        audio_stream_count=probed.audio_stream_count,
        has_audio=1 if probed.has_audio else 0,
        creation_time_utc=probed.creation_time_utc,
        ffprobe_version=probed.ffprobe_version,
        raw_tags_json=json.dumps(probed.tags) if probed.tags else None,
        extracted_at=now,
    )
    video.video_metadata = metadata
    session.add(video)
    session.flush()

    return _to_video_dto(video, duplicate_count=len(existing_duplicate_ids)), existing_duplicate_ids


def _duplicate_counts_by_sha(session: Session, checksums: list[str]) -> dict[str, int]:
    if not checksums:
        return {}
    stmt = (
        select(Video.sha256_checksum, func.count(Video.id))
        .where(Video.sha256_checksum.in_(checksums))
        .group_by(Video.sha256_checksum)
    )
    return {sha: max(0, count - 1) for sha, count in session.execute(stmt).all()}


def list_videos(
    session: Session,
    *,
    role: VideoRole | None = None,
    search: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[VideoRecordDTO], int]:
    stmt = select(Video).options(selectinload(Video.video_metadata))
    count_stmt = select(func.count(Video.id))

    if role is not None:
        stmt = stmt.where(Video.role == role.value)
        count_stmt = count_stmt.where(Video.role == role.value)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        cond = (
            Video.display_name.ilike(pattern)
            | Video.original_filename.ilike(pattern)
            | Video.sha256_checksum.ilike(pattern)
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(session.scalar(count_stmt) or 0)
    rows = list(
        session.scalars(
            stmt.order_by(Video.created_at.desc()).offset(offset).limit(limit)
        ).all()
    )
    dup_map = _duplicate_counts_by_sha(session, [v.sha256_checksum for v in rows])
    items = [_to_video_dto(v, duplicate_count=dup_map.get(v.sha256_checksum, 0)) for v in rows]
    return items, total


def get_video(session: Session, video_id: str) -> VideoRecordDTO | None:
    video = session.scalar(
        select(Video).options(selectinload(Video.video_metadata)).where(Video.id == video_id)
    )
    if video is None:
        return None
    dup_count = int(
        session.scalar(
            select(func.count(Video.id)).where(
                Video.sha256_checksum == video.sha256_checksum,
                Video.id != video.id,
            )
        )
        or 0
    )
    return _to_video_dto(video, duplicate_count=dup_count)


def delete_video(session: Session, video_id: str) -> bool:
    video = session.get(Video, video_id)
    if video is None:
        return False
    session.delete(video)
    session.commit()
    return True


def list_jobs(
    session: Session,
    *,
    status: JobStatus | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[JobRecordDTO], int]:
    stmt = select(ScanJob)
    count_stmt = select(func.count(ScanJob.id))
    if status is not None:
        stmt = stmt.where(ScanJob.status == status.value)
        count_stmt = count_stmt.where(ScanJob.status == status.value)

    total = int(session.scalar(count_stmt) or 0)
    jobs = list(
        session.scalars(
            stmt.order_by(ScanJob.created_at.desc()).offset(offset).limit(limit)
        ).all()
    )

    video_ids = [j.video_id for j in jobs if j.video_id is not None]
    video_names: dict[str, str] = {}
    if video_ids:
        for vid, name in session.execute(
            select(Video.id, Video.display_name).where(Video.id.in_(video_ids))
        ).all():
            video_names[vid] = name

    return [
        to_job_dto(j, video_name=video_names.get(j.video_id or ""), include_events=False)
        for j in jobs
    ], total


def get_job_with_events(session: Session, job_id: str) -> JobRecordDTO | None:
    job = session.scalar(
        select(ScanJob).options(selectinload(ScanJob.events)).where(ScanJob.id == job_id)
    )
    if job is None:
        return None
    video_name: str | None = None
    if job.video_id:
        video_name = session.scalar(select(Video.display_name).where(Video.id == job.video_id))
    return to_job_dto(job, video_name=video_name, include_events=True)


def get_dashboard_stats(session: Session) -> DashboardStatsData:
    total_videos = int(session.scalar(select(func.count(Video.id))) or 0)
    total_query_videos = int(
        session.scalar(select(func.count(Video.id)).where(Video.role == VideoRole.QUERY.value)) or 0
    )
    total_reference_videos = int(
        session.scalar(select(func.count(Video.id)).where(Video.role == VideoRole.REFERENCE.value))
        or 0
    )
    total_scan_jobs = int(session.scalar(select(func.count(ScanJob.id))) or 0)
    completed_jobs = int(
        session.scalar(
            select(func.count(ScanJob.id)).where(ScanJob.status == JobStatus.COMPLETED.value)
        )
        or 0
    )
    failed_jobs = int(
        session.scalar(
            select(func.count(ScanJob.id)).where(ScanJob.status == JobStatus.FAILED.value)
        )
        or 0
    )
    terminal_values = [s.value for s in TERMINAL_JOB_STATUSES]
    active_jobs = int(
        session.scalar(
            select(func.count(ScanJob.id)).where(ScanJob.status.notin_(terminal_values))
        )
        or 0
    )
    potential_matches = int(
        session.scalar(
            select(func.count(Match.id)).where(Match.risk_category.in_(["MEDIUM", "HIGH"]))
        )
        or 0
    )
    videos_requiring_review = int(
        session.scalar(
            select(func.count(func.distinct(Match.query_video_id))).where(
                Match.risk_category.in_(["MEDIUM", "HIGH", "REVIEW_REQUIRED"])
            )
        )
        or 0
    )
    active_index_count = int(
        session.scalar(
            select(func.count(IndexVersion.id)).where(IndexVersion.status == "active")
        )
        or 0
    )
    corrupted_index_count = int(
        session.scalar(
            select(func.count(IndexVersion.id)).where(IndexVersion.status == "corrupted")
        )
        or 0
    )

    if corrupted_index_count > 0:
        index_health = "corrupted"
    elif active_index_count > 0:
        index_health = "healthy"
    else:
        index_health = "uninitialized"

    recent_jobs, _ = list_jobs(session, limit=8)
    recent_videos, _ = list_videos(session, limit=6)

    return DashboardStatsData(
        total_videos=total_videos,
        total_query_videos=total_query_videos,
        total_reference_videos=total_reference_videos,
        total_scan_jobs=total_scan_jobs,
        completed_jobs=completed_jobs,
        failed_jobs=failed_jobs,
        active_jobs=active_jobs,
        potential_matches=potential_matches,
        videos_requiring_review=videos_requiring_review,
        index_health=index_health,
        active_index_count=active_index_count,
        recent_jobs=recent_jobs,
        recent_videos=recent_videos,
    )
