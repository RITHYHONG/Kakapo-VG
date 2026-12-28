"""Allowlisted local IPC routes for Kakapo VG M1."""

from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine import __version__
from kakapo_vg_engine.config import EngineConfig, detect_hardware
from kakapo_vg_engine.contracts.schemas import (
    ApiEnvelope,
    ApiError,
    BackupData,
    DashboardStatsData,
    DeleteVideoData,
    DiagnosticsData,
    EventLevel,
    HealthData,
    JobListData,
    JobRecordDTO,
    JobStatus,
    JobType,
    ProcessingProfile,
    SettingsData,
    SettingsUpdateRequest,
    ShutdownData,
    VideoImportData,
    VideoImportRequest,
    VideoListData,
    VideoRecordDTO,
    VideoRole,
    utc_now_iso,
)
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.engine import backup_sqlite_database
from kakapo_vg_engine.db.models import ScanJob
from kakapo_vg_engine.jobs.lifecycle import JobManager
from kakapo_vg_engine.media.ffprobe import MediaValidationError, probe_video_file
from kakapo_vg_engine.media.hashing import OperationCancelledError, compute_file_sha256
from kakapo_vg_engine.security.auth import CORRELATION_ID_HEADER, REQUEST_ID_HEADER
from kakapo_vg_engine.security.paths import PathSecurityError, validate_import_video_path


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


def _execute_import_job(
    *,
    config: EngineConfig,
    session_factory: sessionmaker[Session],
    job_manager: JobManager,
    payload: VideoImportRequest,
    correlation_id: str,
    retry_of_job_id: str | None = None,
) -> tuple[VideoImportData | None, ApiError | None, int]:
    """Run the persisted M1 local video import & metadata extraction pipeline."""
    with session_factory() as session:
        job = job_manager.create_job(
            session,
            job_type=JobType.IMPORT_METADATA,
            profile=payload.profile,
            correlation_id=correlation_id,
            config={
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
            job_manager.transition(
                session,
                job_id,
                JobStatus.COMPLETED,
                message="Video metadata and SHA-256 checksum persisted locally.",
                progress_percent=100.0,
                video_id=video_dto.id,
                details={
                    "video_id": video_dto.id,
                    "video_codec": probed.video_codec,
                    "resolution": f"{probed.width}x{probed.height}",
                    "exact_duplicate_count": len(duplicate_ids),
                },
            )
            job_dto = repository.get_job_with_events(session, job_id)
            assert job_dto is not None

        return (
            VideoImportData(
                video=video_dto,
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
        job_manager.unregister_active_job(job_id)


def create_router(
    *,
    config: EngineConfig,
    session_factory: sessionmaker[Session],
    job_manager: JobManager,
    recovered_job_count: int,
    shutdown_callback: Any | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/v1")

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
        return _ok(
            request,
            "video.delete",
            DeleteVideoData(deleted_video_id=video_id, source_file_preserved=True),
        )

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
                profile=ProcessingProfile(original.profile),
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
        return _ok(request, "job.retry", result)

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
        if shutdown_callback is not None:
            threading.Timer(0.05, shutdown_callback).start()
        return _ok(
            request,
            "system.shutdown",
            ShutdownData(shutting_down=True, cancelled_jobs=cancelled),
        )

    return router
