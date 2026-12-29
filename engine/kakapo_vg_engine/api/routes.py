"""Allowlisted local IPC routes for Kakapo VG M1–M2."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine import __version__
from kakapo_vg_engine.audio.extractor import (
    AudioProcessingError,
    extract_normalized_mono_wav,
    probe_audio_file,
)
from kakapo_vg_engine.audio.fingerprint import (
    ALGO_CHROMAPRINT_FPCALC,
    active_audio_algorithm,
    compute_encoded_chromaprint_from_wav,
    fingerprint_normalized_wav,
    resolve_fpcalc_binary,
)
from kakapo_vg_engine.audio.matcher import match_audio_against_candidates
from kakapo_vg_engine.config import EngineConfig, detect_hardware
from kakapo_vg_engine.contracts.schemas import (
    AcoustIdLookupData,
    AcoustIdLookupRequest,
    AnalyzeVideoAudioRequest,
    ApiEnvelope,
    ApiError,
    AudioAssetListData,
    AudioImportData,
    AudioImportRequest,
    AudioMatchSegmentDTO,
    AudioReferenceMatchDTO,
    AudioSearchData,
    BackupData,
    BatchScanRequest,
    ClearMatchesData,
    CollectionAudioMembershipData,
    CollectionAudioRequest,
    CollectionDeleteData,
    CollectionListData,
    CollectionMembershipData,
    CollectionRefDTO,
    CollectionVideoRequest,
    CompareVideosRequest,
    ComparisonSummaryDTO,
    CreateCollectionRequest,
    DashboardStatsData,
    DeleteAudioAssetData,
    DeleteReportData,
    DeleteSourceCandidateData,
    DeleteVideoData,
    DetectScenesRequest,
    DiagnosticsData,
    DiscoverySearchHitDTO,
    EmbedVideoRequest,
    EventLevel,
    ExtractedFrameListData,
    ExtractFramesRequest,
    FrameMatchPairDTO,
    GenerateReportRequest,
    HealthData,
    IndexBackupData,
    IndexStatusData,
    IndexVerifyData,
    IndexVersionDTO,
    IndexVideoRequest,
    InspectReferenceUrlData,
    InspectReferenceUrlRequest,
    JobListData,
    JobRecordDTO,
    JobStatus,
    JobType,
    LibrarySearchData,
    LibrarySearchRequest,
    LibraryVideoMatchDTO,
    MatchSegmentsRequest,
    ModelCancelData,
    ModelDeleteData,
    ModelImportRequest,
    ModelListData,
    ModelVersionDTO,
    ProcessingProfile,
    RebuildIndexRequest,
    ReportListData,
    ReportRecordDTO,
    ResolvedMediaData,
    ResolvedReportPdfData,
    RetryJobData,
    RiskCategory,
    SaveSourceCandidateRequest,
    SceneListData,
    SearchVideoAudioRequest,
    SettingsData,
    SettingsUpdateRequest,
    ShutdownData,
    SourceCandidateDTO,
    SourceCandidateListData,
    StorageCleanupData,
    StorageCleanupRequest,
    StorageSummaryData,
    UpdateCollectionRequest,
    UpdateMatchReviewNotesRequest,
    UpdateSourceCandidateRequest,
    VideoComparisonData,
    VideoImportData,
    VideoImportRequest,
    VideoListData,
    VideoMatchesData,
    VideoRecordDTO,
    VideoRole,
    YouTubeSearchData,
    YouTubeSearchRequest,
    utc_now_iso,
)
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.engine import backup_sqlite_database
from kakapo_vg_engine.db.models import ModelVersion, ReferenceCollection, ScanJob, Video
from kakapo_vg_engine.discovery import (
    YOUTUBE_SEARCH_QUOTA_UNITS,
    DiscoveryError,
    DiscoveryHttpClient,
    canonicalize_source_url,
    inspect_reference_url,
    lookup_acoustid_recording,
    search_youtube_metadata,
)
from kakapo_vg_engine.indexing.manager import IndexManagerError, VisualIndexManager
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
    validate_import_audio_path,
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


def _execute_audio_import_job(
    *,
    config: EngineConfig,
    session_factory: sessionmaker[Session],
    job_manager: JobManager,
    payload: AudioImportRequest,
    correlation_id: str,
    retry_of_job_id: str | None = None,
) -> tuple[AudioImportData | None, ApiError | None, int]:
    """Validate, extract ephemeral mono PCM, fingerprint, and persist a standalone audio track."""
    with session_factory() as session:
        if (
            payload.collection_id
            and session.get(ReferenceCollection, payload.collection_id) is None
        ):
            return (
                None,
                ApiError(
                    code="COLLECTION_NOT_FOUND",
                    message="Requested reference collection does not exist.",
                    retryable=False,
                ),
                404,
            )
        job = job_manager.create_job(
            session,
            job_type=JobType.INDEX_REFERENCE,
            profile=payload.profile,
            correlation_id=correlation_id,
            video_id=None,
            config={
                "task": "import_audio",
                "source_path": payload.source_path,
                "display_name": payload.display_name,
                "collection_id": payload.collection_id,
            },
            retry_of_job_id=retry_of_job_id,
            initial_message="Queued local audio reference validation and fingerprinting.",
        )
        job_id = job.id

    cancel_flag = job_manager.register_active_job(job_id)
    job_temp_dir: Path | None = None
    temp_wav: Path | None = None
    try:
        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.INITIALIZING,
                message="Validating local audio file path and permissions.",
                progress_percent=10.0,
            )

        canonical_path = validate_import_audio_path(payload.source_path)

        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.EXTRACTING_METADATA,
                message="Inspecting audio stream with FFprobe and computing SHA-256 checksum.",
                progress_percent=25.0,
                details={"filename": canonical_path.name},
            )
            settings, _ = repository.get_settings(session)
            raw_threads = settings.get("processing.max_cpu_threads")
            max_threads = int(raw_threads) if isinstance(raw_threads, (int, float)) else None

        probed = probe_audio_file(canonical_path, ffprobe_bin=config.ffprobe_bin)
        if cancel_flag.is_set():
            raise OperationCancelledError("Audio import cancelled before checksum computation.")

        checksum = compute_file_sha256(canonical_path, cancel_check=cancel_flag.is_set)
        active_algo, _ = active_audio_algorithm(config.fpcalc_bin)

        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.ANALYZING_AUDIO,
                message=f"Extracting 11,025 Hz mono PCM and fingerprinting ({active_algo})…",
                progress_percent=50.0,
                details={"audio_algorithm": active_algo},
            )

        job_temp_dir = create_safe_job_temp_dir(config.temp_dir, job_id)
        temp_wav = job_temp_dir / "audio_11025_mono.wav"
        stderr_log = job_temp_dir / "ffmpeg_audio_import.log"

        decoded_dur = extract_normalized_mono_wav(
            canonical_path,
            temp_wav,
            stderr_log_path=stderr_log,
            duration_seconds=probed.duration_seconds,
            ffmpeg_bin=config.ffmpeg_bin,
            max_cpu_threads=max_threads,
            cancel_check=cancel_flag.is_set,
        )
        computed = fingerprint_normalized_wav(
            temp_wav,
            fpcalc_bin=config.fpcalc_bin,
            cancel_check=cancel_flag.is_set,
        )

        tag_title = probed.tags.get("title")
        fallback_name = tag_title or canonical_path.stem or canonical_path.name
        display_name = (payload.display_name or fallback_name).strip() or canonical_path.name

        with session_factory() as session:
            audio_dto, dup_ids = repository.create_standalone_audio_asset_with_fingerprint(
                session,
                display_name=display_name,
                source_path=str(canonical_path),
                duration_seconds=decoded_dur,
                sha256_checksum=checksum,
                fingerprint=computed,
                collection_id=payload.collection_id,
            )
            repository.sync_audio_index_version(session, active_algorithm=computed.algorithm)
            job_manager.transition(
                session,
                job_id,
                JobStatus.COMPLETED,
                message=(
                    f"Indexed reference audio '{display_name}' locally "
                    f"({computed.algorithm}, {computed.subfingerprint_count} sub-fingerprints)."
                ),
                progress_percent=100.0,
                details={
                    "audio_asset_id": audio_dto.id,
                    "audio_algorithm": computed.algorithm,
                    "subfingerprint_count": computed.subfingerprint_count,
                    "duration_seconds": decoded_dur,
                    "exact_duplicate_count": len(dup_ids),
                },
            )
            job_dto = repository.get_job_with_events(session, job_id)
            assert job_dto is not None

        return (
            AudioImportData(
                audio=audio_dto,
                job=job_dto,
                exact_duplicate_of_audio_ids=dup_ids,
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
    except AudioProcessingError as exc:
        with session_factory() as session:
            job_manager.transition(
                session,
                job_id,
                JobStatus.FAILED,
                message=exc.message,
                level=EventLevel.ERROR,
                error_code=exc.code,
                error_message=exc.message,
                recoverable=exc.retryable,
                details=exc.details,
            )
        return (
            None,
            ApiError(
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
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
                message="Unexpected error while importing audio reference.",
                level=EventLevel.ERROR,
                error_code="AUDIO_IMPORT_INTERNAL_ERROR",
                error_message="Unexpected error while importing audio reference.",
                recoverable=True,
            )
        return (
            None,
            ApiError(
                code="AUDIO_IMPORT_INTERNAL_ERROR",
                message="Unexpected error while importing audio reference.",
                retryable=True,
                details={"job_id": job_id},
            ),
            500,
        )
    finally:
        if temp_wav is not None and temp_wav.exists():
            temp_wav.unlink(missing_ok=True)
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
    index_manager: VisualIndexManager,
    recovered_job_count: int,
    shutdown_callback: Any | None = None,
    discovery_http_client: DiscoveryHttpClient | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/v1")
    discovery_http = discovery_http_client or DiscoveryHttpClient()
    youtube_key_header = "X-KakapoVG-YouTube-Key"
    acoustid_key_header = "X-KakapoVG-AcoustID-Key"

    def _build_model_list(session: Session) -> ModelListData:
        hw = detect_hardware(config.ffmpeg_bin, config.ffprobe_bin, config.fpcalc_bin)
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
        hw = detect_hardware(config.ffmpeg_bin, config.ffprobe_bin, config.fpcalc_bin)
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
                "fpcalc_available": hw["fpcalc"]["available"],
            },
        )
        return _ok(request, "system.health", data)

    @router.get("/diagnostics")
    def diagnostics(request: Request) -> dict[str, Any]:
        hw = detect_hardware(config.ffmpeg_bin, config.ffprobe_bin, config.fpcalc_bin)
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
        collection_id: Annotated[str | None, Query(max_length=64)] = None,
        duplicates_only: Annotated[bool, Query()] = False,
        search: Annotated[str | None, Query(max_length=256)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        with session_factory() as session:
            items, total = repository.list_videos(
                session,
                role=role,
                collection_id=collection_id,
                duplicates_only=duplicates_only,
                search=search,
                limit=limit,
                offset=offset,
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
            index_manager.remove_video_vectors(session, video_id)
            deleted = repository.delete_video(session, video_id)
            if deleted:
                active_algo, _ = active_audio_algorithm(config.fpcalc_bin)
                repository.sync_audio_index_version(session, active_algorithm=active_algo)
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
            repository.reconcile_reference_staleness_for_model(session, model_version_id)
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

    @router.get("/collections")
    def list_collections(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            items = repository.list_collections(session)
        return _ok(
            request,
            "collections.list",
            CollectionListData(items=items, total=len(items)),
        )

    @router.post("/collections")
    def create_collection(request: Request, payload: CreateCollectionRequest) -> Any:
        with session_factory() as session:
            try:
                created = repository.create_collection(
                    session, name=payload.name, description=payload.description
                )
            except ValueError as exc:
                return _fail(
                    request,
                    "collections.create",
                    status_code=409,
                    code="COLLECTION_CONFLICT",
                    message=str(exc),
                )
        return _ok(request, "collections.create", created)

    @router.patch("/collections/{collection_id}")
    def update_collection(
        request: Request, collection_id: str, payload: UpdateCollectionRequest
    ) -> Any:
        with session_factory() as session:
            try:
                updated = repository.update_collection(
                    session,
                    collection_id,
                    name=payload.name,
                    description=payload.description,
                )
            except ValueError as exc:
                return _fail(
                    request,
                    "collections.update",
                    status_code=409,
                    code="COLLECTION_CONFLICT",
                    message=str(exc),
                )
        if updated is None:
            return _fail(
                request,
                "collections.update",
                status_code=404,
                code="COLLECTION_NOT_FOUND",
                message="Requested reference collection does not exist.",
            )
        return _ok(request, "collections.update", updated)

    @router.delete("/collections/{collection_id}")
    def delete_collection(request: Request, collection_id: str) -> Any:
        with session_factory() as session:
            deleted = repository.delete_collection(session, collection_id)
        if not deleted:
            return _fail(
                request,
                "collections.delete",
                status_code=404,
                code="COLLECTION_NOT_FOUND",
                message="Requested reference collection does not exist.",
            )
        return _ok(
            request,
            "collections.delete",
            CollectionDeleteData(deleted_collection_id=collection_id, videos_preserved=True),
        )

    @router.post("/collections/{collection_id}/videos")
    def add_video_to_collection(
        request: Request, collection_id: str, payload: CollectionVideoRequest
    ) -> Any:
        with session_factory() as session:
            try:
                repository.add_video_to_collection(
                    session, collection_id=collection_id, video_id=payload.video_id
                )
            except KeyError as exc:
                code = str(exc.args[0]) if exc.args else "NOT_FOUND"
                msg = (
                    "Requested reference collection does not exist."
                    if code == "COLLECTION_NOT_FOUND"
                    else "Requested video record does not exist."
                )
                return _fail(
                    request,
                    "collections.add_video",
                    status_code=404,
                    code=code,
                    message=msg,
                )
        return _ok(
            request,
            "collections.add_video",
            CollectionMembershipData(
                collection_id=collection_id, video_id=payload.video_id, member=True
            ),
        )

    @router.delete("/collections/{collection_id}/videos/{video_id}")
    def remove_video_from_collection(
        request: Request, collection_id: str, video_id: str
    ) -> Any:
        with session_factory() as session:
            repository.remove_video_from_collection(
                session, collection_id=collection_id, video_id=video_id
            )
        return _ok(
            request,
            "collections.remove_video",
            CollectionMembershipData(
                collection_id=collection_id, video_id=video_id, member=False
            ),
        )

    @router.post("/collections/{collection_id}/audio")
    def add_audio_to_collection(
        request: Request, collection_id: str, payload: CollectionAudioRequest
    ) -> Any:
        with session_factory() as session:
            try:
                repository.add_audio_to_collection(
                    session,
                    collection_id=collection_id,
                    audio_asset_id=payload.audio_asset_id,
                )
            except KeyError as exc:
                code = str(exc.args[0]) if exc.args else "NOT_FOUND"
                msg = (
                    "Requested reference collection does not exist."
                    if code == "COLLECTION_NOT_FOUND"
                    else "Requested audio reference record does not exist."
                )
                return _fail(
                    request,
                    "collections.add_audio",
                    status_code=404,
                    code=code,
                    message=msg,
                )
        return _ok(
            request,
            "collections.add_audio",
            CollectionAudioMembershipData(
                collection_id=collection_id,
                audio_asset_id=payload.audio_asset_id,
                member=True,
            ),
        )

    @router.delete("/collections/{collection_id}/audio/{audio_asset_id}")
    def remove_audio_from_collection(
        request: Request, collection_id: str, audio_asset_id: str
    ) -> Any:
        with session_factory() as session:
            repository.remove_audio_from_collection(
                session, collection_id=collection_id, audio_asset_id=audio_asset_id
            )
        return _ok(
            request,
            "collections.remove_audio",
            CollectionAudioMembershipData(
                collection_id=collection_id,
                audio_asset_id=audio_asset_id,
                member=False,
            ),
        )

    @router.post("/audio/import")
    def import_audio_reference(request: Request, payload: AudioImportRequest) -> Any:
        _, corr_id = _request_ids(request)
        result, err, status_code = _execute_audio_import_job(
            config=config,
            session_factory=session_factory,
            job_manager=job_manager,
            payload=payload,
            correlation_id=corr_id,
        )
        if err is not None:
            return _fail(
                request,
                "audio.import",
                status_code=status_code,
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                details=err.details,
            )
        return _ok(request, "audio.import", result)

    @router.get("/audio")
    def list_audio_assets(
        request: Request,
        role: Annotated[VideoRole | None, Query()] = None,
        source_kind: Annotated[str | None, Query(pattern="^(all|standalone|video)$")] = None,
        collection_id: Annotated[str | None, Query(max_length=64)] = None,
        search: Annotated[str | None, Query(max_length=256)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        active_algo, fpcalc_path = active_audio_algorithm(config.fpcalc_bin)
        effective_kind = None if source_kind in {None, "all"} else source_kind
        with session_factory() as session:
            items, total, standalone_count, video_audio_count = repository.list_audio_assets(
                session,
                role=role,
                source_kind=effective_kind,
                collection_id=collection_id,
                search=search,
                preferred_algorithm=active_algo,
                limit=limit,
                offset=offset,
            )
        return _ok(
            request,
            "audio.list",
            AudioAssetListData(
                items=items,
                total=total,
                fpcalc_available=fpcalc_path is not None,
                active_algorithm=active_algo,
                standalone_count=standalone_count,
                video_audio_count=video_audio_count,
            ),
        )

    @router.delete("/audio/{audio_asset_id}")
    def delete_audio_asset(request: Request, audio_asset_id: str) -> Any:
        with session_factory() as session:
            outcome = repository.delete_standalone_audio_asset(session, audio_asset_id)
            if outcome == "deleted":
                active_algo, _ = active_audio_algorithm(config.fpcalc_bin)
                repository.sync_audio_index_version(session, active_algorithm=active_algo)
        if outcome == "not_found":
            return _fail(
                request,
                "audio.delete",
                status_code=404,
                code="AUDIO_NOT_FOUND",
                message="Requested audio reference record does not exist.",
            )
        if outcome == "linked_to_video":
            return _fail(
                request,
                "audio.delete",
                status_code=409,
                code="AUDIO_LINKED_TO_VIDEO",
                message=(
                    "Video soundtrack records are managed with their parent video. "
                    "Remove the parent video in Reference Library → Videos if needed."
                ),
            )
        return _ok(
            request,
            "audio.delete",
            DeleteAudioAssetData(
                deleted_audio_asset_id=audio_asset_id,
                source_file_preserved=True,
            ),
        )

    @router.post("/videos/{video_id}/analyze-audio")
    def analyze_video_audio(
        request: Request,
        video_id: str,
        payload: AnalyzeVideoAudioRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or AnalyzeVideoAudioRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.analyze_audio",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            meta = video.video_metadata
            if meta is None or not bool(meta.has_audio):
                return _fail(
                    request,
                    "video.analyze_audio",
                    status_code=422,
                    code="NO_AUDIO_STREAM",
                    message="This video does not contain an audio stream.",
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
                    "task": "analyze_video_audio",
                    "video_id": video_id,
                    "force": req.force,
                },
                initial_message="Queued local audio extraction and fingerprinting.",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_analyze_video_audio(job_dto.id)
        return _ok(request, "video.analyze_audio", job_dto)

    @router.post("/videos/{video_id}/search-audio")
    def search_video_audio(
        request: Request,
        video_id: str,
        payload: SearchVideoAudioRequest | None = None,
    ) -> Any:
        req = payload or SearchVideoAudioRequest()
        active_algo, _ = active_audio_algorithm(config.fpcalc_bin)
        effective_kind = None if req.source_kind in {None, "all"} else req.source_kind

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.search_audio",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )

            collection_name: str | None = None
            if req.collection_id:
                col_row = session.get(ReferenceCollection, req.collection_id)
                if col_row is None:
                    return _fail(
                        request,
                        "video.search_audio",
                        status_code=404,
                        code="COLLECTION_NOT_FOUND",
                        message="Requested reference collection does not exist.",
                    )
                collection_name = col_row.name

            query_pair = repository.get_video_audio_fingerprint(
                session, video_id, preferred_algorithm=active_algo
            )
            if query_pair is None:
                return _fail(
                    request,
                    "video.search_audio",
                    status_code=422,
                    code="AUDIO_NOT_ANALYZED",
                    message=(
                        "No local audio fingerprint exists for this video yet. "
                        "Run Analyze Audio before searching reference audio."
                    ),
                )

            query_asset, query_fp = query_pair
            candidates = repository.list_reference_audio_fingerprints(
                session,
                preferred_algorithm=query_fp.algorithm,
                collection_id=req.collection_id,
                source_kind=effective_kind,
                exclude_video_id=video_id,
            )

        outcome = match_audio_against_candidates(
            query_algorithm=query_fp.algorithm,
            query_duration_seconds=query_fp.duration_seconds,
            query_sha256=query_asset.sha256_checksum,
            query_raw_blob=query_fp.raw_fingerprint_blob,
            candidates=candidates,
            min_segment_seconds=req.min_segment_seconds,
            max_results=req.max_results,
        )

        engine_label = (
            "Chromaprint (fpcalc algorithm 2)"
            if query_fp.algorithm == ALGO_CHROMAPRINT_FPCALC
            else "Local FFmpeg/NumPy PCM Chromagram fallback (chroma_subfp_v1)"
        )
        limitations = [
            f"Local offline acoustic comparison only using {engine_label}; "
            "no cloud AcoustID, YouTube Content ID, or Meta Rights Manager databases were queried.",
            "Audio fingerprint similarity detects potential recording overlap and does not "
            "verify music licensing, ownership, or fair-use rights.",
        ]
        if outcome.skipped_incompatible_algorithm_count > 0:
            limitations.append(
                f"{outcome.skipped_incompatible_algorithm_count} indexed reference audio "
                "record(s) used a different fingerprinting algorithm and were skipped "
                "(re-analyze them to match with the current engine)."
            )

        match_dtos = [
            AudioReferenceMatchDTO(
                reference_audio_asset_id=m.reference_audio_asset_id,
                reference_video_id=m.reference_video_id,
                reference_display_name=m.reference_display_name,
                reference_source_kind=m.reference_source_kind,
                algorithm=m.algorithm,
                exact_sha256_match=m.exact_sha256_match,
                best_similarity=m.best_similarity,
                total_matched_duration_sec=m.total_matched_duration_sec,
                query_coverage_ratio=m.query_coverage_ratio,
                match_classification=m.match_classification,
                segments=[
                    AudioMatchSegmentDTO(
                        query_start_sec=s.query_start_sec,
                        query_end_sec=s.query_end_sec,
                        ref_start_sec=s.ref_start_sec,
                        ref_end_sec=s.ref_end_sec,
                        matched_duration_sec=s.matched_duration_sec,
                        subfingerprint_count=s.subfingerprint_count,
                        mean_bit_similarity=s.mean_bit_similarity,
                        bit_error_rate=s.bit_error_rate,
                        peak_bit_similarity=s.peak_bit_similarity,
                        classification=s.classification,
                    )
                    for s in m.segments
                ],
            )
            for m in outcome.matches
        ]

        return _ok(
            request,
            "video.search_audio",
            AudioSearchData(
                query_video_id=video_id,
                query_video_name=video.display_name,
                query_audio_asset_id=query_asset.id,
                query_algorithm=query_fp.algorithm,
                query_duration_seconds=query_fp.duration_seconds,
                query_subfingerprint_count=query_fp.subfingerprint_count,
                collection_id=req.collection_id,
                collection_name=collection_name,
                references_searched=outcome.references_searched,
                standalone_references_searched=outcome.standalone_references_searched,
                video_references_searched=outcome.video_references_searched,
                skipped_incompatible_algorithm_count=outcome.skipped_incompatible_algorithm_count,
                matches=match_dtos,
                limitations=limitations,
            ),
        )

    @router.post("/videos/{video_id}/match-segments")
    def match_video_segments(
        request: Request,
        video_id: str,
        payload: MatchSegmentsRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or MatchSegmentsRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.match_segments",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            if req.collection_id is not None:
                col = session.get(ReferenceCollection, req.collection_id)
                if col is None:
                    return _fail(
                        request,
                        "video.match_segments",
                        status_code=404,
                        code="COLLECTION_NOT_FOUND",
                        message="Requested reference collection does not exist.",
                    )
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job = job_manager.create_job(
                session,
                job_type=JobType.ANALYZE_VIDEO,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "match_segments",
                    "video_id": video_id,
                    "collection_id": req.collection_id,
                    "enable_mirror": req.enable_mirror,
                    "enable_crop": req.enable_crop,
                    "enable_border_trim": req.enable_border_trim,
                    "include_audio": req.include_audio,
                    "max_references": req.max_references,
                },
                initial_message=(
                    "Queued local temporal segment alignment and multimodal evidence scan."
                ),
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_match_video_segments(job_dto.id)
        return _ok(request, "video.match_segments", job_dto)

    @router.get("/videos/{video_id}/matches")
    def list_video_matches(request: Request, video_id: str) -> Any:
        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.list_matches",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            data: VideoMatchesData = repository.list_video_matches(session, video_id)
        return _ok(request, "video.list_matches", data)

    @router.delete("/videos/{video_id}/matches")
    def clear_video_matches(request: Request, video_id: str) -> Any:
        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.clear_matches",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            deleted = repository.clear_video_matches(session, video_id)
        return _ok(
            request,
            "video.clear_matches",
            ClearMatchesData(query_video_id=video_id, deleted_match_count=deleted),
        )

    @router.patch("/matches/{match_id}/review-notes")
    def update_match_review_notes(
        request: Request,
        match_id: str,
        payload: UpdateMatchReviewNotesRequest,
    ) -> Any:
        with session_factory() as session:
            updated = repository.update_match_review_notes(
                session, match_id=match_id, review_notes=payload.review_notes
            )
        if updated is None:
            return _fail(
                request,
                "match.update_review_notes",
                status_code=404,
                code="MATCH_NOT_FOUND",
                message="Requested match record does not exist.",
            )
        return _ok(request, "match.update_review_notes", updated)

    @router.post("/videos/{video_id}/reports")
    def generate_video_report(
        request: Request,
        video_id: str,
        payload: GenerateReportRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or GenerateReportRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "report.generate",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            if req.collection_id is not None:
                col = session.get(ReferenceCollection, req.collection_id)
                if col is None:
                    return _fail(
                        request,
                        "report.generate",
                        status_code=404,
                        code="COLLECTION_NOT_FOUND",
                        message="Requested reference collection does not exist.",
                    )
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job = job_manager.create_job(
                session,
                job_type=JobType.ANALYZE_VIDEO,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "generate_report",
                    "video_id": video_id,
                    "include_pdf": req.include_pdf,
                    "licensing_verified": req.licensing_verified,
                    "licensing_note": req.licensing_note,
                    "collection_id": req.collection_id,
                },
                initial_message="Queued local investigation report generation.",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_generate_report(job_dto.id)
        return _ok(request, "report.generate", job_dto)

    @router.get("/reports")
    def list_reports(
        request: Request,
        video_id: Annotated[str | None, Query(max_length=64)] = None,
        risk: Annotated[RiskCategory | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        with session_factory() as session:
            data: ReportListData = repository.list_reports(
                session,
                video_id=video_id,
                risk=risk,
                limit=limit,
                offset=offset,
                artifacts_dir_path=config.artifacts_dir,
            )
        return _ok(request, "report.list", data)

    @router.get("/reports/{report_id}")
    def get_report(request: Request, report_id: str) -> Any:
        with session_factory() as session:
            dto: ReportRecordDTO | None = repository.get_report(
                session, report_id, artifacts_dir_path=config.artifacts_dir
            )
        if dto is None:
            return _fail(
                request,
                "report.get",
                status_code=404,
                code="REPORT_NOT_FOUND",
                message="Requested investigation report does not exist.",
            )
        return _ok(request, "report.get", dto)

    @router.get("/reports/{report_id}/resolve-pdf")
    def resolve_report_pdf(request: Request, report_id: str) -> Any:
        """Authenticated local PDF path descriptor for Rust Save-As export."""
        with session_factory() as session:
            dto = repository.get_report(
                session, report_id, artifacts_dir_path=config.artifacts_dir
            )
        if dto is None:
            return _fail(
                request,
                "report.resolve_pdf",
                status_code=404,
                code="REPORT_NOT_FOUND",
                message="Requested investigation report does not exist.",
            )
        if not dto.pdf_relative_path:
            return _fail(
                request,
                "report.resolve_pdf",
                status_code=404,
                code="REPORT_PDF_NOT_AVAILABLE",
                message="This report does not have an exported PDF artifact.",
            )
        try:
            resolved = resolve_confined_artifact_path(
                config.artifacts_dir, dto.pdf_relative_path, must_exist=True
            )
        except PathSecurityError as exc:
            status = 404 if exc.code == "FILE_NOT_FOUND" else 400
            return _fail(
                request,
                "report.resolve_pdf",
                status_code=status,
                code=exc.code,
                message=exc.message,
            )
        safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", dto.video_name or "kakapo_report").strip(
            "._"
        ) or "kakapo_report"
        return _ok(
            request,
            "report.resolve_pdf",
            ResolvedReportPdfData(
                report_id=dto.id,
                file_path=str(resolved),
                file_size_bytes=resolved.stat().st_size,
                suggested_filename=f"kakapo-vg-report-{safe_stem[:48]}.pdf",
            ),
        )

    @router.delete("/reports/{report_id}")
    def delete_report(request: Request, report_id: str) -> Any:
        with session_factory() as session:
            deleted, pdf_rel = repository.delete_report(session, report_id)
        if not deleted:
            return _fail(
                request,
                "report.delete",
                status_code=404,
                code="REPORT_NOT_FOUND",
                message="Requested investigation report does not exist.",
            )
        pdf_deleted = False
        if pdf_rel:
            try:
                resolved = resolve_confined_artifact_path(
                    config.artifacts_dir, pdf_rel, must_exist=False
                )
                if resolved.exists():
                    resolved.unlink(missing_ok=True)
                    pdf_deleted = True
                if resolved.parent.is_dir() and resolved.parent.name == report_id:
                    shutil.rmtree(resolved.parent, ignore_errors=True)
            except PathSecurityError:
                pass
        return _ok(
            request,
            "report.delete",
            DeleteReportData(deleted_report_id=report_id, pdf_deleted=pdf_deleted),
        )

    @router.post("/scans/batch")
    def start_batch_scan(request: Request, payload: BatchScanRequest) -> Any:
        _, corr_id = _request_ids(request)
        unique_ids = list(dict.fromkeys(v.strip() for v in payload.video_ids if v.strip()))
        if not unique_ids:
            return _fail(
                request,
                "scan.batch",
                status_code=400,
                code="EMPTY_BATCH",
                message="Select at least one imported video to run a batch investigation scan.",
            )

        with session_factory() as session:
            if (
                payload.collection_id is not None
                and session.get(ReferenceCollection, payload.collection_id) is None
            ):
                return _fail(
                    request,
                    "scan.batch",
                    status_code=404,
                    code="COLLECTION_NOT_FOUND",
                    message="Requested reference collection does not exist.",
                )
            found_ids = set(
                session.scalars(select(Video.id).where(Video.id.in_(unique_ids))).all()
            )
            missing = [vid for vid in unique_ids if vid not in found_ids]
            if missing:
                return _fail(
                    request,
                    "scan.batch",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message=f"One or more selected videos do not exist ({len(missing)} missing).",
                )
            settings, _ = repository.get_settings(session)
            profile = payload.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job = job_manager.create_job(
                session,
                job_type=JobType.BATCH_ANALYZE,
                profile=profile,
                correlation_id=corr_id,
                video_id=unique_ids[0] if len(unique_ids) == 1 else None,
                config={
                    "task": "batch_analyze",
                    "video_ids": unique_ids,
                    "extraction_mode": payload.extraction_mode.value,
                    "collection_id": payload.collection_id,
                    "enable_mirror": payload.enable_mirror,
                    "enable_crop": payload.enable_crop,
                    "enable_border_trim": payload.enable_border_trim,
                    "include_audio": payload.include_audio,
                    "generate_report": payload.generate_report,
                    "include_pdf": payload.include_pdf,
                },
                initial_message=(
                    f"Queued local sequential batch investigation ({len(unique_ids)} "
                    f"{'video' if len(unique_ids) == 1 else 'videos'})."
                ),
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_batch_scan(job_dto.id)
        return _ok(request, "scan.batch", job_dto)

    @router.get("/index/status")
    def get_index_status(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            report = index_manager.get_index_status(session)
        active_dto = (
            IndexVersionDTO(
                id=report.active_index.id,
                index_type=report.active_index.index_type,
                model_version_id=report.active_index.model_version_id,
                model_key=report.active_index.model_key,
                model_format=report.active_index.model_format,
                schema_version=report.active_index.schema_version,
                backend_engine=report.active_index.backend_engine,
                relative_path=report.active_index.relative_path,
                entry_count=report.active_index.entry_count,
                checksum_sha256=report.active_index.checksum_sha256,
                status=report.active_index.status,
                file_size_bytes=report.active_index.file_size_bytes,
                created_at=report.active_index.created_at,
                updated_at=report.active_index.updated_at,
            )
            if report.active_index is not None
            else None
        )
        all_dtos = [
            IndexVersionDTO(
                id=item.id,
                index_type=item.index_type,
                model_version_id=item.model_version_id,
                model_key=item.model_key,
                model_format=item.model_format,
                schema_version=item.schema_version,
                backend_engine=item.backend_engine,
                relative_path=item.relative_path,
                entry_count=item.entry_count,
                checksum_sha256=item.checksum_sha256,
                status=item.status,
                file_size_bytes=item.file_size_bytes,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in report.all_indexes
        ]
        return _ok(
            request,
            "index.status",
            IndexStatusData(
                health=report.health,
                active_index=active_dto,
                all_indexes=all_dtos,
                active_model_version_id=report.active_model_version_id,
                active_model_key=report.active_model_key,
                active_model_format=report.active_model_format,
                total_reference_videos=report.total_reference_videos,
                indexed_reference_videos=report.indexed_reference_videos,
                stale_reference_videos=report.stale_reference_videos,
                unindexed_reference_videos=report.unindexed_reference_videos,
                total_indexed_vectors=report.total_indexed_vectors,
            ),
        )

    @router.post("/index/verify")
    def verify_index(request: Request) -> dict[str, Any]:
        with session_factory() as session:
            rep = index_manager.verify_active_index(session)
        return _ok(
            request,
            "index.verify",
            IndexVerifyData(
                healthy=rep.healthy,
                status=rep.status,
                index_version_id=rep.index_version_id,
                checksum_valid=rep.checksum_valid,
                loadable=rep.loadable,
                expected_vector_count=rep.expected_vector_count,
                actual_vector_count=rep.actual_vector_count,
                missing_key_count=rep.missing_key_count,
                orphan_key_count=rep.orphan_key_count,
                issues=rep.issues,
            ),
        )

    @router.post("/index/backup")
    def backup_index(request: Request) -> Any:
        with session_factory() as session:
            try:
                rep = index_manager.backup_active_index(session)
            except IndexManagerError as exc:
                status = 409 if exc.code in {"INDEX_UNINITIALIZED", "INDEX_CORRUPTED"} else 500
                return _fail(
                    request,
                    "index.backup",
                    status_code=status,
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                )
        return _ok(
            request,
            "index.backup",
            IndexBackupData(
                index_version_id=rep.index_version_id,
                backup_path=rep.backup_path,
                manifest_path=rep.manifest_path,
                size_bytes=rep.size_bytes,
                checksum_sha256=rep.checksum_sha256,
                entry_count=rep.entry_count,
                created_at=rep.created_at,
            ),
        )

    @router.post("/videos/{video_id}/index")
    def index_reference_video(
        request: Request,
        video_id: str,
        payload: IndexVideoRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or IndexVideoRequest()

        with session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                return _fail(
                    request,
                    "video.index",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            if video.role != VideoRole.REFERENCE.value:
                return _fail(
                    request,
                    "video.index",
                    status_code=400,
                    code="NOT_A_REFERENCE_VIDEO",
                    message="Only Reference Library videos can be indexed into the vector index.",
                )
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job = job_manager.create_job(
                session,
                job_type=JobType.INDEX_REFERENCE,
                profile=profile,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "index_reference",
                    "video_id": video_id,
                    "model_version_id": req.model_version_id,
                    "force": req.force,
                },
                initial_message=(
                    "Queued full reference reindexing."
                    if req.force
                    else "Queued incremental reference indexing."
                ),
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_index_reference(job_dto.id)
        return _ok(request, "video.index", job_dto)

    @router.post("/index/rebuild")
    def rebuild_index(
        request: Request,
        payload: RebuildIndexRequest | None = None,
    ) -> Any:
        _, corr_id = _request_ids(request)
        req = payload or RebuildIndexRequest()

        with session_factory() as session:
            settings, _ = repository.get_settings(session)
            profile = req.profile or ProcessingProfile(
                str(settings.get("processing.profile", ProcessingProfile.BALANCED.value))
            )
            job = job_manager.create_job(
                session,
                job_type=JobType.REINDEX_LIBRARY,
                profile=profile,
                correlation_id=corr_id,
                video_id=None,
                config={
                    "task": "reindex_library",
                    "model_version_id": req.model_version_id,
                    "embed_missing": req.embed_missing,
                },
                initial_message="Queued full local reference vector index rebuild.",
            )
            job_dto = repository.get_job_with_events(session, job.id)
            assert job_dto is not None

        job_worker.enqueue_rebuild_index(job_dto.id)
        return _ok(request, "index.rebuild", job_dto)

    @router.post("/library/search")
    def search_library(request: Request, payload: LibrarySearchRequest) -> Any:
        with session_factory() as session:
            try:
                res = index_manager.search_library(
                    session,
                    query_video_id=payload.query_video_id,
                    collection_id=payload.collection_id,
                    model_version_id=payload.model_version_id,
                    top_k_per_frame=payload.top_k_per_frame,
                    max_results=payload.max_results,
                    max_pairs_per_video=payload.max_pairs_per_video,
                )
            except IndexManagerError as exc:
                status = (
                    404
                    if exc.code in {"VIDEO_NOT_FOUND", "COLLECTION_NOT_FOUND"}
                    else 400
                )
                return _fail(
                    request,
                    "library.search",
                    status_code=status,
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                )

        dto = LibrarySearchData(
            query_video_id=res.query_video_id,
            query_video_name=res.query_video_name,
            collection_id=res.collection_id,
            collection_name=res.collection_name,
            searched_reference_count=res.searched_reference_count,
            indexed_reference_count=res.indexed_reference_count,
            index_version_id=res.index_version_id,
            search_mode=res.search_mode,
            perceptual_algorithm_version=res.perceptual_algorithm_version,
            embedding_model_key=res.embedding_model_key,
            embedding_model_version_tag=res.embedding_model_version_tag,
            embedding_model_format=res.embedding_model_format,
            matches=[
                LibraryVideoMatchDTO(
                    reference_video_id=m.reference_video_id,
                    reference_video_name=m.reference_video_name,
                    collections=[
                        CollectionRefDTO(id=cid, name=cname) for cid, cname in m.collections
                    ],
                    exact_file_match=m.exact_file_match,
                    exact_frame_match_count=m.exact_frame_match_count,
                    notable_pair_count=m.notable_pair_count,
                    strong_visual_pair_count=m.strong_visual_pair_count,
                    max_phash_similarity=m.max_phash_similarity,
                    max_dhash_similarity=m.max_dhash_similarity,
                    max_color_hist_similarity=m.max_color_hist_similarity,
                    max_clip_cosine=m.max_clip_cosine,
                    top_pairs=[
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
                        for p in m.top_pairs
                    ],
                )
                for m in res.matches
            ],
            limitations=res.limitations,
        )
        return _ok(request, "library.search", dto)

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

            if task == "online_discovery":
                return _fail(
                    request,
                    "job.retry",
                    status_code=409,
                    code="JOB_NOT_RETRYABLE",
                    message=(
                        "Online discovery lookups require explicit re-initiation from Analysis "
                        "Results and are never automatically retried."
                    ),
                )

            if task == "reindex_library":
                new_job = job_manager.create_job(
                    session,
                    job_type=JobType.REINDEX_LIBRARY,
                    profile=profile,
                    correlation_id=corr_id,
                    video_id=None,
                    config=cfg,
                    retry_of_job_id=job_id,
                    initial_message="Retrying full local reference vector index rebuild.",
                )
                new_job_dto = repository.get_job_with_events(session, new_job.id)
                assert new_job_dto is not None
                job_worker.enqueue_rebuild_index(new_job_dto.id)
                return _ok(request, "job.retry", RetryJobData(job=new_job_dto, video=None))

            if task == "batch_analyze":
                new_job = job_manager.create_job(
                    session,
                    job_type=JobType.BATCH_ANALYZE,
                    profile=profile,
                    correlation_id=corr_id,
                    video_id=original.video_id,
                    config=cfg,
                    retry_of_job_id=job_id,
                    initial_message="Retrying local sequential batch investigation scan.",
                )
                new_job_dto = repository.get_job_with_events(session, new_job.id)
                assert new_job_dto is not None
                job_worker.enqueue_batch_scan(new_job_dto.id)
                return _ok(request, "job.retry", RetryJobData(job=new_job_dto, video=None))

            if task == "import_audio":
                audio_source = cfg.get("source_path")
                if not audio_source:
                    return _fail(
                        request,
                        "job.retry",
                        status_code=422,
                        code="JOB_MISSING_SOURCE",
                        message="Original audio import job is missing source_path.",
                    )
                audio_req = AudioImportRequest(
                    source_path=str(audio_source),
                    display_name=cfg.get("display_name"),
                    collection_id=cfg.get("collection_id"),
                    profile=profile,
                )
                audio_res, audio_err, audio_status = _execute_audio_import_job(
                    config=config,
                    session_factory=session_factory,
                    job_manager=job_manager,
                    payload=audio_req,
                    correlation_id=corr_id,
                    retry_of_job_id=job_id,
                )
                if audio_err is not None:
                    return _fail(
                        request,
                        "job.retry",
                        status_code=audio_status,
                        code=audio_err.code,
                        message=audio_err.message,
                        retryable=audio_err.retryable,
                        details=audio_err.details,
                    )
                assert audio_res is not None
                return _ok(request, "job.retry", RetryJobData(job=audio_res.job, video=None))

            if task in {
                "extract_frames",
                "detect_scenes",
                "preview_proxy",
                "embed_video",
                "index_reference",
                "analyze_video_audio",
                "match_segments",
                "generate_report",
            }:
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
                    "index_reference": "Retrying local reference video indexing.",
                    "analyze_video_audio": "Retrying local video audio fingerprinting.",
                    "match_segments": "Retrying local temporal segment matching.",
                    "generate_report": "Retrying local investigation report generation.",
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
                elif task == "index_reference":
                    job_worker.enqueue_index_reference(new_job_dto.id)
                elif task == "analyze_video_audio":
                    job_worker.enqueue_analyze_video_audio(new_job_dto.id)
                elif task == "match_segments":
                    job_worker.enqueue_match_video_segments(new_job_dto.id)
                elif task == "generate_report":
                    job_worker.enqueue_generate_report(new_job_dto.id)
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

    # ------------------------------------------------------------------
    # M9: Strictly Optional, Disabled-by-Default Online Source Discovery
    # ------------------------------------------------------------------

    @router.get("/videos/{video_id}/source-candidates")
    def list_source_candidates_route(request: Request, video_id: str) -> Any:
        with session_factory() as session:
            if session.get(Video, video_id) is None:
                return _fail(
                    request,
                    "discovery.candidates.list",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            items = repository.list_source_candidates(session, video_id)
            online_ran, providers_used = repository.has_online_discovery_activity(
                session, video_id
            )
        return _ok(
            request,
            "discovery.candidates.list",
            SourceCandidateListData(
                query_video_id=video_id,
                items=items,
                total=len(items),
                online_discovery_ran=online_ran,
                online_providers_used=providers_used,
            ),
        )

    @router.post("/videos/{video_id}/source-candidates")
    def save_source_candidate_route(
        request: Request, video_id: str, payload: SaveSourceCandidateRequest
    ) -> Any:
        _, corr_id = _request_ids(request)
        try:
            canonical_url, _, _ = canonicalize_source_url(payload.source_url)
        except DiscoveryError as exc:
            return _fail(
                request,
                "discovery.candidates.save",
                status_code=exc.status_code,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )

        with session_factory() as session:
            if session.get(Video, video_id) is None:
                return _fail(
                    request,
                    "discovery.candidates.save",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            audit_job_id: str | None = None
            if payload.scan_job_id:
                existing_job = session.get(ScanJob, payload.scan_job_id)
                if existing_job is not None and existing_job.video_id == video_id:
                    audit_job_id = existing_job.id
            if audit_job_id is None:
                job = job_manager.create_job(
                    session,
                    job_type=JobType.ANALYZE_VIDEO,
                    profile=ProcessingProfile.BALANCED,
                    correlation_id=corr_id,
                    video_id=video_id,
                    config={
                        "task": "online_discovery",
                        "provider": payload.provider,
                        "query_video_id": video_id,
                        "network_called": payload.provider != "manual_url",
                    },
                    initial_message=f"Saved external source candidate ({payload.provider}).",
                )
                job_manager.transition(
                    session,
                    job.id,
                    JobStatus.INITIALIZING,
                    message="Validating external source reference locally.",
                    progress_percent=35.0,
                )
                job_manager.transition(
                    session,
                    job.id,
                    JobStatus.SEARCHING_REFERENCES,
                    message="Recording verified external source reference locally.",
                    progress_percent=75.0,
                )
                job_manager.transition(
                    session,
                    job.id,
                    JobStatus.COMPLETED,
                    message=f"Saved source candidate ({payload.provider}).",
                    progress_percent=100.0,
                    video_id=video_id,
                )
                audit_job_id = job.id

            dto, _ = repository.upsert_source_candidate(
                session,
                scan_job_id=audit_job_id,
                query_video_id=video_id,
                provider=payload.provider,
                source_url=canonical_url,
                title=payload.title,
                channel_or_author=payload.channel_or_author,
                published_at=payload.published_at,
                evidence_notes=payload.evidence_notes,
            )
        return _ok(request, "discovery.candidates.save", dto)

    @router.post("/videos/{video_id}/source-candidates/url")
    def inspect_reference_url_route(
        request: Request, video_id: str, payload: InspectReferenceUrlRequest
    ) -> Any:
        _, corr_id = _request_ids(request)
        with session_factory() as session:
            if session.get(Video, video_id) is None:
                return _fail(
                    request,
                    "discovery.url.inspect",
                    status_code=404,
                    code="VIDEO_NOT_FOUND",
                    message="Requested video record does not exist.",
                )
            settings, _ = repository.get_settings(session)
            online_enabled = bool(settings.get("privacy.online_discovery_enabled", False))
            youtube_enabled = bool(settings.get("discovery.youtube_api_enabled", False))

        if payload.fetch_metadata and not online_enabled:
            return _fail(
                request,
                "discovery.url.inspect",
                status_code=403,
                code="ONLINE_DISCOVERY_DISABLED",
                message=(
                    "Online source discovery is disabled. Enable it in Settings → Storage & "
                    "Privacy or uncheck metadata lookup to attach this URL offline."
                ),
            )

        yt_key = (
            (request.headers.get(youtube_key_header) or "").strip()
            if (payload.fetch_metadata and youtube_enabled)
            else None
        )

        # Create audit job first (never storing any API key or credential)
        with session_factory() as session:
            job = job_manager.create_job(
                session,
                job_type=JobType.ANALYZE_VIDEO,
                profile=ProcessingProfile.BALANCED,
                correlation_id=corr_id,
                video_id=video_id,
                config={
                    "task": "online_discovery",
                    "provider": "url_inspect",
                    "query_video_id": video_id,
                    "fetch_metadata": payload.fetch_metadata,
                    "network_called": payload.fetch_metadata,
                },
                initial_message=(
                    "Checking user-provided reference URL via public oEmbed."
                    if payload.fetch_metadata
                    else "Attaching manual reference URL offline."
                ),
            )
            audit_job_id = job.id
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.INITIALIZING,
                message="Validating public HTTPS reference URL.",
                progress_percent=20.0,
            )
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.SEARCHING_REFERENCES,
                message=(
                    "Querying allowlisted public oEmbed metadata endpoint…"
                    if payload.fetch_metadata
                    else "Recording manual reference URL locally without external requests."
                ),
                progress_percent=60.0,
            )

        try:
            inspected = inspect_reference_url(
                discovery_http,
                raw_url=payload.url,
                fetch_metadata=payload.fetch_metadata,
                user_title=payload.title,
                user_author=payload.channel_or_author,
                youtube_api_key=yt_key,
            )
        except DiscoveryError as exc:
            with session_factory() as session:
                job_manager.transition(
                    session,
                    audit_job_id,
                    JobStatus.FAILED,
                    message=exc.message,
                    level=EventLevel.ERROR,
                    error_code=exc.code,
                    error_message=exc.message,
                    recoverable=exc.retryable,
                )
            return _fail(
                request,
                "discovery.url.inspect",
                status_code=exc.status_code,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )

        with session_factory() as session:
            cand_dto, deduplicated = repository.upsert_source_candidate(
                session,
                scan_job_id=audit_job_id,
                query_video_id=video_id,
                provider=inspected.provider,
                source_url=inspected.source_url,
                title=inspected.title,
                channel_or_author=inspected.channel_or_author,
                published_at=inspected.published_at,
                evidence_notes=payload.evidence_notes,
            )
            job_row = session.get(ScanJob, audit_job_id)
            if job_row is not None:
                job_row.config_json = json.dumps(
                    {
                        "task": "online_discovery",
                        "provider": inspected.provider,
                        "query_video_id": video_id,
                        "network_called": inspected.metadata_fetched,
                    }
                )
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.COMPLETED,
                message=(
                    f"Fetched public metadata ({inspected.provider}) and saved source candidate."
                    if inspected.metadata_fetched
                    else "Attached manual reference URL locally."
                ),
                progress_percent=100.0,
                video_id=video_id,
                details={
                    "provider": inspected.provider,
                    "metadata_fetched": inspected.metadata_fetched,
                    "candidate_id": cand_dto.id,
                },
            )

        return _ok(
            request,
            "discovery.url.inspect",
            InspectReferenceUrlData(
                candidate=cand_dto,
                metadata_fetched=inspected.metadata_fetched,
                metadata_note=inspected.metadata_note,
                deduplicated=deduplicated,
            ),
        )

    @router.patch("/source-candidates/{candidate_id}")
    def update_source_candidate_route(
        request: Request, candidate_id: str, payload: UpdateSourceCandidateRequest
    ) -> Any:
        fields_set = payload.model_fields_set
        with session_factory() as session:
            updated: SourceCandidateDTO | None = repository.update_source_candidate(
                session,
                candidate_id,
                verification_status=payload.verification_status,
                evidence_notes=payload.evidence_notes,
                update_notes="evidence_notes" in fields_set,
            )
        if updated is None:
            return _fail(
                request,
                "discovery.candidates.update",
                status_code=404,
                code="SOURCE_CANDIDATE_NOT_FOUND",
                message="Requested source candidate does not exist.",
            )
        return _ok(request, "discovery.candidates.update", updated)

    @router.delete("/source-candidates/{candidate_id}")
    def delete_source_candidate_route(request: Request, candidate_id: str) -> Any:
        with session_factory() as session:
            deleted = repository.delete_source_candidate(session, candidate_id)
        if not deleted:
            return _fail(
                request,
                "discovery.candidates.delete",
                status_code=404,
                code="SOURCE_CANDIDATE_NOT_FOUND",
                message="Requested source candidate does not exist.",
            )
        return _ok(
            request,
            "discovery.candidates.delete",
            DeleteSourceCandidateData(deleted_candidate_id=candidate_id),
        )

    @router.post("/discovery/youtube/search")
    def search_youtube_discovery_route(
        request: Request, payload: YouTubeSearchRequest
    ) -> Any:
        _, corr_id = _request_ids(request)
        with session_factory() as session:
            settings, _ = repository.get_settings(session)
            online_enabled = bool(settings.get("privacy.online_discovery_enabled", False))
            youtube_enabled = bool(settings.get("discovery.youtube_api_enabled", False))
            video_exists = session.get(Video, payload.video_id) is not None

        if not online_enabled:
            return _fail(
                request,
                "discovery.youtube.search",
                status_code=403,
                code="ONLINE_DISCOVERY_DISABLED",
                message=(
                    "Online source discovery is disabled. Enable it in Settings → Storage & "
                    "Privacy before running external searches."
                ),
            )
        if not youtube_enabled:
            return _fail(
                request,
                "discovery.youtube.search",
                status_code=403,
                code="YOUTUBE_DISCOVERY_DISABLED",
                message=(
                    "YouTube Data API v3 search is disabled. Enable it in Settings → Storage & "
                    "Privacy."
                ),
            )
        if not video_exists:
            return _fail(
                request,
                "discovery.youtube.search",
                status_code=404,
                code="VIDEO_NOT_FOUND",
                message="Requested video record does not exist.",
            )

        api_key = (request.headers.get(youtube_key_header) or "").strip()
        if not api_key:
            return _fail(
                request,
                "discovery.youtube.search",
                status_code=400,
                code="API_KEY_NOT_CONFIGURED",
                message=(
                    "No YouTube Data API v3 key is configured in OS Keychain. Add your key in "
                    "Settings → Storage & Privacy."
                ),
            )

        with session_factory() as session:
            job = job_manager.create_job(
                session,
                job_type=JobType.ANALYZE_VIDEO,
                profile=ProcessingProfile.BALANCED,
                correlation_id=corr_id,
                video_id=payload.video_id,
                config={
                    "task": "online_discovery",
                    "provider": "youtube_data_api",
                    "query_video_id": payload.video_id,
                    "query": payload.query.strip()[:256],
                    "max_results": payload.max_results,
                    "network_called": True,
                },
                initial_message="Running explicit public YouTube Data API v3 metadata search.",
            )
            audit_job_id = job.id
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.INITIALIZING,
                message="Validating YouTube metadata search request.",
                progress_percent=20.0,
            )
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.SEARCHING_REFERENCES,
                message="Querying public YouTube Data API v3 search.list…",
                progress_percent=65.0,
            )

        try:
            hits = search_youtube_metadata(
                discovery_http,
                api_key=api_key,
                query=payload.query,
                max_results=payload.max_results,
                published_before=payload.published_before,
                published_after=payload.published_after,
            )
        except DiscoveryError as exc:
            with session_factory() as session:
                job_manager.transition(
                    session,
                    audit_job_id,
                    JobStatus.FAILED,
                    message=exc.message,
                    level=EventLevel.ERROR,
                    error_code=exc.code,
                    error_message=exc.message,
                    recoverable=exc.retryable,
                )
            return _fail(
                request,
                "discovery.youtube.search",
                status_code=exc.status_code,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )

        with session_factory() as session:
            existing_urls = {
                c.source_url for c in repository.list_source_candidates(session, payload.video_id)
            }
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.COMPLETED,
                message=(
                    f"YouTube public metadata search returned {len(hits)} "
                    f"{'candidate' if len(hits) == 1 else 'candidates'}."
                ),
                progress_percent=100.0,
                video_id=payload.video_id,
                details={
                    "provider": "youtube_data_api",
                    "result_count": len(hits),
                    "quota_units_estimated": YOUTUBE_SEARCH_QUOTA_UNITS,
                },
            )

        return _ok(
            request,
            "discovery.youtube.search",
            YouTubeSearchData(
                scan_job_id=audit_job_id,
                query=payload.query.strip(),
                quota_units_estimated=YOUTUBE_SEARCH_QUOTA_UNITS,
                items=[
                    DiscoverySearchHitDTO(
                        provider=h.provider,
                        source_url=h.source_url,
                        title=h.title,
                        channel_or_author=h.channel_or_author,
                        published_at=h.published_at,
                        score=h.score,
                        summary=h.summary,
                        already_saved=h.source_url in existing_urls,
                    )
                    for h in hits
                ],
                limitations=[
                    "Searches public YouTube Data API v3 text metadata only (~100 quota units per "
                    "request). Kakapo VG never accesses YouTube Content ID or private rights data.",
                    "Video files and extracted frames were NOT uploaded during this search.",
                ],
            ),
        )

    @router.post("/discovery/acoustid/lookup")
    def lookup_acoustid_discovery_route(
        request: Request, payload: AcoustIdLookupRequest
    ) -> Any:
        _, corr_id = _request_ids(request)
        with session_factory() as session:
            settings, _ = repository.get_settings(session)
            online_enabled = bool(settings.get("privacy.online_discovery_enabled", False))
            acoustid_enabled = bool(settings.get("discovery.acoustid_enabled", False))
            raw_threads = settings.get("processing.max_cpu_threads")
            max_threads = int(raw_threads) if isinstance(raw_threads, (int, float)) else None
            video_dto = repository.get_video(session, payload.video_id)
            cached_fp_id, cached_dur, cached_encoded = (
                repository.get_cached_encoded_audio_fingerprint(session, payload.video_id)
                if video_dto is not None
                else (None, None, None)
            )

        if not online_enabled:
            return _fail(
                request,
                "discovery.acoustid.lookup",
                status_code=403,
                code="ONLINE_DISCOVERY_DISABLED",
                message=(
                    "Online source discovery is disabled. Enable it in Settings → Storage & "
                    "Privacy before running AcoustID lookups."
                ),
            )
        if not acoustid_enabled:
            return _fail(
                request,
                "discovery.acoustid.lookup",
                status_code=403,
                code="ACOUSTID_DISCOVERY_DISABLED",
                message=(
                    "Optional AcoustID lookup is disabled. Enable it in Settings → Storage & "
                    "Privacy (note: free public tier is for non-commercial use only)."
                ),
            )
        if video_dto is None:
            return _fail(
                request,
                "discovery.acoustid.lookup",
                status_code=404,
                code="VIDEO_NOT_FOUND",
                message="Requested video record does not exist.",
            )
        if not video_dto.metadata or not video_dto.metadata.has_audio:
            return _fail(
                request,
                "discovery.acoustid.lookup",
                status_code=422,
                code="VIDEO_HAS_NO_AUDIO",
                message="This video contains no audio stream to look up on AcoustID.",
            )

        api_key = (request.headers.get(acoustid_key_header) or "").strip()
        if not api_key:
            return _fail(
                request,
                "discovery.acoustid.lookup",
                status_code=400,
                code="API_KEY_NOT_CONFIGURED",
                message=(
                    "No AcoustID API key is configured in OS Keychain. Add your key in "
                    "Settings → Storage & Privacy."
                ),
            )

        duration_sec = float(
            cached_dur or video_dto.metadata.duration_seconds or 0.0
        )
        encoded_fp = cached_encoded

        if not encoded_fp:
            if not resolve_fpcalc_binary(config.fpcalc_bin):
                return _fail(
                    request,
                    "discovery.acoustid.lookup",
                    status_code=422,
                    code="FPCALC_REQUIRED_FOR_ACOUSTID",
                    message=(
                        "AcoustID lookup requires the local Chromaprint fpcalc binary. Offline "
                        "audio matching remains available via the built-in PCM chromagram engine."
                    ),
                )
            temp_dir: Path | None = None
            try:
                canonical_source = validate_import_video_path(video_dto.source_path)
                temp_dir = create_safe_job_temp_dir(
                    config.temp_dir, f"acoustid_{uuid.uuid4().hex[:12]}"
                )
                temp_wav = temp_dir / "acoustid_11025_mono.wav"
                stderr_log = temp_dir / "ffmpeg_acoustid.log"
                decoded_dur = extract_normalized_mono_wav(
                    canonical_source,
                    temp_wav,
                    stderr_log_path=stderr_log,
                    duration_seconds=video_dto.metadata.duration_seconds,
                    ffmpeg_bin=config.ffmpeg_bin,
                    max_cpu_threads=max_threads,
                )
                fp_dur, encoded_fp = compute_encoded_chromaprint_from_wav(
                    temp_wav, fpcalc_bin=config.fpcalc_bin
                )
                duration_sec = decoded_dur or fp_dur
                if cached_fp_id is not None:
                    with session_factory() as session:
                        repository.cache_encoded_audio_fingerprint(
                            session, cached_fp_id, encoded_fp
                        )
            except PathSecurityError as exc:
                return _fail(
                    request,
                    "discovery.acoustid.lookup",
                    status_code=404 if exc.code == "FILE_NOT_FOUND" else 400,
                    code=exc.code,
                    message=exc.message,
                )
            except AudioProcessingError as exc:
                return _fail(
                    request,
                    "discovery.acoustid.lookup",
                    status_code=422,
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                )
            finally:
                if temp_dir is not None:
                    cleanup_temp_dir(temp_dir, config.temp_dir)

        with session_factory() as session:
            job = job_manager.create_job(
                session,
                job_type=JobType.ANALYZE_VIDEO,
                profile=ProcessingProfile.BALANCED,
                correlation_id=corr_id,
                video_id=payload.video_id,
                config={
                    "task": "online_discovery",
                    "provider": "acoustid",
                    "query_video_id": payload.video_id,
                    "min_score": payload.min_score,
                    "network_called": True,
                },
                initial_message="Running explicit AcoustID v2 acoustic fingerprint lookup.",
            )
            audit_job_id = job.id
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.INITIALIZING,
                message="Prepared compressed Chromaprint fingerprint (no raw audio uploaded).",
                progress_percent=30.0,
            )
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.SEARCHING_REFERENCES,
                message="Querying AcoustID v2 public database…",
                progress_percent=70.0,
            )

        try:
            hits = lookup_acoustid_recording(
                discovery_http,
                api_key=api_key,
                duration_seconds=duration_sec,
                encoded_fingerprint=encoded_fp,
                min_score=payload.min_score,
            )
        except DiscoveryError as exc:
            with session_factory() as session:
                job_manager.transition(
                    session,
                    audit_job_id,
                    JobStatus.FAILED,
                    message=exc.message,
                    level=EventLevel.ERROR,
                    error_code=exc.code,
                    error_message=exc.message,
                    recoverable=exc.retryable,
                )
            return _fail(
                request,
                "discovery.acoustid.lookup",
                status_code=exc.status_code,
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
            )

        with session_factory() as session:
            existing_urls = {
                c.source_url for c in repository.list_source_candidates(session, payload.video_id)
            }
            job_manager.transition(
                session,
                audit_job_id,
                JobStatus.COMPLETED,
                message=(
                    f"AcoustID lookup returned {len(hits)} recording "
                    f"{'candidate' if len(hits) == 1 else 'candidates'}."
                ),
                progress_percent=100.0,
                video_id=payload.video_id,
                details={
                    "provider": "acoustid",
                    "result_count": len(hits),
                    "duration_seconds": round(duration_sec, 2),
                },
            )

        return _ok(
            request,
            "discovery.acoustid.lookup",
            AcoustIdLookupData(
                scan_job_id=audit_job_id,
                duration_seconds=round(duration_sec, 2),
                items=[
                    DiscoverySearchHitDTO(
                        provider=h.provider,
                        source_url=h.source_url,
                        title=h.title,
                        channel_or_author=h.channel_or_author,
                        published_at=h.published_at,
                        score=h.score,
                        summary=h.summary,
                        already_saved=h.source_url in existing_urls,
                    )
                    for h in hits
                ],
                limitations=[
                    "Only the compact Chromaprint acoustic fingerprint and clip duration were sent "
                    "to AcoustID v2 — no raw audio or video file was uploaded.",
                    "AcoustID public web service is free for non-commercial use only (commercial "
                    "use requires a license from AcoustID OÜ). Recording metadata does not prove "
                    "copyright ownership or licensing.",
                ],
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
        index_manager.close()
        if shutdown_callback is not None:
            threading.Timer(0.05, shutdown_callback).start()
        return _ok(
            request,
            "system.shutdown",
            ShutdownData(shutting_down=True, cancelled_jobs=cancelled),
        )

    return router
