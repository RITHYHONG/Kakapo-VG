"""Allowlisted local IPC routes for Kakapo VG M1–M2."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine import __version__
from kakapo_vg_engine.config import EngineConfig, detect_hardware
from kakapo_vg_engine.contracts.schemas import (
    ApiEnvelope,
    ApiError,
    BackupData,
    CompareVideosRequest,
    ComparisonSummaryDTO,
    DashboardStatsData,
    DeleteVideoData,
    DetectScenesRequest,
    DiagnosticsData,
    EmbedVideoRequest,
    EventLevel,
    ExtractedFrameListData,
    ExtractFramesRequest,
    FrameMatchPairDTO,
    HealthData,
    JobListData,
    JobRecordDTO,
    JobStatus,
    JobType,
    ModelCancelData,
    ModelDeleteData,
    ModelImportRequest,
    ModelListData,
    ModelVersionDTO,
    ProcessingProfile,
    ResolvedMediaData,
    RetryJobData,
    SceneListData,
    SettingsData,
    SettingsUpdateRequest,
    ShutdownData,
    StorageCleanupData,
    StorageCleanupRequest,
    StorageSummaryData,
    VideoComparisonData,
    VideoImportData,
    VideoImportRequest,
    VideoListData,
    VideoRecordDTO,
    VideoRole,
    utc_now_iso,
)
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.engine import backup_sqlite_database
from kakapo_vg_engine.db.models import ModelVersion, ScanJob, Video
from kakapo_vg_engine.jobs.lifecycle import JobManager
from kakapo_vg_engine.jobs.worker import BackgroundJobWorker
from kakapo_vg_engine.media.ffmpeg import MediaProcessingError, generate_video_thumbnail
from kakapo_vg_engine.media.ffprobe import MediaValidationError, probe_video_file
from kakapo_vg_engine.media.hashing import OperationCancelledError, compute_file_sha256
from kakapo_vg_engine.media.storage import cleanup_storage, compute_storage_summary
from kakapo_vg_engine.security.auth import CORRELATION_ID_HEADER, REQUEST_ID_HEADER
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    cleanup_temp_dir,
    cleanup_video_artifacts,
    create_safe_job_temp_dir,
    resolve_confined_artifact_path,
    validate_import_video_path,
)
from kakapo_vg_engine.vision.embedder import OnnxVisualEmbedder, load_video_embedding_matrix
from kakapo_vg_engine.vision.model_manager import ModelManager, ModelManagerError
from kakapo_vg_engine.vision.perceptual import compute_frame_fingerprint
from kakapo_vg_engine.vision.similarity import FrameVisualInput, compare_video_frames

_STREAM_MIME_BY_EXT: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}


def _request_ids(request: Request) -> tuple[str, str]:
    request_id = request.headers.get(REQUEST_ID_HEADER) or str(uuid.uuid4())
    correlation_id = request.headers.get(CORRELATION_ID_HEADER) or request_id
    return request_id, correlation_id


def _ok(request: Request, operation: str, data: Any) -> dict[str, Any]:
    req_id, corr_id = _request_ids(request)
    return ApiEnvelope(
        ok=True,
        request_id=req_id,
        correlation_id=corr_id,
        operation=operation,
        data=data,
        error=None,
    ).model_dump()


def _fail(
    request: Request,
    operation: str,
    *,
    status_code: int,
    code: str,
    message: str,
    retryable: bool = False,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    req_id, corr_id = _request_ids(request)
    envelope = ApiEnvelope[None](
        ok=False,
        request_id=req_id,
        correlation_id=corr_id,
        operation=operation,
        data=None,
        error=ApiError(code=code, message=message, retryable=retryable, details=details),
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump())


def _resolve_stream_mime(path: Path, stored_mime: str | None) -> str:
    ext = path.suffix.lower()
    if ext in _STREAM_MIME_BY_EXT:
        return _STREAM_MIME_BY_EXT[ext]
    if stored_mime and stored_mime.startswith("video/"):
        return stored_mime
    guessed, _ = mimetypes.guess_type(path.name)
    if guessed and guessed.startswith("video/"):
        return guessed
    return "application/octet-stream"


def _execute_import_job(
    *,
    config: EngineConfig,
    session_factory: sessionmaker[Session],
    job_manager: JobManager,
    payload: VideoImportRequest,
    correlation_id: str,
    retry_of_job_id: str | None = None,
) -> tuple[VideoImportData | None, ApiError | None, int]:
    """Run local video validation, metadata extraction, SHA-256 hashing, and poster thumbnail."""
    with session_factory() as session:
        job = job_manager.create_job(
            session,
            job_type=JobType.IMPORT_METADATA,
            profile=payload.profile,
            correlation_id=correlation_id,
            config={
                "task": "import_metadata",
                "source_path": payload.source_path,
                "role": payload.role.value,
                "display_name": payload.display_name,
                "notes": payload.notes,
            },
            retry_of_job_id=retry_of_job_id,
            initial_message="Queued local video validation and metadata extraction.",
        )
        job_id = job.id

    cancel_flag = job_manager.register_active_job(job_id)
    job_temp_dir: Path | None = None
    try:
        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.INITIALIZING,
                message="Validating local file path and access permissions.",
                progress_percent=10.0,
            )

        canonical_path = validate_import_video_path(payload.source_path)

        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.EXTRACTING_METADATA,
                message="Probing container streams with FFprobe and computing SHA-256 checksum.",
                progress_percent=35.0,
                details={"filename": canonical_path.name},
            )
            settings, _ = repository.get_settings(session)
            raw_threads = settings.get("processing.max_cpu_threads")
            max_threads = int(raw_threads) if isinstance(raw_threads, (int, float)) else None

        probed = probe_video_file(canonical_path, ffprobe_bin=config.ffprobe_bin)
        if cancel_flag.is_set():
            raise OperationCancelledError("Import cancelled before checksum computation.")

        checksum = compute_file_sha256(canonical_path, cancel_check=cancel_flag.is_set)
        file_size = canonical_path.stat().st_size
        display_name = (payload.display_name or canonical_path.stem).strip() or canonical_path.name

        with session_factory() as session:
            video_dto, duplicate_ids = repository.create_video_with_metadata(
                session,
                role=payload.role,
                display_name=display_name,
                original_filename=canonical_path.name,
                source_path=str(canonical_path),
                file_size_bytes=file_size,
                sha256_checksum=checksum,
                probed=probed,
                notes=payload.notes,
            )
            session.commit()
            video_id = video_dto.id

        # Generate lightweight poster thumbnail locally without touching the original file
        thumbnail_ok = False
        job_temp_dir = create_safe_job_temp_dir(config.temp_dir, job_id)
        try:
            thumb_asset = generate_video_thumbnail(
                source_path=canonical_path,
                video_id=video_id,
                artifacts_dir=config.artifacts_dir,
                temp_dir=job_temp_dir,
                duration_seconds=probed.duration_seconds,
                ffmpeg_bin=config.ffmpeg_bin,
                max_cpu_threads=max_threads,
            )
            with session_factory() as session:
                repository.upsert_video_asset(
                    session,
                    video_id=video_id,
                    asset_type="thumbnail",
                    asset=thumb_asset,
                )
            thumbnail_ok = True
        except MediaProcessingError:
            thumbnail_ok = False

        with session_factory() as session:
            refreshed_video = repository.get_video(session, video_id)
            assert refreshed_video is not None
            job_manager.transition(
                session,
                job_id,
                JobStatus.COMPLETED,
                message=(
                    "Video metadata, SHA-256 checksum, and poster thumbnail persisted locally."
                    if thumbnail_ok
                    else "Video metadata and SHA-256 checksum persisted locally."
                ),
                progress_percent=100.0,
                video_id=video_id,
                details={
                    "video_id": video_id,
                    "video_codec": probed.video_codec,
                    "resolution": f"{probed.width}x{probed.height}",
                    "exact_duplicate_count": len(duplicate_ids),
                    "thumbnail_generated": thumbnail_ok,
                },
            )
            job_dto = repository.get_job_with_events(session, job_id)
            assert job_dto is not None

        return (
            VideoImportData(
                video=refreshed_video,
                job=job_dto,
                exact_duplicate_of_video_ids=duplicate_ids,
            ),
            None,
            200,
        )

    except OperationCancelledError as exc:
        with session_factory() as session:
            job_manager.cancel_job(session, job_id, reason=str(exc))
        return (
            None,
            ApiError(
                code="JOB_CANCELLED",
                message=str(exc),
                retryable=True,
                details={"job_id": job_id},
            ),
            409,
        )
    except PathSecurityError as exc:
        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.FAILED,
                message=exc.message,
                level=EventLevel.ERROR,
                error_code=exc.code,
                error_message=exc.message,
                recoverable=False,
            )
        status = 404 if exc.code == "FILE_NOT_FOUND" else 400
        return (
            None,
            ApiError(
                code=exc.code,
                message=exc.message,
                retryable=False,
                details={"job_id": job_id},
            ),
            status,
        )
    except MediaValidationError as exc:
        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.FAILED,
                message=exc.message,
                level=EventLevel.ERROR,
                error_code=exc.code,
                error_message=exc.message,
                recoverable=exc.code == "MEDIA_PROBE_TIMEOUT",
                details=exc.details,
            )
        return (
            None,
            ApiError(
                code=exc.code,
                message=exc.message,
                retryable=exc.code == "MEDIA_PROBE_TIMEOUT",
                details={**exc.details, "job_id": job_id},
            ),
            422,
        )
    except Exception:  # noqa: BLE001
        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.FAILED,
                message="Unexpected error while importing video metadata.",
                level=EventLevel.ERROR,
                error_code="IMPORT_INTERNAL_ERROR",
                error_message="Unexpected error while importing video metadata.",
                recoverable=True,
            )
        return (
            None,
            ApiError(
                code="IMPORT_INTERNAL_ERROR",
                message="Unexpected error while importing video metadata.",
                retryable=True,
                details={"job_id": job_id},
            ),
            500,
        )
    finally:
        if job_temp_dir is not None:
            cleanup_temp_dir(job_temp_dir, config.temp_dir)
        job_manager.unregister_active_job(job_id)


def create_router(
    *,
    config: EngineConfig,
    session_factory: sessionmaker[Session],
    job_manager: JobManager,
    job_worker: BackgroundJobWorker,
    model_manager: ModelManager,
    embedder: OnnxVisualEmbedder,
    recovered_job_count: int,
    shutdown_callback: Any | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/v1")

    def _build_model_list(session: Session) -> ModelListData:
        hw = detect_hardware(config.ffmpeg_bin, config.ffprobe_bin)
        ver_ids = [
            row_id
            for (row_id,) in session.execute(select(ModelVersion.id)).all()
        ]
        dl_states = {vid: model_manager.get_download_state(vid) for vid in ver_ids}
        items, active_id = repository.list_model_versions(
            session,
            catalog_lookup=model_manager._catalog_by_triplet,
            download_states=dl_states,
        )
        return ModelListData(
            items=items,
            active_model_version_id=active_id,
            onnxruntime_installed=bool(hw.get("onnxruntime_installed", False)),
            available_execution_providers=list(
                hw.get("available_execution_providers", ["CPUExecutionProvider"])
            ),
        )

    def _find_model_dto(session: Session, model_version_id: str) -> ModelVersionDTO | None:
        listing = _build_model_list(session)
        return next((item for item in listing.items if item.id == model_version_id), None)

    @router.get("/health")
    def health(request: Request) -> dict[str, Any]:
        hw = detect_hardware(config.ffmpeg_bin, config.ffprobe_bin)
        with session_factory() as session:
            row = session.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).fetchone()
            revision = str(row[0]) if row else "unknown"
        data = HealthData(
            status="healthy",
            engine_version=__version__,
            schema_revision=revision,
            offline_mode=True,
            pid=os.getpid(),
            db_path=str(config.db_path),
            hardware_summary={
                "os": hw["os"],
                "architecture": hw["architecture"],
                "total_ram_mb": hw["total_ram_mb"],
                "available_ram_mb": hw["available_ram_mb"],
                "ffmpeg_available": hw["ffmpeg"]["available"],
                "ffprobe_available": hw["ffprobe"]["available"],
            },
        )
        return _ok(request, "system.health", data)

    @router.get("/diagnostics")
    def diagnostics(request: Request) -> dict[str, Any]:
        hw = detect_hardware(config.ffmpeg_bin, config.ffprobe_bin)
        with session_factory() as session:
            row = session.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).fetchone()
            revision = str(row[0]) if row else "unknown"
        db_size = config.db_path.stat().st_size if config.db_path.exists() else 0
        data = DiagnosticsData(
            engine_version=__version__,
            schema_revision=revision,
            pid=os.getpid(),
            data_dir=str(config.data_dir),
            db_path=str(config.db_path),
            db_size_bytes=db_size,
            active_job_count=job_manager.active_job_count(),
            recovered_job_count=recovered_job_count,
            hardware=hw,
            offline_enforced=True,
        )
        return _ok(request, "system.diagnostics", data)

    @router.get("/dashboard/stats")
    def dashboard_stats(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            stats: DashboardStatsData = repository.get_dashboard_stats(session)
        return _ok(request, "dashboard.stats", stats)

    @router.post("/videos/import")
    def import_video(request: Request, payload: VideoImportRequest) -> Any:
        _, corr_id = _request_ids(request)
        result, err, status_code = _execute_import_job(
            config=config,
            session_factory=session_factory,
            job_manager=job_manager,
            payload=payload,
            correlation_id=corr_id,
        )
        if err is not None:
            return _fail(
                request,
                "video.import",
                status_code=status_code,
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                details=err.details,
            )
        return _ok(request, "video.import", result)

    @router.get("/videos")
    def list_videos(
        request: Request,
        role: Annotated[VideoRole | None, Query()] = None,
        search: Annotated[str | None, Query(max_length=256)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        with session_factory() as session:
            items, total = repository.list_videos(
                session, role=role, search=search, limit=limit, offset=offset
            )
        return _ok(request, "video.list", VideoListData(items=items, total=total))

    @router.get("/videos/{video_id}")
    def get_video(request: Request, video_id: str) -> Any:
        with session_factory() as session:
            record: VideoRecordDTO | None = repository.get_video(session, video_id)
        if record is None:
            return _fail(
                request,
                "video.get",
                status_code=404,
                code="VIDEO_NOT_FOUND",
                message="Requested video record does not exist.",
            )
        return _ok(request, "video.get", record)

    @router.delete("/videos/{video_id}")
    def delete_video(request: Request, video_id: str) -> Any:
        with session_factory() as session:
            deleted = repository.delete_video(session, video_id)
        if not deleted:
            return _fail(
                request,
                "video.delete",
                status_code=404,
                code="VIDEO_NOT_FOUND",
                message="Requested video record does not exist.",
            )
        cleanup_video_artifacts(config.artifacts_dir, video_id)
        return _ok(
            request,
            "video.delete",
            DeleteVideoData(deleted_video_id=video_id, source_file_preserved=True),
        )

    @router.post("/videos/{video_id}/extract-frames")
    def extract_frames(
        request: Request,
        video_id: str,
        payload: ExtractFramesRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or ExtractFramesRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.extract_frames",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job_type = (
                JobType.INDEX_REFERENCE
                if video.role == VideoRole.REFERENCE.value
                else JobType.ANALYZE_VIDEO
            )
            job = job_manager.create_job(
                session,
                job_type=job_type,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "extract_frames",
                    "video_id": video_id,
                    "extraction_mode": req.extraction_mode.value,
                    "interval_seconds": req.interval_seconds,
                    "detector": req.detector.value if req.detector else None,
                    "sensitivity": req.sensitivity.value if req.sensitivity else None,
                    "min_scene_len_seconds": req.min_scene_len_seconds,
                },
                initial_message=f"Queued local keyframe extraction ({req.extraction_mode.value}).",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_extract_frames(job_dto.id)
        return _ok(request, "video.extract_frames", job_dto)

    @router.post("/videos/{video_id}/detect-scenes")
    def detect_scenes(
        request: Request,
        video_id: str,
        payload: DetectScenesRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or DetectScenesRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.detect_scenes",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job_type = (
                JobType.INDEX_REFERENCE
                if video.role == VideoRole.REFERENCE.value
                else JobType.ANALYZE_VIDEO
            )
            job = job_manager.create_job(
                session,
                job_type=job_type,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "detect_scenes",
                    "video_id": video_id,
                    "detector": req.detector.value if req.detector else None,
                    "sensitivity": req.sensitivity.value if req.sensitivity else None,
                    "min_scene_len_seconds": req.min_scene_len_seconds,
                    "extract_keyframes": req.extract_keyframes,
                },
                initial_message="Queued local shot boundary detection.",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_detect_scenes(job_dto.id)
        return _ok(request, "video.detect_scenes", job_dto)

    @router.get("/videos/{video_id}/scenes")
    def list_video_scenes(request: Request, video_id: str) -> Any:
        with session_factory() as session:
            if session.get(Video, video_id) is None:
                return _fail(
                    request,
                    "video.scenes.list",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            items, detector_name, duration_seconds = repository.list_scenes(session, video_id)
        return _ok(
            request,
            "video.scenes.list",
            SceneListData(
                video_id=video_id,
                items=items,
                total=len(items),
                detector_name=detector_name,
                duration_seconds=duration_seconds,
            ),
        )

    @router.get("/videos/{video_id}/frames")
    def list_video_frames(
        request: Request,
        video_id: str,
        scene_id: Annotated[str | None, Query(max_length=64)] = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 200,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Any:
        with session_factory() as session:
            if session.get(Video, video_id) is None:
                return _fail(
                    request,
                    "video.frames.list",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            items, total, mode = repository.list_extracted_frames(
                session, video_id, scene_id=scene_id, limit=limit, offset=offset
            )
        return _ok(
            request,
            "video.frames.list",
            ExtractedFrameListData(
                video_id=video_id,
                items=items,
                total=total,
                extraction_mode=mode,
            ),
        )

    @router.post("/videos/{video_id}/preview-proxy")
    def create_preview_proxy(request: Request, video_id: str) -> Any:
        _, corr_id = _request_ids(request)
        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.preview_proxy",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            settings, _ = repository.get_settings(session)
            profile = ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job = job_manager.create_job(
                session,
                job_type=JobType.IMPORT_METADATA,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "preview_proxy",
                    "video_id": video_id,
                },
                initial_message="Queued local preview proxy generation.",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_preview_proxy(job_dto.id)
        return _ok(request, "video.preview_proxy", job_dto)

    @router.post("/videos/{video_id}/embed")
    def embed_video(
        request: Request,
        video_id: str,
        payload: EmbedVideoRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or EmbedVideoRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.embed",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job_type = (
                JobType.INDEX_REFERENCE
                if video.role == VideoRole.REFERENCE.value
                else JobType.ANALYZE_VIDEO
            )
            job = job_manager.create_job(
                session,
                job_type=job_type,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "embed_video",
                    "video_id": video_id,
                    "model_version_id": req.model_version_id,
                    "recompute_fingerprints": req.recompute_fingerprints,
                },
                initial_message="Queued local perceptual fingerprinting and visual AI embeddings.",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_embed_video(job_dto.id)
        return _ok(request, "video.embed", job_dto)

    @router.post("/videos/compare")
    def compare_videos(request: Request, payload: CompareVideosRequest) -> Any:
        if payload.query_video_id == payload.target_video_id:
            return _fail(
                request,
                "video.compare",
                status_code=400,
                code="SAME_VIDEO_COMPARISON",
                message="Select two different local videos to compare visually.",
            )

        with session_factory() as session:
            query_video = session.get(Video, payload.query_video_id)
            target_video = session.get(Video, payload.target_video_id)
            if query_video is None or target_video is None:
                return _fail(
                    request,
                    "video.compare",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="One or both selected videos no longer exist.",
                )

            query_rows = repository.list_video_frames_with_fingerprints(
                session, payload.query_video_id
            )
            target_rows = repository.list_video_frames_with_fingerprints(
                session, payload.target_video_id
            )

            # Lazily compute & persist missing perceptual fingerprints for pre-M4 frames
            missing_fps = []
            for frame, existing_fp in [*query_rows, *target_rows]:
                if existing_fp is None:
                    try:
                        img_path = resolve_confined_artifact_path(
                            config.artifacts_dir, frame.relative_path, must_exist=True
                        )
                        missing_fps.append(compute_frame_fingerprint(frame.id, img_path))
                    except (PathSecurityError, ValueError):
                        continue
            if missing_fps:
                repository.upsert_frame_fingerprints(session, missing_fps)
                query_rows = repository.list_video_frames_with_fingerprints(
                    session, payload.query_video_id
                )
                target_rows = repository.list_video_frames_with_fingerprints(
                    session, payload.target_video_id
                )

            query_inputs = [
                FrameVisualInput(
                    frame_id=frame.id,
                    frame_index=frame.frame_index,
                    timestamp_sec=frame.timestamp_sec,
                    sha256_checksum=frame.sha256_checksum,
                    phash_hex=fp.phash_hex if fp else None,
                    dhash_hex=fp.dhash_hex if fp else None,
                    color_hist_blob=fp.color_hist_blob if fp else None,
                )
                for frame, fp in query_rows
            ]
            target_inputs = [
                FrameVisualInput(
                    frame_id=frame.id,
                    frame_index=frame.frame_index,
                    timestamp_sec=frame.timestamp_sec,
                    sha256_checksum=frame.sha256_checksum,
                    phash_hex=fp.phash_hex if fp else None,
                    dhash_hex=fp.dhash_hex if fp else None,
                    color_hist_blob=fp.color_hist_blob if fp else None,
                )
                for frame, fp in target_rows
            ]

            shared_model = repository.find_shared_embedding_model_version(
                session,
                payload.query_video_id,
                payload.target_video_id,
                preferred_model_version_id=payload.model_version_id,
            )
            query_embs = None
            target_embs = None
            emb_model_key: str | None = None
            emb_model_tag: str | None = None
            emb_model_fmt: str | None = None

            if shared_model is not None:
                mv, reg = shared_model
                q_emb_rows = repository.list_video_embeddings_for_model(
                    session, payload.query_video_id, mv.id
                )
                t_emb_rows = repository.list_video_embeddings_for_model(
                    session, payload.target_video_id, mv.id
                )
                try:
                    query_embs = load_video_embedding_matrix(
                        artifacts_dir=config.artifacts_dir,
                        embedding_rows=q_emb_rows,
                    )
                    target_embs = load_video_embedding_matrix(
                        artifacts_dir=config.artifacts_dir,
                        embedding_rows=t_emb_rows,
                    )
                    emb_status = (
                        "used"
                        if query_embs[1].size > 0 and target_embs[1].size > 0
                        else "unavailable_missing_embeddings"
                    )
                    emb_model_key = reg.model_key
                    emb_model_tag = mv.version_tag
                    emb_model_fmt = mv.format
                except PathSecurityError:
                    emb_status = "unavailable_missing_embeddings"
            else:
                has_installed = (
                    model_manager.resolve_active_installed_model(session) is not None
                )
                emb_status = (
                    "unavailable_missing_embeddings" if has_installed else "unavailable_no_model"
                )

            exact_file = query_video.sha256_checksum == target_video.sha256_checksum
            query_name = query_video.display_name
            target_name = target_video.display_name

        comparison = compare_video_frames(
            exact_file_match=exact_file,
            query_frames=query_inputs,
            target_frames=target_inputs,
            query_embeddings=query_embs,
            target_embeddings=target_embs,
            embedding_layer_status=emb_status,
            embedding_model_key=emb_model_key,
            embedding_model_version_tag=emb_model_tag,
            embedding_model_format=emb_model_fmt,
            max_pairs=payload.max_pairs,
        )

        dto = VideoComparisonData(
            query_video_id=payload.query_video_id,
            query_video_name=query_name,
            target_video_id=payload.target_video_id,
            target_video_name=target_name,
            summary=ComparisonSummaryDTO(
                exact_file_match=comparison.summary.exact_file_match,
                exact_frame_match_count=comparison.summary.exact_frame_match_count,
                notable_pair_count=comparison.summary.notable_pair_count,
                strong_visual_pair_count=comparison.summary.strong_visual_pair_count,
                query_frame_count=comparison.summary.query_frame_count,
                target_frame_count=comparison.summary.target_frame_count,
                max_phash_similarity=comparison.summary.max_phash_similarity,
                max_dhash_similarity=comparison.summary.max_dhash_similarity,
                max_color_hist_similarity=comparison.summary.max_color_hist_similarity,
                max_clip_cosine=comparison.summary.max_clip_cosine,
            ),
            pairs=[
                FrameMatchPairDTO(
                    query_frame_id=p.query_frame_id,
                    query_frame_index=p.query_frame_index,
                    query_timestamp_sec=p.query_timestamp_sec,
                    target_frame_id=p.target_frame_id,
                    target_frame_index=p.target_frame_index,
                    target_timestamp_sec=p.target_timestamp_sec,
                    exact_frame_match=p.exact_frame_match,
                    phash_hamming=p.phash_hamming,
                    phash_similarity=p.phash_similarity,
                    dhash_hamming=p.dhash_hamming,
                    dhash_similarity=p.dhash_similarity,
                    color_hist_similarity=p.color_hist_similarity,
                    clip_cosine=p.clip_cosine,
                    signals=p.signals,
                )
                for p in comparison.pairs
            ],
            perceptual_algorithm_version=comparison.perceptual_algorithm_version,
            embedding_layer_status=comparison.embedding_layer_status,
            embedding_model_key=comparison.embedding_model_key,
            embedding_model_version_tag=comparison.embedding_model_version_tag,
            embedding_model_format=comparison.embedding_model_format,
            limitations=comparison.limitations,
        )
        return _ok(request, "video.compare", dto)

    @router.get("/models")
    def list_models(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            listing = _build_model_list(session)
        return _ok(request, "models.list", listing)

    @router.post("/models/{model_version_id}/download")
    def download_model(request: Request, model_version_id: str) -> Any:
        try:
            model_manager.start_download(model_version_id)
        except ModelManagerError as exc:
            status = 404 if exc.code == "MODEL_NOT_FOUND" else 400
            return _fail(
                request,
                "models.download",
                status_code=status,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )
        with session_factory() as session:
            dto = _find_model_dto(session, model_version_id)
        if dto is None:
            return _fail(
                request,
                "models.download",
                status_code=404,
                code="MODEL_NOT_FOUND",
                message="Requested model version does not exist.",
            )
        return _ok(request, "models.download", dto)

    @router.post("/models/{model_version_id}/cancel")
    def cancel_model_download(request: Request, model_version_id: str) -> Any:
        cancelled = model_manager.cancel_download(model_version_id)
        return _ok(
            request,
            "models.cancel",
            ModelCancelData(model_version_id=model_version_id, cancelled=cancelled),
        )

    @router.post("/models/{model_version_id}/import")
    def import_model_file(
        request: Request, model_version_id: str, payload: ModelImportRequest
    ) -> Any:
        try:
            model_manager.import_local_model(model_version_id, payload.source_path)
        except PathSecurityError as exc:
            status = 404 if exc.code == "FILE_NOT_FOUND" else 400
            return _fail(
                request,
                "models.import",
                status_code=status,
                code=exc.code,
                message=exc.message,
                retryable=False,
            )
        except ModelManagerError as exc:
            status = (
                404
                if exc.code == "MODEL_NOT_FOUND"
                else (422 if exc.code == "MODEL_CHECKSUM_MISMATCH" else 400)
            )
            return _fail(
                request,
                "models.import",
                status_code=status,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )
        with session_factory() as session:
            dto = _find_model_dto(session, model_version_id)
        if dto is None:
            return _fail(
                request,
                "models.import",
                status_code=404,
                code="MODEL_NOT_FOUND",
                message="Requested model version does not exist.",
            )
        return _ok(request, "models.import", dto)

    @router.post("/models/{model_version_id}/activate")
    def activate_model(request: Request, model_version_id: str) -> Any:
        try:
            model_manager.activate_model(model_version_id)
        except ModelManagerError as exc:
            status = 404 if exc.code == "MODEL_NOT_FOUND" else 409
            return _fail(
                request,
                "models.activate",
                status_code=status,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )
        with session_factory() as session:
            listing = _build_model_list(session)
        return _ok(request, "models.activate", listing)

    @router.delete("/models/{model_version_id}")
    def delete_model(request: Request, model_version_id: str) -> Any:
        try:
            freed = model_manager.delete_model_weights(model_version_id)
        except ModelManagerError as exc:
            status = 404 if exc.code == "MODEL_NOT_FOUND" else 400
            return _fail(
                request,
                "models.delete",
                status_code=status,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )
        return _ok(
            request,
            "models.delete",
            ModelDeleteData(deleted_model_version_id=model_version_id, freed_bytes=freed),
        )

    @router.get("/media/resolve/{kind}/{item_id}")
    def resolve_media(request: Request, kind: str, item_id: str) -> Any:
        """Internal authenticated descriptor lookup for Rust's kakapomedia:// protocol."""
        if kind not in {"thumbnail", "stream", "frame"}:
            return _fail(
                request,
                "media.resolve",
                status_code=400,
                code="INVALID_MEDIA_KIND",
                message="Unsupported media descriptor kind.",
            )

        with session_factory() as session:
            try:
                if kind == "thumbnail":
                    asset = repository.get_video_asset(session, item_id, "thumbnail")
                    if asset is None:
                        return _fail(
                            request,
                            "media.resolve",
                            status_code=404,
                            code="MEDIA_NOT_FOUND",
                            message="Poster thumbnail is not available for this video.",
                        )
                    resolved = resolve_confined_artifact_path(
                        config.artifacts_dir, asset.relative_path, must_exist=True
                    )
                    return _ok(
                        request,
                        "media.resolve",
                        ResolvedMediaData(
                            file_path=str(resolved),
                            mime_type=asset.mime_type,
                            file_size_bytes=resolved.stat().st_size,
                            etag=asset.sha256_checksum[:16],
                        ),
                    )

                if kind == "frame":
                    frame = repository.get_extracted_frame(session, item_id)
                    if frame is None:
                        return _fail(
                            request,
                            "media.resolve",
                            status_code=404,
                            code="MEDIA_NOT_FOUND",
                            message="Requested extracted frame does not exist.",
                        )
                    resolved = resolve_confined_artifact_path(
                        config.artifacts_dir, frame.relative_path, must_exist=True
                    )
                    return _ok(
                        request,
                        "media.resolve",
                        ResolvedMediaData(
                            file_path=str(resolved),
                            mime_type="image/jpeg",
                            file_size_bytes=resolved.stat().st_size,
                            etag=frame.sha256_checksum[:16],
                        ),
                    )

                # kind == "stream": prefer cached preview proxy when available, else source_path
                video = session.get(Video, item_id)
                if video is None:
                    return _fail(
                        request,
                        "media.resolve",
                        status_code=404,
                        code="VIDEO_NOT_FOUND",
                        message="Requested video record does not exist.",
                    )
                proxy = repository.get_video_asset(session, item_id, "preview_proxy")
                if proxy is not None:
                    try:
                        proxy_path = resolve_confined_artifact_path(
                            config.artifacts_dir, proxy.relative_path, must_exist=True
                        )
                        return _ok(
                            request,
                            "media.resolve",
                            ResolvedMediaData(
                                file_path=str(proxy_path),
                                mime_type=proxy.mime_type,
                                file_size_bytes=proxy_path.stat().st_size,
                                etag=proxy.sha256_checksum[:16],
                            ),
                        )
                    except PathSecurityError:
                        # Fall through to source file if proxy was deleted externally
                        pass

                source_path = validate_import_video_path(video.source_path)
                mime_type = _resolve_stream_mime(source_path, video.mime_type)
                return _ok(
                    request,
                    "media.resolve",
                    ResolvedMediaData(
                        file_path=str(source_path),
                        mime_type=mime_type,
                        file_size_bytes=source_path.stat().st_size,
                        etag=video.sha256_checksum[:16],
                    ),
                )

            except PathSecurityError as exc:
                status = 404 if exc.code == "FILE_NOT_FOUND" else 400
                return _fail(
                    request,
                    "media.resolve",
                    status_code=status,
                    code=exc.code,
                    message=exc.message,
                )

    @router.get("/storage/summary")
    def storage_summary(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            summary: StorageSummaryData = compute_storage_summary(config, session)
        return _ok(request, "storage.summary", summary)

    @router.post("/storage/cleanup")
    def storage_cleanup(
        request: Request,
        payload: StorageCleanupRequest | None = None,
    ) -> dict[str, Any]:
        req = payload or StorageCleanupRequest()
        with session_factory() as session:
            result: StorageCleanupData = cleanup_storage(
                config,
                session,
                active_job_ids=job_manager.active_job_ids(),
                clean_temp=req.clean_temp,
                clean_previews=req.clean_previews,
                clean_orphan_artifacts=req.clean_orphan_artifacts,
            )
        return _ok(request, "storage.cleanup", result)

    @router.get("/jobs")
    def list_jobs(
        request: Request,
        status: Annotated[JobStatus | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        with session_factory() as session:
            items, total = repository.list_jobs(session, status=status, limit=limit, offset=offset)
        return _ok(request, "job.list", JobListData(items=items, total=total))

    @router.get("/jobs/{job_id}")
    def get_job(request: Request, job_id: str) -> Any:
        with session_factory() as session:
            job_dto: JobRecordDTO | None = repository.get_job_with_events(session, job_id)
        if job_dto is None:
            return _fail(
                request,
                "job.get",
                status_code=404,
                code="JOB_NOT_FOUND",
                message="Requested processing job does not exist.",
            )
        return _ok(request, "job.get", job_dto)

    @router.post("/jobs/{job_id}/cancel")
    def cancel_job(request: Request, job_id: str) -> Any:
        with session_factory() as session:
            try:
                job_manager.cancel_job(session, job_id)
                job_dto = repository.get_job_with_events(session, job_id)
            except KeyError:
                return _fail(
                    request,
                    "job.cancel",
                    status_code=404,
                    code="JOB_NOT_FOUND",
                    message="Requested processing job does not exist.",
                )
        return _ok(request, "job.cancel", job_dto)

    @router.post("/jobs/{job_id}/retry")
    def retry_job(request: Request, job_id: str) -> Any:
        _, corr_id = _request_ids(request)
        with session_factory() as session:
            original = session.get(ScanJob, job_id)
            if original is None:
                return _fail(
                    request,
                    "job.retry",
                    status_code=404,
                    code="JOB_NOT_FOUND",
                    message="Requested processing job does not exist.",
                )
            if JobStatus(original.status) not in {JobStatus.FAILED, JobStatus.CANCELLED}:
                return _fail(
                    request,
                    "job.retry",
                    status_code=409,
                    code="JOB_NOT_RETRYABLE",
                    message="Only FAILED or CANCELLED jobs can be retried.",
                )
            cfg = json.loads(original.config_json or "{}")
            task = str(cfg.get("task") or "import_metadata")
            profile = ProcessingProfile(original.profile)

            if task in {"extract_frames", "detect_scenes", "preview_proxy", "embed_video"}:
                video_id = str(cfg.get("video_id") or original.video_id or "")
                video_dto = repository.get_video(session, video_id) if video_id else None
                if video_dto is None:
                    return _fail(
                        request,
                        "job.retry",
                        status_code=404,
                        code="VIDEO_NOT_FOUND",
                        message="Original video record no longer exists and cannot be retried.",
                    )
                retry_msg_map = {
                    "detect_scenes": "Retrying local shot boundary detection.",
                    "extract_frames": "Retrying local keyframe extraction.",
                    "preview_proxy": "Retrying local preview proxy generation.",
                    "embed_video": "Retrying local visual AI embedding generation.",
                }
                retry_msg = retry_msg_map[task]
                new_job = job_manager.create_job(
                    session,
                    job_type=JobType(original.job_type),
                    profile=profile,
                    correlation_id=corr_id,
                    video_id=video_id,
                    config=cfg,
                    retry_of_job_id=job_id,
                    initial_message=retry_msg,
                )
                new_job_dto = repository.get_job_with_events(session, new_job.id)
                assert new_job_dto is not None

                if task == "detect_scenes":
                    job_worker.enqueue_detect_scenes(new_job_dto.id)
                elif task == "extract_frames":
                    job_worker.enqueue_extract_frames(new_job_dto.id)
                elif task == "embed_video":
                    job_worker.enqueue_embed_video(new_job_dto.id)
                else:
                    job_worker.enqueue_preview_proxy(new_job_dto.id)

                return _ok(
                    request,
                    "job.retry",
                    RetryJobData(job=new_job_dto, video=video_dto),
                )

            source_path = cfg.get("source_path")
            if not source_path:
                return _fail(
                    request,
                    "job.retry",
                    status_code=422,
                    code="JOB_MISSING_SOURCE",
                    message="Original job does not contain enough configuration to retry.",
                )
            retry_req = VideoImportRequest(
                source_path=source_path,
                role=VideoRole(cfg.get("role", VideoRole.QUERY.value)),
                display_name=cfg.get("display_name"),
                notes=cfg.get("notes"),
                profile=profile,
            )

        result, err, status_code = _execute_import_job(
            config=config,
            session_factory=session_factory,
            job_manager=job_manager,
            payload=retry_req,
            correlation_id=corr_id,
            retry_of_job_id=job_id,
        )
        if err is not None:
            return _fail(
                request,
                "job.retry",
                status_code=status_code,
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                details=err.details,
            )
        assert result is not None
        return _ok(
            request,
            "job.retry",
            RetryJobData(
                job=result.job,
                video=result.video,
                exact_duplicate_of_video_ids=result.exact_duplicate_of_video_ids,
            ),
        )

    @router.get("/settings")
    def get_settings(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            settings, categories = repository.get_settings(session)
        return _ok(request, "settings.get", SettingsData(settings=settings, categories=categories))

    @router.put("/settings")
    def put_settings(request: Request, payload: SettingsUpdateRequest) -> Any:
        with session_factory() as session:
            try:
                settings, categories = repository.update_settings(session, payload.updates)
            except ValueError as exc:
                return _fail(
                    request,
                    "settings.update",
                    status_code=400,
                    code="INVALID_SETTING",
                    message=str(exc),
                )
        return _ok(
            request, "settings.update", SettingsData(settings=settings, categories=categories)
        )

    @router.post("/database/backup")
    def backup_database(request: Request) -> dict[str, Any]:
        backup_path, size_bytes, integrity = backup_sqlite_database(
            config.db_path, config.backup_dir
        )
        return _ok(
            request,
            "database.backup",
            BackupData(
                backup_path=str(backup_path),
                size_bytes=size_bytes,
                integrity_check=integrity,
                created_at=utc_now_iso(),
            ),
        )

    @router.post("/system/shutdown")
    def shutdown(request: Request) -> dict[str, Any]:
        cancelled = job_manager.cancel_all_active_jobs(reason="Graceful engine shutdown.")
        model_manager.shutdown()
        embedder.unload()
        if shutdown_callback is not None:
            threading.Timer(0.05, shutdown_callback).start()
        return _ok(
            request,
            "system.shutdown",
            ShutdownData(shutting_down=True, cancelled_jobs=cancelled),
        )

    return router
