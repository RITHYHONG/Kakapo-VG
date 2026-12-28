"""Bounded background job worker for offline M2 frame extraction and preview proxies."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.contracts.schemas import (
    TERMINAL_JOB_STATUSES,
    EventLevel,
    ExtractionMode,
    JobStatus,
    ProcessingProfile,
)
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.models import ScanJob, Video
from kakapo_vg_engine.jobs.lifecycle import JobManager
from kakapo_vg_engine.media.ffmpeg import (
    MediaProcessingError,
    extract_video_frames,
    generate_preview_proxy,
    generate_video_thumbnail,
)
from kakapo_vg_engine.media.hashing import OperationCancelledError
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    cleanup_temp_dir,
    create_safe_job_temp_dir,
    validate_import_video_path,
)


def _select_max_workers() -> int:
    """Clamp heavy video processing concurrency to 1 on <= 8 GB RAM systems."""
    total_ram_mb = int(psutil.virtual_memory().total // (1024 * 1024))
    return 2 if total_ram_mb >= 16384 else 1


class BackgroundJobWorker:
    """Thread-pool worker executing long-running local FFmpeg jobs with cooperative cancel."""

    def __init__(
        self,
        *,
        config: EngineConfig,
        session_factory: sessionmaker[Session],
        job_manager: JobManager,
        max_workers: int | None = None,
    ) -> None:
        self._config = config
        self._session_factory = session_factory
        self._job_manager = job_manager
        workers = max(1, max_workers if max_workers is not None else _select_max_workers())
        self._executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="kakapo-vg-worker",
        )
        self._shutdown_lock = threading.Lock()
        self._closed = False

    def enqueue_extract_frames(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_extract_frames_job, job_id)

    def enqueue_preview_proxy(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_preview_proxy_job, job_id)

    def shutdown(self, *, wait: bool = True) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._closed = True
        self._job_manager.cancel_all_active_jobs(reason="Engine shutdown requested.")
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def _load_runtime_settings(self) -> tuple[int | None, bool, float | None]:
        with self._session_factory() as session:
            settings, _ = repository.get_settings(session)
        raw_threads = settings.get("processing.max_cpu_threads")
        threads = int(raw_threads) if isinstance(raw_threads, (int, float)) else None
        auto_clean = bool(settings.get("storage.auto_clean_temp", True))
        raw_interval = settings.get("processing.frame_interval_seconds")
        interval = float(raw_interval) if isinstance(raw_interval, (int, float)) else None
        return threads, auto_clean, interval

    def _run_extract_frames_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        job_temp_dir: Path | None = None
        auto_clean = True
        cancelled = False

        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                profile = ProcessingProfile(job.profile)
                video_id = str(cfg.get("video_id") or job.video_id or "")
                mode = ExtractionMode(cfg.get("extraction_mode", ExtractionMode.ADAPTIVE.value))
                interval_override = cfg.get("interval_seconds")

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local workspace and verifying source video.",
                    progress_percent=5.0,
                )

            max_threads, auto_clean, default_interval = self._load_runtime_settings()
            effective_interval = (
                float(interval_override)
                if interval_override is not None
                else default_interval
            )

            with self._session_factory() as session:
                video = session.get(Video, video_id)
                if video is None:
                    raise MediaProcessingError(
                        "VIDEO_NOT_FOUND",
                        "Target video record no longer exists.",
                        retryable=False,
                    )
                source_path_str = video.source_path
                duration_sec = (
                    video.video_metadata.duration_seconds
                    if video.video_metadata is not None
                    else None
                )
                has_thumb = repository.get_video_asset(session, video_id, "thumbnail") is not None

            canonical_source = validate_import_video_path(source_path_str)
            job_temp_dir = create_safe_job_temp_dir(self._config.temp_dir, job_id)

            if cancel_flag.is_set():
                raise OperationCancelledError("Frame extraction cancelled before start.")

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.EXTRACTING_METADATA,
                    message=(
                        "Verifying media metadata and poster thumbnail."
                        if has_thumb
                        else "Generating poster thumbnail from source video."
                    ),
                    progress_percent=12.0,
                )

            if not has_thumb:
                try:
                    thumb = generate_video_thumbnail(
                        source_path=canonical_source,
                        video_id=video_id,
                        artifacts_dir=self._config.artifacts_dir,
                        temp_dir=job_temp_dir,
                        duration_seconds=duration_sec,
                        ffmpeg_bin=self._config.ffmpeg_bin,
                        max_cpu_threads=max_threads,
                    )
                    with self._session_factory() as session:
                        repository.upsert_video_asset(
                            session,
                            video_id=video_id,
                            asset_type="thumbnail",
                            asset=thumb,
                        )
                except MediaProcessingError:
                    # Thumbnail is non-fatal for frame extraction
                    pass

            if cancel_flag.is_set():
                raise OperationCancelledError("Frame extraction cancelled by user.")

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.EXTRACTING_FRAMES,
                    message=f"Extracting keyframes locally ({mode.value} mode).",
                    progress_percent=15.0,
                    details={"extraction_mode": mode.value, "profile": profile.value},
                )

            def _on_ffmpeg_progress(ffmpeg_pct: float) -> None:
                mapped = 15.0 + (ffmpeg_pct / 100.0) * 77.0
                with self._session_factory() as prog_session:
                    self._job_manager.update_progress(
                        prog_session,
                        job_id,
                        progress_percent=mapped,
                        message=f"Extracting keyframes locally ({int(ffmpeg_pct)}%)…",
                    )

            result = extract_video_frames(
                source_path=canonical_source,
                video_id=video_id,
                artifacts_dir=self._config.artifacts_dir,
                temp_dir=job_temp_dir,
                extraction_mode=mode,
                profile=profile,
                duration_seconds=duration_sec,
                interval_seconds=effective_interval,
                ffmpeg_bin=self._config.ffmpeg_bin,
                max_cpu_threads=max_threads,
                cancel_check=cancel_flag.is_set,
                progress_callback=_on_ffmpeg_progress,
            )

            if cancel_flag.is_set():
                raise OperationCancelledError("Frame extraction cancelled before persistence.")

            with self._session_factory() as session:
                persisted = repository.replace_extracted_frames(
                    session,
                    video_id=video_id,
                    frames=result.frames,
                )
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=(
                        f"Extracted {len(persisted)} keyframes offline "
                        f"({result.pruned_duplicate_count} near-duplicates pruned)."
                        if result.pruned_duplicate_count > 0
                        else f"Extracted {len(persisted)} keyframes offline."
                    ),
                    progress_percent=100.0,
                    video_id=video_id,
                    details={
                        "frame_count": len(persisted),
                        "raw_candidate_count": result.raw_candidate_count,
                        "pruned_duplicate_count": result.pruned_duplicate_count,
                        "extraction_mode": mode.value,
                        "effective_interval_seconds": result.effective_interval_seconds,
                        "interval_clamped": result.interval_clamped,
                    },
                )

        except OperationCancelledError as exc:
            cancelled = True
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=False,
                )
        except MediaProcessingError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                    details=exc.details,
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="FRAME_EXTRACTION_ERROR",
                    message="Unexpected error while extracting keyframes locally.",
                    recoverable=True,
                )
        finally:
            if job_temp_dir is not None and (auto_clean or cancelled):
                cleanup_temp_dir(job_temp_dir, self._config.temp_dir)
            self._job_manager.unregister_active_job(job_id)

    def _run_preview_proxy_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        job_temp_dir: Path | None = None
        auto_clean = True
        cancelled = False

        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                video_id = str(cfg.get("video_id") or job.video_id or "")

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local preview proxy generation.",
                    progress_percent=5.0,
                )

            max_threads, auto_clean, _ = self._load_runtime_settings()

            with self._session_factory() as session:
                video = session.get(Video, video_id)
                if video is None:
                    raise MediaProcessingError(
                        "VIDEO_NOT_FOUND",
                        "Target video record no longer exists.",
                        retryable=False,
                    )
                source_path_str = video.source_path
                meta = video.video_metadata
                duration_sec = meta.duration_seconds if meta else None
                vcodec = meta.video_codec if meta else None
                acodec = meta.audio_codec if meta else None
                has_audio = bool(meta.has_audio) if meta else False

            canonical_source = validate_import_video_path(source_path_str)
            job_temp_dir = create_safe_job_temp_dir(self._config.temp_dir, job_id)

            if cancel_flag.is_set():
                raise OperationCancelledError("Preview proxy generation cancelled by user.")

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.EXTRACTING_METADATA,
                    message="Generating local playable preview proxy…",
                    progress_percent=15.0,
                )

            def _on_proxy_progress(ffmpeg_pct: float) -> None:
                mapped = 15.0 + (ffmpeg_pct / 100.0) * 80.0
                with self._session_factory() as prog_session:
                    self._job_manager.update_progress(
                        prog_session,
                        job_id,
                        progress_percent=mapped,
                        message=f"Generating local preview proxy ({int(ffmpeg_pct)}%)…",
                    )

            asset = generate_preview_proxy(
                source_path=canonical_source,
                video_id=video_id,
                artifacts_dir=self._config.artifacts_dir,
                temp_dir=job_temp_dir,
                duration_seconds=duration_sec,
                source_video_codec=vcodec,
                source_audio_codec=acodec,
                has_audio=has_audio,
                ffmpeg_bin=self._config.ffmpeg_bin,
                max_cpu_threads=max_threads,
                cancel_check=cancel_flag.is_set,
                progress_callback=_on_proxy_progress,
            )

            with self._session_factory() as session:
                repository.upsert_video_asset(
                    session,
                    video_id=video_id,
                    asset_type="preview_proxy",
                    asset=asset,
                )
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message="Local preview proxy ready for playback.",
                    progress_percent=100.0,
                    video_id=video_id,
                    details={
                        "mime_type": asset.mime_type,
                        "file_size_bytes": asset.file_size_bytes,
                    },
                )

        except OperationCancelledError as exc:
            cancelled = True
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=False,
                )
        except MediaProcessingError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                    details=exc.details,
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="PREVIEW_PROXY_ERROR",
                    message="Unexpected error while generating local preview proxy.",
                    recoverable=True,
                )
        finally:
            if job_temp_dir is not None and (auto_clean or cancelled):
                cleanup_temp_dir(job_temp_dir, self._config.temp_dir)
            self._job_manager.unregister_active_job(job_id)

    def _fail_if_active(
        self,
        session: Session,
        job_id: str,
        *,
        code: str,
        message: str,
        recoverable: bool,
        details: dict[str, Any] | None = None,
    ) -> None:
        job = session.get(ScanJob, job_id)
        if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
            return
        self._job_manager.transition(
            session,
            job_id,
            JobStatus.FAILED,
            message=message,
            level=EventLevel.ERROR,
            error_code=code,
            error_message=message,
            recoverable=recoverable,
            details=details,
        )
