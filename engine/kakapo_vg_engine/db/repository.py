"""Transactional repository layer for Kakapo VG SQLite persistence."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from kakapo_vg_engine.audio.fingerprint import (
    ALGO_CHROMAPRINT_FPCALC,
    AUDIO_CHANNELS,
    AUDIO_SAMPLE_RATE,
    ComputedAudioFingerprint,
)
from kakapo_vg_engine.audio.matcher import IndexedAudioCandidate
from kakapo_vg_engine.config import DEFAULT_SETTINGS
from kakapo_vg_engine.contracts.schemas import (
    TERMINAL_JOB_STATUSES,
    AudioAssetDTO,
    CollectionRefDTO,
    CollectionSummaryDTO,
    DashboardStatsData,
    ExtractedFrameDTO,
    JobEventDTO,
    JobRecordDTO,
    JobStatus,
    MatchEvidenceDTO,
    MatchSegmentDTO,
    ModelDownloadProgressDTO,
    ModelVersionDTO,
    PersistedMatchDTO,
    ProcessingProfile,
    ReportListData,
    ReportRecordDTO,
    RiskCategory,
    SceneDTO,
    SourceCandidateDTO,
    SourceVerificationStatus,
    VideoMatchesData,
    VideoMetadataDTO,
    VideoRecordDTO,
    VideoRole,
    utc_now_iso,
)
from kakapo_vg_engine.db.models import (
    ApplicationSetting,
    AudioAsset,
    AudioFingerprint,
    CollectionAudioAsset,
    CollectionVideo,
    ExtractedFrame,
    FrameEmbedding,
    FrameFingerprint,
    IndexVersion,
    Match,
    MatchEvidence,
    MatchSegment,
    ModelRegistry,
    ModelVersion,
    ReferenceCollection,
    Report,
    ScanJob,
    Scene,
    SourceCandidate,
    Video,
    VideoAsset,
    VideoMetadata,
)
from kakapo_vg_engine.media.ffmpeg import (
    ExtractedFrameInfo,
    GeneratedAssetInfo,
    is_natively_playable,
)
from kakapo_vg_engine.media.ffprobe import ProbedMediaInfo
from kakapo_vg_engine.media.scene_detect import DetectedSceneInfo
from kakapo_vg_engine.vision.embedder import ComputedFrameEmbedding
from kakapo_vg_engine.vision.model_manager import ModelCatalogEntry, ModelDownloadState
from kakapo_vg_engine.vision.perceptual import ComputedFrameFingerprint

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


def _to_video_dto(
    video: Video,
    *,
    duplicate_count: int = 0,
    has_thumbnail: bool = False,
    has_preview_proxy: bool = False,
    extracted_frame_count: int = 0,
    scene_count: int = 0,
    fingerprint_count: int = 0,
    embedding_count: int = 0,
    embedded_model_key: str | None = None,
    indexed_model_version_id: str | None = None,
    audio_asset_id: str | None = None,
    audio_fingerprint_count: int = 0,
    audio_algorithm: str | None = None,
    matched_segment_count: int = 0,
    report_count: int = 0,
    latest_report_risk: RiskCategory | None = None,
    source_candidate_count: int = 0,
    collections: list[CollectionRefDTO] | None = None,
) -> VideoRecordDTO:
    meta = video.video_metadata
    native_supported = (
        is_natively_playable(
            video.container_format,
            meta.video_codec,
            meta.audio_codec,
            has_audio=bool(meta.has_audio),
            filename=video.original_filename,
            mime_type=video.mime_type,
        )
        if meta is not None
        else False
    )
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
        metadata=_to_metadata_dto(meta),
        duplicate_count=duplicate_count,
        has_thumbnail=has_thumbnail,
        has_preview_proxy=has_preview_proxy,
        native_preview_supported=native_supported,
        extracted_frame_count=extracted_frame_count,
        scene_count=scene_count,
        fingerprint_count=fingerprint_count,
        embedding_count=embedding_count,
        embedded_model_key=embedded_model_key,
        indexed_model_version_id=indexed_model_version_id,
        audio_asset_id=audio_asset_id,
        audio_fingerprint_count=audio_fingerprint_count,
        audio_algorithm=audio_algorithm,
        matched_segment_count=matched_segment_count,
        report_count=report_count,
        latest_report_risk=latest_report_risk,
        source_candidate_count=source_candidate_count,
        collections=collections or [],
    )


def _to_frame_dto(frame: ExtractedFrame) -> ExtractedFrameDTO:
    return ExtractedFrameDTO(
        id=frame.id,
        video_id=frame.video_id,
        scene_id=frame.scene_id,
        frame_index=frame.frame_index,
        timestamp_sec=frame.timestamp_sec,
        extraction_mode=frame.extraction_mode,
        width=frame.width,
        height=frame.height,
        sha256_checksum=frame.sha256_checksum,
        is_representative=bool(frame.is_representative),
        created_at=frame.created_at,
    )


@dataclass(frozen=True)
class _VideoEnrichment:
    thumb_ids: set[str]
    proxy_ids: set[str]
    frame_counts: dict[str, int]
    scene_counts: dict[str, int]
    fp_counts: dict[str, int]
    emb_counts: dict[str, int]
    emb_model_keys: dict[str, str]
    indexed_mv_map: dict[str, str]
    audio_asset_ids: dict[str, str]
    audio_fp_counts: dict[str, int]
    audio_algorithms: dict[str, str]
    matched_segment_counts: dict[str, int]
    report_counts: dict[str, int]
    latest_report_risks: dict[str, RiskCategory]
    source_candidate_counts: dict[str, int]
    collections_map: dict[str, list[CollectionRefDTO]]


def _video_enrichment_maps(session: Session, video_ids: list[str]) -> _VideoEnrichment:
    if not video_ids:
        return _VideoEnrichment(
            set(), set(), {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}
        )
    asset_rows = session.execute(
        select(VideoAsset.video_id, VideoAsset.asset_type).where(
            VideoAsset.video_id.in_(video_ids),
            VideoAsset.asset_type.in_(["thumbnail", "preview_proxy"]),
        )
    ).all()
    thumb_ids: set[str] = set()
    proxy_ids: set[str] = set()
    for vid, atype in asset_rows:
        if atype == "thumbnail":
            thumb_ids.add(vid)
        elif atype == "preview_proxy":
            proxy_ids.add(vid)

    frame_counts = {
        vid: int(cnt)
        for vid, cnt in session.execute(
            select(ExtractedFrame.video_id, func.count(ExtractedFrame.id))
            .where(ExtractedFrame.video_id.in_(video_ids))
            .group_by(ExtractedFrame.video_id)
        ).all()
    }
    scene_counts = {
        vid: int(cnt)
        for vid, cnt in session.execute(
            select(Scene.video_id, func.count(Scene.id))
            .where(Scene.video_id.in_(video_ids))
            .group_by(Scene.video_id)
        ).all()
    }
    fp_counts = {
        vid: int(cnt)
        for vid, cnt in session.execute(
            select(ExtractedFrame.video_id, func.count(FrameFingerprint.id))
            .join(FrameFingerprint, FrameFingerprint.frame_id == ExtractedFrame.id)
            .where(ExtractedFrame.video_id.in_(video_ids))
            .group_by(ExtractedFrame.video_id)
        ).all()
    }

    active_setting = session.get(ApplicationSetting, "processing.active_visual_model")
    active_model_ver_id: str | None = (
        json.loads(active_setting.value_json) if active_setting is not None else None
    )

    emb_rows = session.execute(
        select(
            ExtractedFrame.video_id,
            FrameEmbedding.model_version_id,
            ModelRegistry.model_key,
            ModelVersion.format,
            func.count(FrameEmbedding.id),
        )
        .join(FrameEmbedding, FrameEmbedding.frame_id == ExtractedFrame.id)
        .join(ModelVersion, ModelVersion.id == FrameEmbedding.model_version_id)
        .join(ModelRegistry, ModelRegistry.id == ModelVersion.model_id)
        .where(ExtractedFrame.video_id.in_(video_ids))
        .group_by(
            ExtractedFrame.video_id,
            FrameEmbedding.model_version_id,
            ModelRegistry.model_key,
            ModelVersion.format,
        )
    ).all()

    emb_counts: dict[str, int] = {}
    emb_model_keys: dict[str, str] = {}
    emb_is_active: set[str] = set()
    for vid, mv_id, mkey, mfmt, cnt in emb_rows:
        label = f"{mkey} ({mfmt})"
        if vid not in emb_counts or (
            active_model_ver_id and mv_id == active_model_ver_id
        ) or (vid not in emb_is_active and int(cnt) > emb_counts[vid]):
            emb_counts[vid] = int(cnt)
            emb_model_keys[vid] = label
            if active_model_ver_id and mv_id == active_model_ver_id:
                emb_is_active.add(vid)

    indexed_mv_rows = session.execute(
        select(ExtractedFrame.video_id, FrameEmbedding.model_version_id)
        .join(FrameEmbedding, FrameEmbedding.frame_id == ExtractedFrame.id)
        .join(IndexVersion, IndexVersion.id == FrameEmbedding.index_version_id)
        .where(
            ExtractedFrame.video_id.in_(video_ids),
            IndexVersion.status == "active",
        )
        .distinct()
    ).all()
    indexed_mv_map: dict[str, str] = {}
    for vid, mv_id in indexed_mv_rows:
        if vid not in indexed_mv_map or (active_model_ver_id and mv_id == active_model_ver_id):
            indexed_mv_map[str(vid)] = str(mv_id)

    col_rows = session.execute(
        select(
            CollectionVideo.video_id,
            ReferenceCollection.id,
            ReferenceCollection.name,
        )
        .join(ReferenceCollection, ReferenceCollection.id == CollectionVideo.collection_id)
        .where(CollectionVideo.video_id.in_(video_ids))
        .order_by(ReferenceCollection.name.asc())
    ).all()
    collections_map: dict[str, list[CollectionRefDTO]] = {}
    for vid, cid, cname in col_rows:
        collections_map.setdefault(str(vid), []).append(
            CollectionRefDTO(id=str(cid), name=str(cname))
        )

    audio_rows = session.execute(
        select(
            AudioAsset.video_id,
            AudioAsset.id,
            AudioFingerprint.algorithm,
            AudioFingerprint.subfingerprint_count,
        )
        .outerjoin(AudioFingerprint, AudioFingerprint.audio_asset_id == AudioAsset.id)
        .where(AudioAsset.video_id.in_(video_ids))
        .order_by(AudioFingerprint.created_at.desc())
    ).all()
    audio_asset_ids: dict[str, str] = {}
    audio_fp_counts: dict[str, int] = {}
    audio_algorithms: dict[str, str] = {}
    for audio_vid, aid, algo, sub_cnt in audio_rows:
        if audio_vid is None:
            continue
        vid_s = str(audio_vid)
        aid_s = str(aid)
        if vid_s not in audio_asset_ids:
            audio_asset_ids[vid_s] = aid_s
        if algo is not None and sub_cnt is not None:
            algo_s = str(algo)
            if vid_s not in audio_algorithms or (
                algo_s == ALGO_CHROMAPRINT_FPCALC
                and audio_algorithms[vid_s] != ALGO_CHROMAPRINT_FPCALC
            ):
                audio_asset_ids[vid_s] = aid_s
                audio_algorithms[vid_s] = algo_s
                audio_fp_counts[vid_s] = int(sub_cnt)

    matched_seg_counts = {
        str(vid): int(cnt)
        for vid, cnt in session.execute(
            select(Match.query_video_id, func.count(MatchSegment.id))
            .join(MatchSegment, MatchSegment.match_id == Match.id)
            .where(Match.query_video_id.in_(video_ids))
            .group_by(Match.query_video_id)
        ).all()
    }

    report_counts: dict[str, int] = {}
    latest_report_risks: dict[str, RiskCategory] = {}
    rep_rows = session.execute(
        select(Report.video_id, Report.overall_risk)
        .where(Report.video_id.in_(video_ids))
        .order_by(Report.created_at.desc())
    ).all()
    for rep_vid, rep_risk in rep_rows:
        vid_s = str(rep_vid)
        report_counts[vid_s] = report_counts.get(vid_s, 0) + 1
        if vid_s not in latest_report_risks:
            latest_report_risks[vid_s] = RiskCategory(str(rep_risk))

    source_candidate_counts = {
        str(vid): int(cnt)
        for vid, cnt in session.execute(
            select(SourceCandidate.query_video_id, func.count(SourceCandidate.id))
            .where(SourceCandidate.query_video_id.in_(video_ids))
            .group_by(SourceCandidate.query_video_id)
        ).all()
    }

    return _VideoEnrichment(
        thumb_ids=thumb_ids,
        proxy_ids=proxy_ids,
        frame_counts=frame_counts,
        scene_counts=scene_counts,
        fp_counts=fp_counts,
        emb_counts=emb_counts,
        emb_model_keys=emb_model_keys,
        indexed_mv_map=indexed_mv_map,
        audio_asset_ids=audio_asset_ids,
        audio_fp_counts=audio_fp_counts,
        audio_algorithms=audio_algorithms,
        matched_segment_counts=matched_seg_counts,
        report_counts=report_counts,
        latest_report_risks=latest_report_risks,
        source_candidate_counts=source_candidate_counts,
        collections_map=collections_map,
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
    collection_id: str | None = None,
    duplicates_only: bool = False,
    search: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[VideoRecordDTO], int]:
    stmt = select(Video).options(selectinload(Video.video_metadata))
    count_stmt = select(func.count(Video.id))

    if role is not None:
        stmt = stmt.where(Video.role == role.value)
        count_stmt = count_stmt.where(Video.role == role.value)

    if collection_id and collection_id.strip():
        col_subq = select(CollectionVideo.video_id).where(
            CollectionVideo.collection_id == collection_id.strip()
        )
        stmt = stmt.where(Video.id.in_(col_subq))
        count_stmt = count_stmt.where(Video.id.in_(col_subq))

    if duplicates_only:
        dup_sha_subq = (
            select(Video.sha256_checksum)
            .group_by(Video.sha256_checksum)
            .having(func.count(Video.id) > 1)
        )
        stmt = stmt.where(Video.sha256_checksum.in_(dup_sha_subq))
        count_stmt = count_stmt.where(Video.sha256_checksum.in_(dup_sha_subq))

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
    enr = _video_enrichment_maps(session, [v.id for v in rows])
    items = [
        _to_video_dto(
            v,
            duplicate_count=dup_map.get(v.sha256_checksum, 0),
            has_thumbnail=v.id in enr.thumb_ids,
            has_preview_proxy=v.id in enr.proxy_ids,
            extracted_frame_count=enr.frame_counts.get(v.id, 0),
            scene_count=enr.scene_counts.get(v.id, 0),
            fingerprint_count=enr.fp_counts.get(v.id, 0),
            embedding_count=enr.emb_counts.get(v.id, 0),
            embedded_model_key=enr.emb_model_keys.get(v.id),
            indexed_model_version_id=enr.indexed_mv_map.get(v.id),
            audio_asset_id=enr.audio_asset_ids.get(v.id),
            audio_fingerprint_count=enr.audio_fp_counts.get(v.id, 0),
            audio_algorithm=enr.audio_algorithms.get(v.id),
            matched_segment_count=enr.matched_segment_counts.get(v.id, 0),
            report_count=enr.report_counts.get(v.id, 0),
            latest_report_risk=enr.latest_report_risks.get(v.id),
            source_candidate_count=enr.source_candidate_counts.get(v.id, 0),
            collections=enr.collections_map.get(v.id, []),
        )
        for v in rows
    ]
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
    enr = _video_enrichment_maps(session, [video.id])
    return _to_video_dto(
        video,
        duplicate_count=dup_count,
        has_thumbnail=video.id in enr.thumb_ids,
        has_preview_proxy=video.id in enr.proxy_ids,
        extracted_frame_count=enr.frame_counts.get(video.id, 0),
        scene_count=enr.scene_counts.get(video.id, 0),
        fingerprint_count=enr.fp_counts.get(video.id, 0),
        embedding_count=enr.emb_counts.get(video.id, 0),
        embedded_model_key=enr.emb_model_keys.get(video.id),
        indexed_model_version_id=enr.indexed_mv_map.get(video.id),
        audio_asset_id=enr.audio_asset_ids.get(video.id),
        audio_fingerprint_count=enr.audio_fp_counts.get(video.id, 0),
        audio_algorithm=enr.audio_algorithms.get(video.id),
        matched_segment_count=enr.matched_segment_counts.get(video.id, 0),
        report_count=enr.report_counts.get(video.id, 0),
        latest_report_risk=enr.latest_report_risks.get(video.id),
        source_candidate_count=enr.source_candidate_counts.get(video.id, 0),
        collections=enr.collections_map.get(video.id, []),
    )


def upsert_video_asset(
    session: Session,
    *,
    video_id: str,
    asset_type: str,
    asset: GeneratedAssetInfo,
) -> VideoAsset:
    """Atomically replace a single derived asset (thumbnail or preview_proxy) for a video."""
    now = utc_now_iso()
    session.execute(
        delete(VideoAsset).where(
            VideoAsset.video_id == video_id,
            VideoAsset.asset_type == asset_type,
        )
    )
    row = VideoAsset(
        id=str(uuid.uuid4()),
        video_id=video_id,
        asset_type=asset_type,
        relative_path=asset.relative_path,
        file_size_bytes=asset.file_size_bytes,
        sha256_checksum=asset.sha256_checksum,
        mime_type=asset.mime_type,
        width=asset.width,
        height=asset.height,
        created_at=now,
    )
    session.add(row)
    video = session.get(Video, video_id)
    if video is not None:
        video.updated_at = now
    session.commit()
    return row


def get_video_asset(session: Session, video_id: str, asset_type: str) -> VideoAsset | None:
    return session.scalar(
        select(VideoAsset)
        .where(VideoAsset.video_id == video_id, VideoAsset.asset_type == asset_type)
        .order_by(VideoAsset.created_at.desc())
        .limit(1)
    )


def replace_scenes(
    session: Session,
    *,
    video_id: str,
    scenes: list[DetectedSceneInfo],
) -> list[Scene]:
    """Atomically replace persisted scenes for a video."""
    now = utc_now_iso()
    session.execute(delete(Scene).where(Scene.video_id == video_id))
    rows: list[Scene] = []
    for item in scenes:
        row = Scene(
            id=str(uuid.uuid4()),
            video_id=video_id,
            scene_index=item.scene_index,
            start_time_sec=item.start_time_sec,
            end_time_sec=item.end_time_sec,
            start_frame=item.start_frame,
            end_frame=item.end_frame,
            detector_name=item.detector_name,
            detector_params_json=json.dumps(item.detector_params),
            created_at=now,
        )
        session.add(row)
        rows.append(row)

    video = session.get(Video, video_id)
    if video is not None:
        video.updated_at = now
    session.commit()
    return rows


def list_scenes(
    session: Session,
    video_id: str,
) -> tuple[list[SceneDTO], str | None, float | None]:
    """Return ordered scenes enriched with per-scene frame counts and representative frame IDs."""
    rows = list(
        session.scalars(
            select(Scene).where(Scene.video_id == video_id).order_by(Scene.scene_index.asc())
        ).all()
    )
    video_meta = session.get(VideoMetadata, video_id)
    duration_sec = video_meta.duration_seconds if video_meta else None
    if not rows:
        return [], None, duration_sec

    frame_rows = session.execute(
        select(ExtractedFrame.scene_id, ExtractedFrame.id)
        .where(ExtractedFrame.video_id == video_id, ExtractedFrame.scene_id.is_not(None))
        .order_by(ExtractedFrame.frame_index.asc())
    ).all()
    frame_counts: dict[str, int] = {}
    rep_frame_ids: dict[str, str] = {}
    for sid, fid in frame_rows:
        if sid is None:
            continue
        frame_counts[sid] = frame_counts.get(sid, 0) + 1
        if sid not in rep_frame_ids:
            rep_frame_ids[sid] = fid

    items: list[SceneDTO] = []
    for row in rows:
        params = json.loads(row.detector_params_json) if row.detector_params_json else {}
        items.append(
            SceneDTO(
                id=row.id,
                video_id=row.video_id,
                scene_index=row.scene_index,
                start_time_sec=row.start_time_sec,
                end_time_sec=row.end_time_sec,
                duration_sec=round(max(0.0, row.end_time_sec - row.start_time_sec), 3),
                start_frame=row.start_frame,
                end_frame=row.end_frame,
                detector_name=row.detector_name,
                detector_params=params,
                frame_count=frame_counts.get(row.id, 0),
                representative_frame_id=rep_frame_ids.get(row.id),
                created_at=row.created_at,
            )
        )

    effective_duration = duration_sec if duration_sec else items[-1].end_time_sec
    return items, rows[0].detector_name, effective_duration


def replace_extracted_frames(
    session: Session,
    *,
    video_id: str,
    frames: list[ExtractedFrameInfo],
) -> list[ExtractedFrameDTO]:
    """Atomically replace persisted extracted_frames rows for a video."""
    now = utc_now_iso()
    session.execute(delete(ExtractedFrame).where(ExtractedFrame.video_id == video_id))
    rows: list[ExtractedFrame] = []
    for item in frames:
        row = ExtractedFrame(
            id=str(uuid.uuid4()),
            video_id=video_id,
            scene_id=item.scene_id,
            frame_index=item.frame_index,
            timestamp_sec=item.timestamp_sec,
            extraction_mode=item.extraction_mode,
            width=item.width,
            height=item.height,
            relative_path=item.relative_path,
            sha256_checksum=item.sha256_checksum,
            is_representative=1 if item.is_representative else 0,
            created_at=now,
        )
        session.add(row)
        rows.append(row)

    video = session.get(Video, video_id)
    if video is not None:
        video.updated_at = now
    session.commit()
    return [_to_frame_dto(r) for r in rows]


def list_extracted_frames(
    session: Session,
    video_id: str,
    *,
    scene_id: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> tuple[list[ExtractedFrameDTO], int, str | None]:
    count_stmt = select(func.count(ExtractedFrame.id)).where(ExtractedFrame.video_id == video_id)
    rows_stmt = select(ExtractedFrame).where(ExtractedFrame.video_id == video_id)
    if scene_id:
        count_stmt = count_stmt.where(ExtractedFrame.scene_id == scene_id)
        rows_stmt = rows_stmt.where(ExtractedFrame.scene_id == scene_id)

    total = int(session.scalar(count_stmt) or 0)
    rows = list(
        session.scalars(
            rows_stmt.order_by(ExtractedFrame.frame_index.asc()).offset(offset).limit(limit)
        ).all()
    )
    mode = rows[0].extraction_mode if rows else None
    return [_to_frame_dto(r) for r in rows], total, mode


def get_extracted_frame(session: Session, frame_id: str) -> ExtractedFrame | None:
    return session.get(ExtractedFrame, frame_id)


def upsert_frame_fingerprints(
    session: Session,
    fingerprints: list[ComputedFrameFingerprint],
) -> int:
    """Atomically upsert perceptual fingerprints for extracted frames."""
    if not fingerprints:
        return 0
    now = utc_now_iso()
    frame_ids = [fp.frame_id for fp in fingerprints]
    session.execute(
        delete(FrameFingerprint).where(FrameFingerprint.frame_id.in_(frame_ids))
    )
    for fp in fingerprints:
        session.add(
            FrameFingerprint(
                id=str(uuid.uuid4()),
                frame_id=fp.frame_id,
                phash_hex=fp.phash_hex,
                dhash_hex=fp.dhash_hex,
                color_hist_blob=fp.color_hist_blob,
                algorithm_version=fp.algorithm_version,
                created_at=now,
            )
        )
    session.commit()
    return len(fingerprints)


def replace_video_embeddings(
    session: Session,
    *,
    video_id: str,
    model_version_id: str,
    embeddings: list[ComputedFrameEmbedding],
) -> int:
    """Atomically replace frame_embeddings for a video under a specific model_version_id."""
    now = utc_now_iso()
    frame_ids_subq = select(ExtractedFrame.id).where(ExtractedFrame.video_id == video_id)
    session.execute(
        delete(FrameEmbedding).where(
            FrameEmbedding.frame_id.in_(frame_ids_subq),
            FrameEmbedding.model_version_id == model_version_id,
        )
    )
    for emb in embeddings:
        session.add(
            FrameEmbedding(
                id=str(uuid.uuid4()),
                frame_id=emb.frame_id,
                model_version_id=emb.model_version_id,
                index_version_id=None,
                vector_key=emb.vector_key,
                embedding_dim=emb.embedding_dim,
                dtype=emb.dtype,
                storage_relative_path=emb.storage_relative_path,
                storage_offset_bytes=emb.storage_offset_bytes,
                l2_norm=emb.l2_norm,
                created_at=now,
            )
        )
    video = session.get(Video, video_id)
    if video is not None:
        video.updated_at = now
    session.commit()
    return len(embeddings)


def list_video_frames_with_fingerprints(
    session: Session, video_id: str
) -> list[tuple[ExtractedFrame, FrameFingerprint | None]]:
    """Return ordered extracted frames for a video with optional perceptual fingerprints."""
    rows = session.execute(
        select(ExtractedFrame, FrameFingerprint)
        .outerjoin(FrameFingerprint, FrameFingerprint.frame_id == ExtractedFrame.id)
        .where(ExtractedFrame.video_id == video_id)
        .order_by(ExtractedFrame.frame_index.asc())
    ).all()
    return [(frame, fp) for frame, fp in rows]


def list_video_embeddings_for_model(
    session: Session, video_id: str, model_version_id: str
) -> list[tuple[str, int, int, str]]:
    """Return (frame_id, embedding_dim, storage_offset_bytes, storage_relative_path) rows."""
    rows = session.execute(
        select(
            FrameEmbedding.frame_id,
            FrameEmbedding.embedding_dim,
            FrameEmbedding.storage_offset_bytes,
            FrameEmbedding.storage_relative_path,
        )
        .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
        .where(
            ExtractedFrame.video_id == video_id,
            FrameEmbedding.model_version_id == model_version_id,
        )
        .order_by(ExtractedFrame.frame_index.asc())
    ).all()
    return [(str(fid), int(dim), int(off), str(rel)) for fid, dim, off, rel in rows]


def find_shared_embedding_model_version(
    session: Session,
    query_video_id: str,
    target_video_id: str,
    *,
    preferred_model_version_id: str | None = None,
) -> tuple[ModelVersion, ModelRegistry] | None:
    """Find a model_version_id for which BOTH videos have persisted embeddings."""
    q_models = set(
        session.scalars(
            select(FrameEmbedding.model_version_id)
            .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
            .where(ExtractedFrame.video_id == query_video_id)
            .distinct()
        ).all()
    )
    if not q_models:
        return None
    t_models = set(
        session.scalars(
            select(FrameEmbedding.model_version_id)
            .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
            .where(ExtractedFrame.video_id == target_video_id)
            .distinct()
        ).all()
    )
    shared = q_models & t_models
    if not shared:
        return None

    chosen_id: str | None = None
    if preferred_model_version_id and preferred_model_version_id in shared:
        chosen_id = preferred_model_version_id
    else:
        active_setting = session.get(ApplicationSetting, "processing.active_visual_model")
        active_id = (
            json.loads(active_setting.value_json) if active_setting is not None else None
        )
        if isinstance(active_id, str) and active_id in shared:
            chosen_id = active_id
        else:
            chosen_id = sorted(shared)[0]

    ver = session.get(ModelVersion, chosen_id)
    if ver is None:
        return None
    reg = session.get(ModelRegistry, ver.model_id)
    if reg is None:
        return None
    return ver, reg


def list_model_versions(
    session: Session,
    *,
    catalog_lookup: dict[tuple[str, str, str], ModelCatalogEntry],
    download_states: dict[str, ModelDownloadState | None],
) -> tuple[list[ModelVersionDTO], str | None]:
    active_setting = session.get(ApplicationSetting, "processing.active_visual_model")
    raw_active = json.loads(active_setting.value_json) if active_setting is not None else None
    active_id = str(raw_active) if isinstance(raw_active, str) and raw_active.strip() else None

    rows = session.execute(
        select(ModelVersion, ModelRegistry)
        .join(ModelRegistry, ModelRegistry.id == ModelVersion.model_id)
        .order_by(ModelVersion.file_size_bytes.asc(), ModelRegistry.model_key.asc())
    ).all()

    items: list[ModelVersionDTO] = []
    for ver, reg in rows:
        entry = catalog_lookup.get((reg.model_key, ver.version_tag, ver.format))
        dl = download_states.get(ver.id)
        dl_dto = (
            ModelDownloadProgressDTO(
                status=dl.status,
                bytes_downloaded=dl.bytes_downloaded,
                total_bytes=dl.total_bytes,
                progress_percent=dl.progress_percent,
                error_message=dl.error_message,
            )
            if dl is not None
            else None
        )
        items.append(
            ModelVersionDTO(
                id=ver.id,
                model_id=reg.id,
                model_key=reg.model_key,
                display_name=reg.display_name,
                modality=reg.modality,
                license_spdx=reg.license_spdx,
                commercial_allowed=bool(reg.commercial_allowed),
                embedding_dim=reg.embedding_dim,
                description=entry.description if entry is not None else reg.description,
                version_tag=ver.version_tag,
                format=ver.format,
                file_size_bytes=ver.file_size_bytes,
                expected_sha256=ver.expected_sha256,
                verified_sha256=ver.verified_sha256,
                install_status=ver.install_status,
                is_active=ver.id == active_id and ver.install_status == "installed",
                recommended=entry.recommended if entry is not None else False,
                download_progress=dl_dto,
                created_at=ver.created_at,
            )
        )
    return items, active_id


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
    indexed_reference_count = int(
        session.scalar(
            select(func.count(Video.id)).where(
                Video.role == VideoRole.REFERENCE.value,
                Video.indexing_status == "indexed",
            )
        )
        or 0
    )
    indexed_vector_count = int(
        session.scalar(
            select(func.coalesce(func.sum(IndexVersion.entry_count), 0)).where(
                IndexVersion.index_type == "visual_vector",
                IndexVersion.status == "active",
            )
        )
        or 0
    )
    total_reference_audio = int(
        session.scalar(
            select(func.count(AudioAsset.id)).where(
                AudioAsset.role == VideoRole.REFERENCE.value,
                AudioAsset.video_id.is_(None),
            )
        )
        or 0
    )
    indexed_audio_count = int(
        session.scalar(
            select(func.count(func.distinct(AudioAsset.id)))
            .join(AudioFingerprint, AudioFingerprint.audio_asset_id == AudioAsset.id)
            .where(AudioAsset.role == VideoRole.REFERENCE.value)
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
        indexed_reference_count=indexed_reference_count,
        indexed_vector_count=indexed_vector_count,
        total_reference_audio=total_reference_audio,
        indexed_audio_count=indexed_audio_count,
        recent_jobs=recent_jobs,
        recent_videos=recent_videos,
    )


def list_collections(session: Session) -> list[CollectionSummaryDTO]:
    counts = {
        str(cid): int(cnt)
        for cid, cnt in session.execute(
            select(CollectionVideo.collection_id, func.count(CollectionVideo.video_id)).group_by(
                CollectionVideo.collection_id
            )
        ).all()
    }
    audio_counts = {
        str(cid): int(cnt)
        for cid, cnt in session.execute(
            select(
                CollectionAudioAsset.collection_id, func.count(CollectionAudioAsset.audio_asset_id)
            ).group_by(CollectionAudioAsset.collection_id)
        ).all()
    }
    rows = list(
        session.scalars(
            select(ReferenceCollection).order_by(ReferenceCollection.name.asc())
        ).all()
    )
    return [
        CollectionSummaryDTO(
            id=row.id,
            name=row.name,
            description=row.description,
            video_count=counts.get(row.id, 0),
            audio_count=audio_counts.get(row.id, 0),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    ]


def create_collection(
    session: Session, *, name: str, description: str | None = None
) -> CollectionSummaryDTO:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Collection name cannot be empty.")
    existing = session.scalar(
        select(ReferenceCollection).where(func.lower(ReferenceCollection.name) == cleaned.lower())
    )
    if existing is not None:
        raise ValueError(f"A collection named '{cleaned}' already exists.")

    now = utc_now_iso()
    row = ReferenceCollection(
        id=str(uuid.uuid4()),
        name=cleaned,
        description=description.strip() if description and description.strip() else None,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.commit()
    return CollectionSummaryDTO(
        id=row.id,
        name=row.name,
        description=row.description,
        video_count=0,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def update_collection(
    session: Session,
    collection_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
) -> CollectionSummaryDTO | None:
    row = session.get(ReferenceCollection, collection_id)
    if row is None:
        return None
    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Collection name cannot be empty.")
        clash = session.scalar(
            select(ReferenceCollection).where(
                func.lower(ReferenceCollection.name) == cleaned.lower(),
                ReferenceCollection.id != collection_id,
            )
        )
        if clash is not None:
            raise ValueError(f"A collection named '{cleaned}' already exists.")
        row.name = cleaned
    if description is not None:
        row.description = description.strip() or None
    row.updated_at = utc_now_iso()
    session.commit()

    video_count = int(
        session.scalar(
            select(func.count(CollectionVideo.video_id)).where(
                CollectionVideo.collection_id == collection_id
            )
        )
        or 0
    )
    audio_count = int(
        session.scalar(
            select(func.count(CollectionAudioAsset.audio_asset_id)).where(
                CollectionAudioAsset.collection_id == collection_id
            )
        )
        or 0
    )
    return CollectionSummaryDTO(
        id=row.id,
        name=row.name,
        description=row.description,
        video_count=video_count,
        audio_count=audio_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def delete_collection(session: Session, collection_id: str) -> bool:
    row = session.get(ReferenceCollection, collection_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def add_video_to_collection(session: Session, *, collection_id: str, video_id: str) -> bool:
    if session.get(ReferenceCollection, collection_id) is None:
        raise KeyError("COLLECTION_NOT_FOUND")
    if session.get(Video, video_id) is None:
        raise KeyError("VIDEO_NOT_FOUND")
    existing = session.get(CollectionVideo, (collection_id, video_id))
    if existing is None:
        session.add(
            CollectionVideo(
                collection_id=collection_id,
                video_id=video_id,
                added_at=utc_now_iso(),
            )
        )
        session.commit()
    return True


def remove_video_from_collection(session: Session, *, collection_id: str, video_id: str) -> bool:
    existing = session.get(CollectionVideo, (collection_id, video_id))
    if existing is None:
        return False
    session.delete(existing)
    session.commit()
    return True


def reconcile_reference_staleness_for_model(
    session: Session, active_model_version_id: str
) -> None:
    """Update videos.indexing_status when switching active ONNX model without losing indexes."""
    active_index = session.scalar(
        select(IndexVersion)
        .where(
            IndexVersion.index_type == "visual_vector",
            IndexVersion.model_version_id == active_model_version_id,
            IndexVersion.status == "active",
        )
        .order_by(IndexVersion.updated_at.desc())
        .limit(1)
    )
    indexed_for_active: set[str] = set()
    if active_index is not None:
        indexed_for_active = set(
            session.scalars(
                select(ExtractedFrame.video_id)
                .join(FrameEmbedding, FrameEmbedding.frame_id == ExtractedFrame.id)
                .where(FrameEmbedding.index_version_id == active_index.id)
                .distinct()
            ).all()
        )

    now = utc_now_iso()
    refs = list(
        session.scalars(select(Video).where(Video.role == VideoRole.REFERENCE.value)).all()
    )
    for ref in refs:
        if ref.id in indexed_for_active:
            ref.indexing_status = "indexed"
        elif ref.indexing_status == "indexed":
            ref.indexing_status = "stale"
        ref.updated_at = now
    session.commit()


# ---------------------------------------------------------------------------
# Audio Assets, Audio Fingerprints & Audio Collection Membership (M6)
# ---------------------------------------------------------------------------


def _select_preferred_fingerprint(
    fps: list[AudioFingerprint],
    *,
    preferred_algorithm: str | None = None,
) -> AudioFingerprint | None:
    if not fps:
        return None
    if preferred_algorithm:
        for fp in fps:
            if fp.algorithm == preferred_algorithm:
                return fp
    for fp in fps:
        if fp.algorithm == ALGO_CHROMAPRINT_FPCALC:
            return fp
    return sorted(fps, key=lambda f: f.created_at, reverse=True)[0]


def _audio_asset_collections_map(
    session: Session, assets: list[AudioAsset]
) -> dict[str, list[CollectionRefDTO]]:
    standalone_ids = [a.id for a in assets if a.video_id is None]
    video_ids = [a.video_id for a in assets if a.video_id is not None]
    result: dict[str, list[CollectionRefDTO]] = {}

    if standalone_ids:
        rows = session.execute(
            select(
                CollectionAudioAsset.audio_asset_id,
                ReferenceCollection.id,
                ReferenceCollection.name,
            )
            .join(ReferenceCollection, ReferenceCollection.id == CollectionAudioAsset.collection_id)
            .where(CollectionAudioAsset.audio_asset_id.in_(standalone_ids))
            .order_by(ReferenceCollection.name.asc())
        ).all()
        for aid, cid, cname in rows:
            result.setdefault(str(aid), []).append(CollectionRefDTO(id=str(cid), name=str(cname)))

    if video_ids:
        v_rows = session.execute(
            select(
                CollectionVideo.video_id,
                ReferenceCollection.id,
                ReferenceCollection.name,
            )
            .join(ReferenceCollection, ReferenceCollection.id == CollectionVideo.collection_id)
            .where(CollectionVideo.video_id.in_(video_ids))
            .order_by(ReferenceCollection.name.asc())
        ).all()
        by_video: dict[str, list[CollectionRefDTO]] = {}
        for vid, cid, cname in v_rows:
            by_video.setdefault(str(vid), []).append(
                CollectionRefDTO(id=str(cid), name=str(cname))
            )
        for asset in assets:
            if asset.video_id is not None:
                result[asset.id] = list(by_video.get(asset.video_id, []))

    return result


def _to_audio_asset_dtos(
    session: Session,
    assets: list[AudioAsset],
    *,
    preferred_algorithm: str | None = None,
) -> list[AudioAssetDTO]:
    if not assets:
        return []
    asset_ids = [a.id for a in assets]
    video_ids = [a.video_id for a in assets if a.video_id is not None]
    checksums = [a.sha256_checksum for a in assets]

    dup_counts = {
        str(sha): max(0, int(cnt) - 1)
        for sha, cnt in session.execute(
            select(AudioAsset.sha256_checksum, func.count(AudioAsset.id))
            .where(AudioAsset.sha256_checksum.in_(checksums))
            .group_by(AudioAsset.sha256_checksum)
        ).all()
    }

    video_names: dict[str, str] = {}
    if video_ids:
        video_names = {
            str(vid): str(name)
            for vid, name in session.execute(
                select(Video.id, Video.display_name).where(Video.id.in_(video_ids))
            ).all()
        }

    fps_by_asset: dict[str, list[AudioFingerprint]] = {}
    for fp in session.scalars(
        select(AudioFingerprint).where(AudioFingerprint.audio_asset_id.in_(asset_ids))
    ).all():
        fps_by_asset.setdefault(fp.audio_asset_id, []).append(fp)

    cols_map = _audio_asset_collections_map(session, assets)

    dtos: list[AudioAssetDTO] = []
    for asset in assets:
        chosen_fp = _select_preferred_fingerprint(
            fps_by_asset.get(asset.id, []),
            preferred_algorithm=preferred_algorithm,
        )
        dtos.append(
            AudioAssetDTO(
                id=asset.id,
                video_id=asset.video_id,
                video_display_name=(
                    video_names.get(asset.video_id) if asset.video_id is not None else None
                ),
                role=VideoRole(asset.role),
                source_kind="video" if asset.video_id is not None else "standalone",
                display_name=asset.display_name,
                source_path=asset.source_path,
                duration_seconds=asset.duration_seconds,
                sample_rate=asset.sample_rate,
                channels=asset.channels,
                sha256_checksum=asset.sha256_checksum,
                duplicate_count=dup_counts.get(asset.sha256_checksum, 0),
                algorithm=chosen_fp.algorithm if chosen_fp else None,
                subfingerprint_count=chosen_fp.subfingerprint_count if chosen_fp else 0,
                fingerprint_created_at=chosen_fp.created_at if chosen_fp else None,
                collections=cols_map.get(asset.id, []),
                created_at=asset.created_at,
            )
        )
    return dtos


def upsert_video_audio_fingerprint(
    session: Session,
    *,
    video_id: str,
    duration_seconds: float,
    sha256_checksum: str,
    fingerprint: ComputedAudioFingerprint,
) -> AudioAssetDTO:
    """Persist or update the audio asset & fingerprint for an imported video."""
    video = session.get(Video, video_id)
    if video is None:
        raise KeyError("VIDEO_NOT_FOUND")

    now = utc_now_iso()
    asset = session.scalar(select(AudioAsset).where(AudioAsset.video_id == video_id))
    if asset is None:
        asset = AudioAsset(
            id=str(uuid.uuid4()),
            video_id=video_id,
            role=video.role,
            display_name=video.display_name,
            source_path=video.source_path,
            normalized_relative_path=None,
            duration_seconds=round(duration_seconds, 3),
            sample_rate=AUDIO_SAMPLE_RATE,
            channels=AUDIO_CHANNELS,
            sha256_checksum=sha256_checksum,
            created_at=now,
        )
        session.add(asset)
        session.flush()
    else:
        asset.role = video.role
        asset.display_name = video.display_name
        asset.source_path = video.source_path
        asset.duration_seconds = round(duration_seconds, 3)
        asset.sample_rate = AUDIO_SAMPLE_RATE
        asset.channels = AUDIO_CHANNELS
        asset.sha256_checksum = sha256_checksum

    existing_fp = session.scalar(
        select(AudioFingerprint).where(
            AudioFingerprint.audio_asset_id == asset.id,
            AudioFingerprint.algorithm == fingerprint.algorithm,
        )
    )
    if existing_fp is None:
        session.add(
            AudioFingerprint(
                id=str(uuid.uuid4()),
                audio_asset_id=asset.id,
                algorithm=fingerprint.algorithm,
                duration_seconds=fingerprint.duration_seconds,
                subfingerprint_count=fingerprint.subfingerprint_count,
                raw_fingerprint_blob=fingerprint.raw_fingerprint_blob,
                encoded_fingerprint=fingerprint.encoded_fingerprint,
                created_at=now,
            )
        )
    else:
        existing_fp.duration_seconds = fingerprint.duration_seconds
        existing_fp.subfingerprint_count = fingerprint.subfingerprint_count
        existing_fp.raw_fingerprint_blob = fingerprint.raw_fingerprint_blob
        existing_fp.encoded_fingerprint = fingerprint.encoded_fingerprint
        existing_fp.created_at = now

    session.commit()
    return _to_audio_asset_dtos(session, [asset], preferred_algorithm=fingerprint.algorithm)[0]


def create_standalone_audio_asset_with_fingerprint(
    session: Session,
    *,
    display_name: str,
    source_path: str,
    duration_seconds: float,
    sha256_checksum: str,
    fingerprint: ComputedAudioFingerprint,
    collection_id: str | None = None,
) -> tuple[AudioAssetDTO, list[str]]:
    """Persist a standalone local audio reference track and its acoustic fingerprint."""
    if collection_id and session.get(ReferenceCollection, collection_id) is None:
        raise KeyError("COLLECTION_NOT_FOUND")

    existing_dup_ids = list(
        session.scalars(
            select(AudioAsset.id).where(AudioAsset.sha256_checksum == sha256_checksum)
        ).all()
    )

    now = utc_now_iso()
    asset_id = str(uuid.uuid4())
    asset = AudioAsset(
        id=asset_id,
        video_id=None,
        role=VideoRole.REFERENCE.value,
        display_name=display_name,
        source_path=source_path,
        normalized_relative_path=None,
        duration_seconds=round(duration_seconds, 3),
        sample_rate=AUDIO_SAMPLE_RATE,
        channels=AUDIO_CHANNELS,
        sha256_checksum=sha256_checksum,
        created_at=now,
    )
    session.add(asset)
    session.flush()

    session.add(
        AudioFingerprint(
            id=str(uuid.uuid4()),
            audio_asset_id=asset_id,
            algorithm=fingerprint.algorithm,
            duration_seconds=fingerprint.duration_seconds,
            subfingerprint_count=fingerprint.subfingerprint_count,
            raw_fingerprint_blob=fingerprint.raw_fingerprint_blob,
            encoded_fingerprint=fingerprint.encoded_fingerprint,
            created_at=now,
        )
    )

    if collection_id:
        session.add(
            CollectionAudioAsset(
                collection_id=collection_id,
                audio_asset_id=asset_id,
                added_at=now,
            )
        )

    session.commit()
    dto = _to_audio_asset_dtos(session, [asset], preferred_algorithm=fingerprint.algorithm)[0]
    return dto, existing_dup_ids


def list_audio_assets(
    session: Session,
    *,
    role: VideoRole | None = None,
    source_kind: str | None = None,
    collection_id: str | None = None,
    search: str | None = None,
    preferred_algorithm: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[AudioAssetDTO], int, int, int]:
    stmt = select(AudioAsset)
    count_stmt = select(func.count(AudioAsset.id))

    if role is not None:
        stmt = stmt.where(AudioAsset.role == role.value)
        count_stmt = count_stmt.where(AudioAsset.role == role.value)

    if source_kind == "standalone":
        stmt = stmt.where(AudioAsset.video_id.is_(None))
        count_stmt = count_stmt.where(AudioAsset.video_id.is_(None))
    elif source_kind == "video":
        stmt = stmt.where(AudioAsset.video_id.is_not(None))
        count_stmt = count_stmt.where(AudioAsset.video_id.is_not(None))

    if collection_id and collection_id.strip():
        cid = collection_id.strip()
        standalone_subq = select(CollectionAudioAsset.audio_asset_id).where(
            CollectionAudioAsset.collection_id == cid
        )
        video_subq = select(CollectionVideo.video_id).where(CollectionVideo.collection_id == cid)
        col_cond = AudioAsset.id.in_(standalone_subq) | AudioAsset.video_id.in_(video_subq)
        stmt = stmt.where(col_cond)
        count_stmt = count_stmt.where(col_cond)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        cond = (
            AudioAsset.display_name.ilike(pattern)
            | AudioAsset.source_path.ilike(pattern)
            | AudioAsset.sha256_checksum.ilike(pattern)
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(session.scalar(count_stmt) or 0)
    rows = list(
        session.scalars(
            stmt.order_by(AudioAsset.created_at.desc()).offset(offset).limit(limit)
        ).all()
    )

    standalone_count = int(
        session.scalar(
            select(func.count(AudioAsset.id)).where(
                AudioAsset.role == VideoRole.REFERENCE.value,
                AudioAsset.video_id.is_(None),
            )
        )
        or 0
    )
    video_audio_count = int(
        session.scalar(
            select(func.count(AudioAsset.id)).where(
                AudioAsset.role == VideoRole.REFERENCE.value,
                AudioAsset.video_id.is_not(None),
            )
        )
        or 0
    )

    dtos = _to_audio_asset_dtos(session, rows, preferred_algorithm=preferred_algorithm)
    return dtos, total, standalone_count, video_audio_count


def get_audio_asset(
    session: Session,
    audio_asset_id: str,
    *,
    preferred_algorithm: str | None = None,
) -> AudioAssetDTO | None:
    asset = session.get(AudioAsset, audio_asset_id)
    if asset is None:
        return None
    return _to_audio_asset_dtos(session, [asset], preferred_algorithm=preferred_algorithm)[0]


def delete_standalone_audio_asset(session: Session, audio_asset_id: str) -> str:
    """Delete a standalone audio reference record while preserving source media on disk."""
    asset = session.get(AudioAsset, audio_asset_id)
    if asset is None:
        return "not_found"
    if asset.video_id is not None:
        return "linked_to_video"
    session.delete(asset)
    session.commit()
    return "deleted"


def add_audio_to_collection(
    session: Session, *, collection_id: str, audio_asset_id: str
) -> bool:
    if session.get(ReferenceCollection, collection_id) is None:
        raise KeyError("COLLECTION_NOT_FOUND")
    asset = session.get(AudioAsset, audio_asset_id)
    if asset is None:
        raise KeyError("AUDIO_NOT_FOUND")
    if asset.video_id is not None:
        return add_video_to_collection(
            session, collection_id=collection_id, video_id=asset.video_id
        )
    existing = session.get(CollectionAudioAsset, (collection_id, audio_asset_id))
    if existing is None:
        session.add(
            CollectionAudioAsset(
                collection_id=collection_id,
                audio_asset_id=audio_asset_id,
                added_at=utc_now_iso(),
            )
        )
        session.commit()
    return True


def remove_audio_from_collection(
    session: Session, *, collection_id: str, audio_asset_id: str
) -> bool:
    asset = session.get(AudioAsset, audio_asset_id)
    if asset is not None and asset.video_id is not None:
        return remove_video_from_collection(
            session, collection_id=collection_id, video_id=asset.video_id
        )
    existing = session.get(CollectionAudioAsset, (collection_id, audio_asset_id))
    if existing is None:
        return False
    session.delete(existing)
    session.commit()
    return True


def get_video_audio_fingerprint(
    session: Session,
    video_id: str,
    *,
    preferred_algorithm: str | None = None,
) -> tuple[AudioAsset, AudioFingerprint] | None:
    asset = session.scalar(select(AudioAsset).where(AudioAsset.video_id == video_id))
    if asset is None:
        return None
    fps = list(
        session.scalars(
            select(AudioFingerprint).where(AudioFingerprint.audio_asset_id == asset.id)
        ).all()
    )
    chosen = _select_preferred_fingerprint(fps, preferred_algorithm=preferred_algorithm)
    if chosen is None:
        return None
    return asset, chosen


def list_reference_audio_fingerprints(
    session: Session,
    *,
    preferred_algorithm: str | None = None,
    collection_id: str | None = None,
    source_kind: str | None = None,
    exclude_video_id: str | None = None,
) -> list[IndexedAudioCandidate]:
    stmt = select(AudioAsset).where(AudioAsset.role == VideoRole.REFERENCE.value)

    if exclude_video_id:
        stmt = stmt.where(
            AudioAsset.video_id.is_(None) | (AudioAsset.video_id != exclude_video_id)
        )

    if source_kind == "standalone":
        stmt = stmt.where(AudioAsset.video_id.is_(None))
    elif source_kind == "video":
        stmt = stmt.where(AudioAsset.video_id.is_not(None))

    if collection_id and collection_id.strip():
        cid = collection_id.strip()
        standalone_subq = select(CollectionAudioAsset.audio_asset_id).where(
            CollectionAudioAsset.collection_id == cid
        )
        video_subq = select(CollectionVideo.video_id).where(CollectionVideo.collection_id == cid)
        stmt = stmt.where(AudioAsset.id.in_(standalone_subq) | AudioAsset.video_id.in_(video_subq))

    assets = list(session.scalars(stmt.order_by(AudioAsset.created_at.desc())).all())
    if not assets:
        return []

    asset_ids = [a.id for a in assets]
    fps_by_asset: dict[str, list[AudioFingerprint]] = {}
    for fp in session.scalars(
        select(AudioFingerprint).where(AudioFingerprint.audio_asset_id.in_(asset_ids))
    ).all():
        fps_by_asset.setdefault(fp.audio_asset_id, []).append(fp)

    candidates: list[IndexedAudioCandidate] = []
    for asset in assets:
        chosen = _select_preferred_fingerprint(
            fps_by_asset.get(asset.id, []),
            preferred_algorithm=preferred_algorithm,
        )
        if chosen is None:
            continue
        candidates.append(
            IndexedAudioCandidate(
                audio_asset_id=asset.id,
                video_id=asset.video_id,
                display_name=asset.display_name,
                source_kind="video" if asset.video_id is not None else "standalone",
                algorithm=chosen.algorithm,
                duration_seconds=chosen.duration_seconds,
                sha256_checksum=asset.sha256_checksum,
                raw_fingerprint_blob=chosen.raw_fingerprint_blob,
            )
        )
    return candidates


def sync_audio_index_version(session: Session, *, active_algorithm: str) -> IndexVersion:
    """Maintain an active index_versions metadata record for local audio sub-fingerprints."""
    rows = session.execute(
        select(
            AudioAsset.id,
            AudioFingerprint.algorithm,
            AudioFingerprint.subfingerprint_count,
            AudioFingerprint.raw_fingerprint_blob,
        )
        .join(AudioFingerprint, AudioFingerprint.audio_asset_id == AudioAsset.id)
        .where(AudioAsset.role == VideoRole.REFERENCE.value)
        .order_by(AudioAsset.id.asc(), AudioFingerprint.algorithm.asc())
    ).all()

    hasher = hashlib.sha256()
    total_subfps = 0
    for aid, algo, count, blob in rows:
        total_subfps += int(count)
        blob_sha = hashlib.sha256(blob).hexdigest()
        hasher.update(f"{aid}:{algo}:{count}:{blob_sha}\n".encode())
    checksum = hasher.hexdigest()

    now = utc_now_iso()
    idx_row = session.scalar(
        select(IndexVersion)
        .where(IndexVersion.index_type == "audio_subfingerprint")
        .order_by(IndexVersion.updated_at.desc())
        .limit(1)
    )
    if idx_row is None:
        idx_row = IndexVersion(
            id=str(uuid.uuid4()),
            index_type="audio_subfingerprint",
            model_version_id=None,
            schema_version=1,
            backend_engine=active_algorithm,
            relative_path="sqlite://audio_fingerprints",
            entry_count=total_subfps,
            checksum_sha256=checksum,
            status="active",
            created_at=now,
            updated_at=now,
        )
        session.add(idx_row)
    else:
        idx_row.backend_engine = active_algorithm
        idx_row.entry_count = total_subfps
        idx_row.checksum_sha256 = checksum
        idx_row.status = "active"
        idx_row.updated_at = now

    session.commit()
    return idx_row


# ---------------------------------------------------------------------------
# Persisted Multimodal Matches, Aligned Segments & Explainable Evidence (M7)
# ---------------------------------------------------------------------------


def replace_video_matches(
    session: Session,
    *,
    scan_job_id: str,
    query_video_id: str,
    matches: list[Any],
) -> int:
    """Atomically replace persisted matches, segments & evidence for a query video."""
    now = utc_now_iso()
    # CASCADE deletes child match_segments and match_evidence rows cleanly
    session.execute(delete(Match).where(Match.query_video_id == query_video_id))

    total_segments = 0
    for m in matches:
        match_id = str(uuid.uuid4())
        session.add(
            Match(
                id=match_id,
                scan_job_id=scan_job_id,
                query_video_id=query_video_id,
                reference_video_id=m.reference_video_id,
                reference_audio_id=m.reference_audio_id,
                risk_category=m.risk_category.value
                if isinstance(m.risk_category, RiskCategory)
                else str(m.risk_category),
                visual_similarity_score=m.visual_similarity_score,
                audio_similarity_score=m.audio_similarity_score,
                matched_duration_sec=m.matched_duration_sec,
                coverage_ratio=m.coverage_ratio,
                summary=m.summary,
                review_notes=None,
                created_at=now,
            )
        )
        session.flush()

        for seg in m.segments:
            seg_id = str(uuid.uuid4())
            total_segments += 1
            session.add(
                MatchSegment(
                    id=seg_id,
                    match_id=match_id,
                    modality=seg.modality,
                    query_start_sec=seg.query_start_sec,
                    query_end_sec=seg.query_end_sec,
                    ref_start_sec=seg.ref_start_sec,
                    ref_end_sec=seg.ref_end_sec,
                    matched_duration_sec=seg.matched_duration_sec,
                    supporting_frame_count=seg.supporting_frame_count,
                    confidence_score=seg.confidence_score,
                    transformation_indicators_json=json.dumps(seg.transformation_indicators),
                    created_at=now,
                )
            )
            session.flush()

            for ev in seg.evidence:
                session.add(
                    MatchEvidence(
                        id=str(uuid.uuid4()),
                        segment_id=seg_id,
                        evidence_category=ev.evidence_category,
                        detection_method=ev.detection_method,
                        query_frame_id=ev.query_frame_id,
                        reference_frame_id=ev.reference_frame_id,
                        metric_name=ev.metric_name,
                        metric_value=ev.metric_value,
                        algorithm_version=ev.algorithm_version,
                        explanation=ev.explanation,
                        limitations_note=ev.limitations_note,
                        created_at=now,
                    )
                )

    session.commit()
    return total_segments


def clear_video_matches(session: Session, query_video_id: str) -> int:
    """Delete persisted matches, segments & evidence for a query video without touching media."""
    count = int(
        session.scalar(select(func.count(Match.id)).where(Match.query_video_id == query_video_id))
        or 0
    )
    if count > 0:
        session.execute(delete(Match).where(Match.query_video_id == query_video_id))
        session.commit()
    return count


def list_video_matches(session: Session, query_video_id: str) -> VideoMatchesData:
    """Load persisted matches, aligned segments, and explainable evidence for a query video."""
    match_rows = list(
        session.scalars(
            select(Match)
            .where(Match.query_video_id == query_video_id)
            .order_by(Match.matched_duration_sec.desc(), Match.created_at.desc())
        ).all()
    )

    latest_job = session.scalar(
        select(ScanJob)
        .where(
            ScanJob.video_id == query_video_id,
            ScanJob.status == JobStatus.COMPLETED.value,
            ScanJob.config_json.like('%"task": "match_segments"%'),
        )
        .order_by(ScanJob.completed_at.desc())
        .limit(1)
    )

    if not match_rows:
        return VideoMatchesData(
            query_video_id=query_video_id,
            latest_scan_job_id=latest_job.id if latest_job else None,
            latest_scan_at=latest_job.completed_at if latest_job else None,
            total_matches=0,
            total_segments=0,
            matches=[],
            limitations=[
                "Local offline matching only — Kakapo VG is not YouTube Content ID, Meta Rights "
                "Manager, or legal clearance. Zero matches never confirm a video is copyright-free."
            ],
        )

    match_ids = [m.id for m in match_rows]
    ref_video_ids = [m.reference_video_id for m in match_rows if m.reference_video_id is not None]
    ref_audio_ids = [m.reference_audio_id for m in match_rows if m.reference_audio_id is not None]

    ref_video_names: dict[str, str] = {}
    if ref_video_ids:
        ref_video_names = {
            str(vid): str(name)
            for vid, name in session.execute(
                select(Video.id, Video.display_name).where(Video.id.in_(ref_video_ids))
            ).all()
        }

    ref_audio_names: dict[str, str] = {}
    if ref_audio_ids:
        ref_audio_names = {
            str(aid): str(name)
            for aid, name in session.execute(
                select(AudioAsset.id, AudioAsset.display_name).where(
                    AudioAsset.id.in_(ref_audio_ids)
                )
            ).all()
        }

    seg_rows = list(
        session.scalars(
            select(MatchSegment)
            .where(MatchSegment.match_id.in_(match_ids))
            .order_by(MatchSegment.query_start_sec.asc(), MatchSegment.confidence_score.desc())
        ).all()
    )
    seg_ids = [s.id for s in seg_rows]

    ev_rows: list[MatchEvidence] = []
    if seg_ids:
        ev_rows = list(
            session.scalars(
                select(MatchEvidence)
                .where(MatchEvidence.segment_id.in_(seg_ids))
                .order_by(MatchEvidence.created_at.asc(), MatchEvidence.id.asc())
            ).all()
        )

    frame_ids: set[str] = set()
    for ev in ev_rows:
        if ev.query_frame_id:
            frame_ids.add(ev.query_frame_id)
        if ev.reference_frame_id:
            frame_ids.add(ev.reference_frame_id)

    frame_ts: dict[str, float] = {}
    if frame_ids:
        frame_ts = {
            str(fid): float(ts)
            for fid, ts in session.execute(
                select(ExtractedFrame.id, ExtractedFrame.timestamp_sec).where(
                    ExtractedFrame.id.in_(frame_ids)
                )
            ).all()
        }

    ev_by_seg: dict[str, list[MatchEvidenceDTO]] = {}
    for ev in ev_rows:
        ev_by_seg.setdefault(ev.segment_id, []).append(
            MatchEvidenceDTO(
                id=ev.id,
                evidence_category=ev.evidence_category,
                detection_method=ev.detection_method,
                query_frame_id=ev.query_frame_id,
                query_timestamp_sec=(
                    frame_ts.get(ev.query_frame_id) if ev.query_frame_id else None
                ),
                reference_frame_id=ev.reference_frame_id,
                reference_timestamp_sec=(
                    frame_ts.get(ev.reference_frame_id) if ev.reference_frame_id else None
                ),
                metric_name=ev.metric_name,
                metric_value=ev.metric_value,
                algorithm_version=ev.algorithm_version,
                explanation=ev.explanation,
                limitations_note=ev.limitations_note,
                created_at=ev.created_at,
            )
        )

    segs_by_match: dict[str, list[MatchSegmentDTO]] = {}
    for s in seg_rows:
        try:
            indicators = list(json.loads(s.transformation_indicators_json or "[]"))
        except json.JSONDecodeError:
            indicators = []
        segs_by_match.setdefault(s.match_id, []).append(
            MatchSegmentDTO(
                id=s.id,
                modality=s.modality,
                query_start_sec=s.query_start_sec,
                query_end_sec=s.query_end_sec,
                ref_start_sec=s.ref_start_sec,
                ref_end_sec=s.ref_end_sec,
                matched_duration_sec=s.matched_duration_sec,
                supporting_frame_count=s.supporting_frame_count,
                confidence_score=s.confidence_score,
                transformation_indicators=[str(x) for x in indicators],
                evidence=ev_by_seg.get(s.id, []),
                created_at=s.created_at,
            )
        )

    dtos = [
        PersistedMatchDTO(
            id=m.id,
            scan_job_id=m.scan_job_id,
            query_video_id=m.query_video_id,
            reference_video_id=m.reference_video_id,
            reference_video_name=(
                ref_video_names.get(m.reference_video_id) if m.reference_video_id else None
            ),
            reference_audio_id=m.reference_audio_id,
            reference_audio_name=(
                ref_audio_names.get(m.reference_audio_id) if m.reference_audio_id else None
            ),
            risk_category=RiskCategory(m.risk_category),
            visual_similarity_score=m.visual_similarity_score,
            audio_similarity_score=m.audio_similarity_score,
            matched_duration_sec=m.matched_duration_sec,
            coverage_ratio=m.coverage_ratio,
            summary=m.summary,
            review_notes=m.review_notes,
            created_at=m.created_at,
            segments=segs_by_match.get(m.id, []),
        )
        for m in match_rows
    ]

    return VideoMatchesData(
        query_video_id=query_video_id,
        latest_scan_job_id=match_rows[0].scan_job_id,
        latest_scan_at=match_rows[0].created_at,
        total_matches=len(dtos),
        total_segments=len(seg_rows),
        matches=dtos,
        limitations=[
            "Matches reflect comparison strictly against your local reference library.",
            "Preliminary similarity evidence does not establish copyright ownership, licensing, "
            "or legal clearance — manual review is required.",
        ],
    )


def update_match_review_notes(
    session: Session,
    *,
    match_id: str,
    review_notes: str | None,
) -> PersistedMatchDTO | None:
    """Persist manual reviewer notes on a saved match row."""
    row = session.get(Match, match_id)
    if row is None:
        return None
    cleaned = review_notes.strip() if review_notes else None
    row.review_notes = cleaned or None
    session.commit()
    matches_data = list_video_matches(session, row.query_video_id)
    return next((m for m in matches_data.matches if m.id == match_id), None)


def get_frame_relative_paths(session: Session, frame_ids: set[str]) -> dict[str, str]:
    """Resolve frame_id -> artifacts relative_path for PDF thumbnail embedding."""
    if not frame_ids:
        return {}
    return {
        str(fid): str(rel)
        for fid, rel in session.execute(
            select(ExtractedFrame.id, ExtractedFrame.relative_path).where(
                ExtractedFrame.id.in_(list(frame_ids))
            )
        ).all()
    }


def count_scoped_references(
    session: Session,
    *,
    exclude_video_id: str,
    collection_id: str | None = None,
) -> tuple[int, int, str | None]:
    """Count reference videos and fingerprinted reference audio assets in scope."""
    collection_name: str | None = None
    vid_stmt = select(func.count(Video.id)).where(
        Video.role == VideoRole.REFERENCE.value,
        Video.id != exclude_video_id,
    )
    aud_stmt = (
        select(func.count(AudioAsset.id.distinct()))
        .join(AudioFingerprint, AudioFingerprint.audio_asset_id == AudioAsset.id)
        .where(
            AudioAsset.role == VideoRole.REFERENCE.value,
            (AudioAsset.video_id.is_(None)) | (AudioAsset.video_id != exclude_video_id),
        )
    )
    if collection_id:
        col = session.get(ReferenceCollection, collection_id)
        if col is None:
            raise KeyError("COLLECTION_NOT_FOUND")
        collection_name = col.name
        vid_subq = select(CollectionVideo.video_id).where(
            CollectionVideo.collection_id == collection_id
        )
        aud_subq = select(CollectionAudioAsset.audio_asset_id).where(
            CollectionAudioAsset.collection_id == collection_id
        )
        vid_stmt = vid_stmt.where(Video.id.in_(vid_subq))
        aud_stmt = aud_stmt.where(
            AudioAsset.id.in_(aud_subq) | AudioAsset.video_id.in_(vid_subq)
        )

    ref_videos = int(session.scalar(vid_stmt) or 0)
    ref_audio = int(session.scalar(aud_stmt) or 0)
    return ref_videos, ref_audio, collection_name


# ---------------------------------------------------------------------------
# Persisted Investigation Reports (M8)
# ---------------------------------------------------------------------------


def _to_report_dto(
    session: Session,
    row: Report,
    *,
    video_name: str | None = None,
    artifacts_dir_path: Any | None = None,
) -> ReportRecordDTO:
    try:
        limitations = [str(x) for x in json.loads(row.limitations_json or "[]")]
    except json.JSONDecodeError:
        limitations = []

    match_rows = list(
        session.scalars(select(Match.id).where(Match.query_video_id == row.video_id)).all()
    )
    seg_count = 0
    if match_rows:
        seg_count = int(
            session.scalar(
                select(func.count(MatchSegment.id)).where(MatchSegment.match_id.in_(match_rows))
            )
            or 0
        )

    pdf_size = 0
    has_pdf = False
    if row.pdf_relative_path and artifacts_dir_path is not None:
        pdf_path = artifacts_dir_path / row.pdf_relative_path
        if pdf_path.is_file() and not pdf_path.is_symlink():
            has_pdf = True
            pdf_size = pdf_path.stat().st_size
    elif row.pdf_relative_path:
        has_pdf = True

    source_cand_count = int(
        session.scalar(
            select(func.count(SourceCandidate.id)).where(
                SourceCandidate.query_video_id == row.video_id
            )
        )
        or 0
    )

    return ReportRecordDTO(
        id=row.id,
        scan_job_id=row.scan_job_id,
        video_id=row.video_id,
        video_name=video_name,
        overall_risk=RiskCategory(row.overall_risk),
        scan_scope=row.scan_scope,
        references_searched_count=row.references_searched_count,
        audio_checked=bool(row.audio_checked),
        licensing_verified=bool(row.licensing_verified),
        summary_markdown=row.summary_markdown,
        limitations=limitations,
        has_pdf=has_pdf,
        pdf_relative_path=row.pdf_relative_path,
        pdf_size_bytes=pdf_size,
        matched_reference_count=len(match_rows),
        matched_segment_count=seg_count,
        source_candidate_count=source_cand_count,
        created_at=row.created_at,
    )


def create_report(
    session: Session,
    *,
    report_id: str,
    scan_job_id: str,
    video_id: str,
    overall_risk: RiskCategory,
    scan_scope: str,
    references_searched_count: int,
    audio_checked: bool,
    licensing_verified: bool,
    summary_markdown: str,
    limitations: list[str],
    pdf_relative_path: str | None,
    created_at: str,
    artifacts_dir_path: Any | None = None,
) -> ReportRecordDTO:
    row = Report(
        id=report_id,
        scan_job_id=scan_job_id,
        video_id=video_id,
        overall_risk=overall_risk.value,
        scan_scope=scan_scope,
        references_searched_count=references_searched_count,
        audio_checked=1 if audio_checked else 0,
        licensing_verified=1 if licensing_verified else 0,
        summary_markdown=summary_markdown,
        limitations_json=json.dumps(limitations),
        pdf_relative_path=pdf_relative_path,
        created_at=created_at,
    )
    session.add(row)
    session.commit()
    video = session.get(Video, video_id)
    return _to_report_dto(
        session,
        row,
        video_name=video.display_name if video else None,
        artifacts_dir_path=artifacts_dir_path,
    )


def list_reports(
    session: Session,
    *,
    video_id: str | None = None,
    risk: RiskCategory | None = None,
    limit: int = 100,
    offset: int = 0,
    artifacts_dir_path: Any | None = None,
) -> ReportListData:
    stmt = select(Report)
    count_stmt = select(func.count(Report.id))
    if video_id:
        stmt = stmt.where(Report.video_id == video_id)
        count_stmt = count_stmt.where(Report.video_id == video_id)
    if risk is not None:
        stmt = stmt.where(Report.overall_risk == risk.value)
        count_stmt = count_stmt.where(Report.overall_risk == risk.value)

    total = int(session.scalar(count_stmt) or 0)
    rows = list(
        session.scalars(
            stmt.order_by(Report.created_at.desc()).offset(offset).limit(limit)
        ).all()
    )
    vids = list({r.video_id for r in rows})
    names: dict[str, str] = {}
    if vids:
        names = {
            str(vid): str(name)
            for vid, name in session.execute(
                select(Video.id, Video.display_name).where(Video.id.in_(vids))
            ).all()
        }
    items = [
        _to_report_dto(
            session,
            r,
            video_name=names.get(r.video_id),
            artifacts_dir_path=artifacts_dir_path,
        )
        for r in rows
    ]
    return ReportListData(items=items, total=total)


def get_report(
    session: Session,
    report_id: str,
    *,
    artifacts_dir_path: Any | None = None,
) -> ReportRecordDTO | None:
    row = session.get(Report, report_id)
    if row is None:
        return None
    video = session.get(Video, row.video_id)
    return _to_report_dto(
        session,
        row,
        video_name=video.display_name if video else None,
        artifacts_dir_path=artifacts_dir_path,
    )


def delete_report(session: Session, report_id: str) -> tuple[bool, str | None]:
    row = session.get(Report, report_id)
    if row is None:
        return False, None
    pdf_rel = row.pdf_relative_path
    session.delete(row)
    session.commit()
    return True, pdf_rel


# ---------------------------------------------------------------------------
# Optional Online Source Discovery Candidates (M9)
# ---------------------------------------------------------------------------


def _to_source_candidate_dto(row: SourceCandidate) -> SourceCandidateDTO:
    return SourceCandidateDTO(
        id=row.id,
        scan_job_id=row.scan_job_id,
        query_video_id=row.query_video_id,
        provider=row.provider,
        source_url=row.source_url,
        title=row.title,
        channel_or_author=row.channel_or_author,
        published_at=row.published_at,
        verification_status=SourceVerificationStatus(row.verification_status),
        evidence_notes=row.evidence_notes,
        created_at=row.created_at,
    )


def list_source_candidates(session: Session, query_video_id: str) -> list[SourceCandidateDTO]:
    rows = list(
        session.scalars(
            select(SourceCandidate)
            .where(SourceCandidate.query_video_id == query_video_id)
            .order_by(SourceCandidate.created_at.desc())
        ).all()
    )
    return [_to_source_candidate_dto(r) for r in rows]


def has_online_discovery_activity(
    session: Session, query_video_id: str
) -> tuple[bool, list[str]]:
    """Return whether online discovery ran or external candidates exist, plus provider labels."""
    providers: set[str] = set()
    cand_providers = list(
        session.scalars(
            select(SourceCandidate.provider)
            .where(SourceCandidate.query_video_id == query_video_id)
            .distinct()
        ).all()
    )
    for p in cand_providers:
        if p:
            providers.add(str(p))

    job_cfgs = session.scalars(
        select(ScanJob.config_json).where(
            ScanJob.video_id == query_video_id,
            ScanJob.status == JobStatus.COMPLETED.value,
        )
    ).all()
    network_ran = False
    for raw_cfg in job_cfgs:
        try:
            cfg = json.loads(raw_cfg or "{}")
        except json.JSONDecodeError:
            continue
        if isinstance(cfg, dict) and cfg.get("task") == "online_discovery":
            prov = cfg.get("provider")
            if isinstance(prov, str) and prov:
                providers.add(prov)
            if bool(cfg.get("network_called", False)):
                network_ran = True

    has_external_candidates = bool(cand_providers)
    return (network_ran or has_external_candidates), sorted(providers)


def upsert_source_candidate(
    session: Session,
    *,
    scan_job_id: str,
    query_video_id: str,
    provider: str,
    source_url: str,
    title: str | None = None,
    channel_or_author: str | None = None,
    published_at: str | None = None,
    evidence_notes: str | None = None,
) -> tuple[SourceCandidateDTO, bool]:
    """Persist or deduplicate a source candidate for (query_video_id, source_url)."""
    existing = session.scalar(
        select(SourceCandidate).where(
            SourceCandidate.query_video_id == query_video_id,
            SourceCandidate.source_url == source_url,
        )
    )
    cleaned_notes = evidence_notes.strip() if evidence_notes else None
    if existing is not None:
        if title:
            existing.title = title
        if channel_or_author:
            existing.channel_or_author = channel_or_author
        if published_at:
            existing.published_at = published_at
        if cleaned_notes:
            existing.evidence_notes = cleaned_notes
        if existing.provider == "manual_url" and provider != "manual_url":
            existing.provider = provider
        session.commit()
        return _to_source_candidate_dto(existing), True

    row = SourceCandidate(
        id=str(uuid.uuid4()),
        scan_job_id=scan_job_id,
        query_video_id=query_video_id,
        provider=provider,
        source_url=source_url,
        title=title,
        channel_or_author=channel_or_author,
        published_at=published_at,
        verification_status=SourceVerificationStatus.UNVERIFIED.value,
        evidence_notes=cleaned_notes or None,
        created_at=utc_now_iso(),
    )
    session.add(row)
    session.commit()
    return _to_source_candidate_dto(row), False


def update_source_candidate(
    session: Session,
    candidate_id: str,
    *,
    verification_status: SourceVerificationStatus | None = None,
    evidence_notes: str | None = None,
    update_notes: bool = False,
) -> SourceCandidateDTO | None:
    row = session.get(SourceCandidate, candidate_id)
    if row is None:
        return None
    if verification_status is not None:
        row.verification_status = verification_status.value
    if update_notes:
        cleaned = evidence_notes.strip() if evidence_notes else None
        row.evidence_notes = cleaned or None
    session.commit()
    return _to_source_candidate_dto(row)


def delete_source_candidate(session: Session, candidate_id: str) -> bool:
    row = session.get(SourceCandidate, candidate_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def get_cached_encoded_audio_fingerprint(
    session: Session, video_id: str
) -> tuple[str | None, float | None, str | None]:
    """Return (audio_fingerprint_id, duration_seconds, encoded_fingerprint) for Chromaprint."""
    asset = session.scalar(select(AudioAsset).where(AudioAsset.video_id == video_id))
    if asset is None:
        return None, None, None
    fp = session.scalar(
        select(AudioFingerprint).where(
            AudioFingerprint.audio_asset_id == asset.id,
            AudioFingerprint.algorithm == ALGO_CHROMAPRINT_FPCALC,
        )
    )
    if fp is None:
        return None, asset.duration_seconds, None
    return fp.id, fp.duration_seconds, fp.encoded_fingerprint


def cache_encoded_audio_fingerprint(
    session: Session, audio_fingerprint_id: str, encoded_fingerprint: str
) -> None:
    fp = session.get(AudioFingerprint, audio_fingerprint_id)
    if fp is None:
        return
    fp.encoded_fingerprint = encoded_fingerprint
    session.commit()
