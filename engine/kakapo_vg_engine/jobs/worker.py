"""Bounded background job worker for offline M2–M3 media and scene processing."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine.audio.extractor import (
    AudioProcessingError,
    extract_normalized_mono_wav,
)
from kakapo_vg_engine.audio.fingerprint import (
    active_audio_algorithm,
    fingerprint_normalized_wav,
)
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.contracts.schemas import (
    TERMINAL_JOB_STATUSES,
    EventLevel,
    ExtractionMode,
    JobStatus,
    ProcessingProfile,
    ReportRecordDTO,
    SceneDetectorType,
    SceneSensitivity,
    VideoRole,
    utc_now_iso,
)
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.models import FrameEmbedding, ScanJob, Video
from kakapo_vg_engine.indexing.manager import IndexManagerError, VisualIndexManager
from kakapo_vg_engine.jobs.lifecycle import JobManager
from kakapo_vg_engine.matching.aggregator import run_multimodal_library_matching
from kakapo_vg_engine.media.ffmpeg import (
    MediaProcessingError,
    extract_scene_keyframes,
    extract_video_frames,
    generate_preview_proxy,
    generate_video_thumbnail,
)
from kakapo_vg_engine.media.hashing import OperationCancelledError
from kakapo_vg_engine.media.scene_detect import (
    detect_video_scenes,
    plan_scene_keyframe_timestamps,
)
from kakapo_vg_engine.reporting import (
    assess_video_risk,
    export_investigation_pdf,
    render_investigation_markdown,
)
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    cleanup_temp_dir,
    create_safe_job_temp_dir,
    resolve_confined_artifact_path,
    validate_import_video_path,
)
from kakapo_vg_engine.vision.embedder import EmbeddingError, OnnxVisualEmbedder
from kakapo_vg_engine.vision.model_manager import ModelManager
from kakapo_vg_engine.vision.perceptual import batch_compute_fingerprints


def _select_max_workers() -> int:
    """Clamp heavy video processing concurrency to 1 on <= 8 GB RAM systems."""
    total_ram_mb = int(psutil.virtual_memory().total // (1024 * 1024))
    return 2 if total_ram_mb >= 16384 else 1


class BackgroundJobWorker:
    """Thread-pool worker executing long-running local FFmpeg/PySceneDetect jobs."""

    def __init__(
        self,
        *,
        config: EngineConfig,
        session_factory: sessionmaker[Session],
        job_manager: JobManager,
        model_manager: ModelManager | None = None,
        embedder: OnnxVisualEmbedder | None = None,
        index_manager: VisualIndexManager | None = None,
        max_workers: int | None = None,
    ) -> None:
        self._config = config
        self._session_factory = session_factory
        self._job_manager = job_manager
        self._embedder = embedder or OnnxVisualEmbedder(
            models_dir=config.models_dir,
            artifacts_dir=config.artifacts_dir,
        )
        self._model_manager = model_manager or ModelManager(
            models_dir=config.models_dir,
            session_factory=session_factory,
            on_model_unloaded=self._embedder.unload,
        )
        self._index_manager = index_manager or VisualIndexManager(
            artifacts_dir=config.artifacts_dir,
            backup_dir=config.backup_dir,
            session_factory=session_factory,
        )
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

    def enqueue_detect_scenes(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_detect_scenes_job, job_id)

    def enqueue_preview_proxy(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_preview_proxy_job, job_id)

    def enqueue_embed_video(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_embed_video_job, job_id)

    def enqueue_index_reference(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_index_reference_job, job_id)

    def enqueue_rebuild_index(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_rebuild_index_job, job_id)

    def enqueue_analyze_video_audio(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_analyze_video_audio_job, job_id)

    def enqueue_match_video_segments(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_match_video_segments_job, job_id)

    def enqueue_generate_report(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_generate_report_job, job_id)

    def enqueue_batch_scan(self, job_id: str) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._executor.submit(self._run_batch_scan_job, job_id)

    def shutdown(self, *, wait: bool = True) -> None:
        with self._shutdown_lock:
            if self._closed:
                return
            self._closed = True
        self._job_manager.cancel_all_active_jobs(reason="Engine shutdown requested.")
        self._executor.shutdown(wait=wait, cancel_futures=True)
        self._embedder.unload()
        self._index_manager.close()

    def _load_runtime_settings(
        self,
    ) -> tuple[int | None, bool, float | None, SceneDetectorType, SceneSensitivity, float, str]:
        with self._session_factory() as session:
            settings, _ = repository.get_settings(session)
        raw_threads = settings.get("processing.max_cpu_threads")
        threads = int(raw_threads) if isinstance(raw_threads, (int, float)) else None
        auto_clean = bool(settings.get("storage.auto_clean_temp", True))
        raw_interval = settings.get("processing.frame_interval_seconds")
        interval = float(raw_interval) if isinstance(raw_interval, (int, float)) else None
        detector = SceneDetectorType(
            str(settings.get("processing.scene_detector", SceneDetectorType.ADAPTIVE.value))
        )
        sensitivity = SceneSensitivity(
            str(settings.get("processing.scene_sensitivity", SceneSensitivity.DEFAULT.value))
        )
        raw_min_scene = settings.get("processing.min_scene_len_seconds", 0.6)
        min_scene_sec = (
            float(raw_min_scene) if isinstance(raw_min_scene, (int, float)) else 0.6
        )
        hardware_accel = str(settings.get("processing.hardware_acceleration", "auto"))
        return threads, auto_clean, interval, detector, sensitivity, min_scene_sec, hardware_accel

    def _run_visual_analysis_stage(
        self,
        *,
        job_id: str,
        video_id: str,
        profile: ProcessingProfile,
        max_threads: int | None,
        hardware_acceleration: str,
        cancel_flag: threading.Event,
        base_progress: float = 84.0,
        recompute_fingerprints: bool = False,
        preferred_model_version_id: str | None = None,
        require_model: bool = False,
        already_in_embedding_state: bool = False,
    ) -> dict[str, Any]:
        """Compute offline perceptual fingerprints and optional ONNX visual embeddings."""
        with self._session_factory() as session:
            frame_pairs = repository.list_video_frames_with_fingerprints(session, video_id)
            if not frame_pairs:
                raise EmbeddingError(
                    "NO_FRAMES_AVAILABLE",
                    "Extract keyframes before running visual fingerprinting or embeddings.",
                    retryable=False,
                )

            all_frame_paths: list[tuple[str, Path]] = []
            missing_fp_paths: list[tuple[str, Path]] = []
            for frame, existing_fp in frame_pairs:
                resolved = resolve_confined_artifact_path(
                    self._config.artifacts_dir, frame.relative_path, must_exist=True
                )
                all_frame_paths.append((frame.id, resolved))
                if recompute_fingerprints or existing_fp is None:
                    missing_fp_paths.append((frame.id, resolved))

        if missing_fp_paths:
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=base_progress,
                    message=f"Computing perceptual hashes for {len(missing_fp_paths)} frames…",
                )

            def _on_fp_progress(fp_pct: float) -> None:
                mapped = base_progress + (fp_pct / 100.0) * 4.0
                with self._session_factory() as prog_session:
                    self._job_manager.update_progress(
                        prog_session,
                        job_id,
                        progress_percent=mapped,
                        message=f"Computing perceptual hashes ({int(fp_pct)}%)…",
                    )

            computed_fps = batch_compute_fingerprints(
                missing_fp_paths,
                cancel_check=cancel_flag.is_set,
                progress_callback=_on_fp_progress,
            )
            if cancel_flag.is_set():
                raise OperationCancelledError("Perceptual fingerprinting cancelled by user.")
            with self._session_factory() as session:
                repository.upsert_frame_fingerprints(session, computed_fps)

        fingerprint_count = len(all_frame_paths)

        with self._session_factory() as session:
            resolved_model = self._model_manager.resolve_active_installed_model(
                session, preferred_version_id=preferred_model_version_id
            )
            if resolved_model is None:
                if require_model:
                    raise EmbeddingError(
                        "MODEL_NOT_INSTALLED",
                        "Requested local visual model is not installed.",
                        retryable=False,
                    )
                return {
                    "fingerprint_count": fingerprint_count,
                    "embedding_count": 0,
                    "embeddings_skipped_reason": "no_model_installed",
                }
            ver, reg, onnx_path, preprocess_profile = resolved_model
            model_version_id = ver.id
            model_key = reg.model_key
            model_format = ver.format
            expected_sha256 = ver.expected_sha256

        emb_start = min(90.0, base_progress + 4.0)
        if not already_in_embedding_state:
            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.GENERATING_EMBEDDINGS,
                    message=f"Generating visual embeddings locally ({model_key} · {model_format})…",
                    progress_percent=emb_start,
                    details={
                        "model_version_id": model_version_id,
                        "model_key": model_key,
                        "model_format": model_format,
                    },
                )
        else:
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=emb_start,
                    message=f"Generating visual embeddings locally ({model_key} · {model_format})…",
                )

        def _on_emb_progress(emb_pct: float) -> None:
            mapped = emb_start + (emb_pct / 100.0) * (99.0 - emb_start)
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=mapped,
                    message=f"Generating visual embeddings ({int(emb_pct)}%)…",
                )

        emb_result = self._embedder.embed_video_frames(
            video_id=video_id,
            frame_entries=all_frame_paths,
            model_version_id=model_version_id,
            onnx_path=onnx_path,
            expected_sha256=expected_sha256,
            preprocess_profile=preprocess_profile,
            profile=profile,
            hardware_acceleration=hardware_acceleration,
            max_cpu_threads=max_threads,
            cancel_check=cancel_flag.is_set,
            progress_callback=_on_emb_progress,
        )

        if cancel_flag.is_set():
            raise OperationCancelledError(
                "Visual embedding generation cancelled before persistence."
            )

        with self._session_factory() as session:
            persisted_count = repository.replace_video_embeddings(
                session,
                video_id=video_id,
                model_version_id=model_version_id,
                embeddings=emb_result.embeddings,
            )
            indexed_in_library = False
            index_version_id: str | None = None
            total_index_entries = 0
            video_row = session.get(Video, video_id)
            if video_row is not None and video_row.role == VideoRole.REFERENCE.value:
                idx_res = self._index_manager.index_reference_video(
                    session,
                    video_id=video_id,
                    model_version_id=model_version_id,
                    force=True,
                )
                indexed_in_library = True
                index_version_id = idx_res.index_version_id
                total_index_entries = idx_res.total_index_entries

        return {
            "fingerprint_count": fingerprint_count,
            "embedding_count": persisted_count,
            "embedding_model_version_id": model_version_id,
            "embedding_model_key": model_key,
            "embedding_model_format": model_format,
            "embedding_dim": emb_result.embedding_dim,
            "active_provider": emb_result.active_provider,
            "indexed_in_library": indexed_in_library,
            "index_version_id": index_version_id,
            "total_index_entries": total_index_entries,
        }

    def _run_audio_analysis_stage(
        self,
        *,
        job_id: str,
        video_id: str,
        canonical_source: Path,
        job_temp_dir: Path,
        duration_sec: float | None,
        max_threads: int | None,
        cancel_flag: threading.Event,
        base_progress: float = 92.0,
        force: bool = False,
        strict: bool = False,
        already_in_audio_state: bool = False,
    ) -> dict[str, Any]:
        """Extract ephemeral 11,025 Hz mono PCM audio and persist local audio fingerprint."""
        active_algo, _ = active_audio_algorithm(self._config.fpcalc_bin)
        with self._session_factory() as session:
            video = session.get(Video, video_id)
            if video is None:
                if strict:
                    raise AudioProcessingError(
                        "VIDEO_NOT_FOUND",
                        "Target video record no longer exists.",
                        retryable=False,
                    )
                return {"audio_fingerprinted": False, "audio_skipped_reason": "video_not_found"}

            meta = video.video_metadata
            has_audio = bool(meta.has_audio) if meta is not None else False
            video_sha = video.sha256_checksum
            if not has_audio:
                if strict:
                    raise AudioProcessingError(
                        "NO_AUDIO_STREAM",
                        "This video does not contain an audio stream.",
                        retryable=False,
                    )
                return {"audio_fingerprinted": False, "audio_skipped_reason": "no_audio_stream"}

            if not force:
                existing = repository.get_video_audio_fingerprint(
                    session, video_id, preferred_algorithm=active_algo
                )
                if (
                    existing is not None
                    and existing[0].sha256_checksum == video_sha
                    and existing[1].algorithm == active_algo
                    and existing[1].subfingerprint_count > 0
                ):
                    return {
                        "audio_fingerprinted": True,
                        "audio_reused": True,
                        "audio_asset_id": existing[0].id,
                        "audio_algorithm": existing[1].algorithm,
                        "audio_subfingerprint_count": existing[1].subfingerprint_count,
                    }

        if not already_in_audio_state:
            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.ANALYZING_AUDIO,
                    message=f"Extracting and fingerprinting audio locally ({active_algo})…",
                    progress_percent=base_progress,
                    details={"audio_algorithm": active_algo},
                )
        else:
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=base_progress,
                    message=f"Extracting and fingerprinting audio locally ({active_algo})…",
                )

        temp_wav = job_temp_dir / "audio_11025_mono.wav"
        stderr_log = job_temp_dir / "ffmpeg_audio_extract.log"

        def _on_audio_extract_progress(pct: float) -> None:
            mapped = base_progress + (pct / 100.0) * min(5.0, max(1.0, 97.0 - base_progress))
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=mapped,
                    message=f"Normalizing mono audio ({int(pct)}%)…",
                )

        try:
            decoded_dur = extract_normalized_mono_wav(
                canonical_source,
                temp_wav,
                stderr_log_path=stderr_log,
                duration_seconds=duration_sec,
                ffmpeg_bin=self._config.ffmpeg_bin,
                max_cpu_threads=max_threads,
                cancel_check=cancel_flag.is_set,
                progress_callback=_on_audio_extract_progress,
            )

            if cancel_flag.is_set():
                raise OperationCancelledError("Audio fingerprinting cancelled by user.")

            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=min(98.0, base_progress + 5.0),
                    message=f"Computing acoustic sub-fingerprints ({active_algo})…",
                )

            computed = fingerprint_normalized_wav(
                temp_wav,
                fpcalc_bin=self._config.fpcalc_bin,
                cancel_check=cancel_flag.is_set,
            )

            if cancel_flag.is_set():
                raise OperationCancelledError("Audio fingerprinting cancelled before persistence.")

            with self._session_factory() as session:
                asset_dto = repository.upsert_video_audio_fingerprint(
                    session,
                    video_id=video_id,
                    duration_seconds=decoded_dur,
                    sha256_checksum=video_sha,
                    fingerprint=computed,
                )
                repository.sync_audio_index_version(session, active_algorithm=computed.algorithm)

            return {
                "audio_fingerprinted": True,
                "audio_reused": False,
                "audio_asset_id": asset_dto.id,
                "audio_algorithm": computed.algorithm,
                "audio_subfingerprint_count": computed.subfingerprint_count,
                "audio_duration_seconds": computed.duration_seconds,
            }
        except AudioProcessingError as exc:
            if not strict and exc.code in {
                "AUDIO_TOO_SHORT",
                "NO_AUDIO_SAMPLES",
                "NO_AUDIO_STREAM",
            }:
                return {
                    "audio_fingerprinted": False,
                    "audio_skipped_reason": exc.code,
                }
            raise
        finally:
            if temp_wav.exists():
                temp_wav.unlink(missing_ok=True)

    def _ensure_poster_thumbnail(
        self,
        *,
        video_id: str,
        canonical_source: Path,
        duration_sec: float | None,
        job_temp_dir: Path,
        max_threads: int | None,
    ) -> None:
        with self._session_factory() as session:
            has_thumb = repository.get_video_asset(session, video_id, "thumbnail") is not None
        if has_thumb:
            return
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
            pass

    def _run_scene_pipeline(
        self,
        *,
        job_id: str,
        video_id: str,
        canonical_source: Path,
        job_temp_dir: Path,
        duration_sec: float | None,
        fps_hint: float | None,
        profile: ProcessingProfile,
        detector: SceneDetectorType,
        sensitivity: SceneSensitivity,
        min_scene_sec: float,
        max_threads: int | None,
        hardware_acceleration: str,
        extract_keyframes: bool,
        cancel_flag: threading.Event,
    ) -> None:
        scene_pct_end = 60.0 if extract_keyframes else 95.0

        with self._session_factory() as session:
            self._job_manager.transition(
                session,
                job_id,
                JobStatus.DETECTING_SCENES,
                message=(
                    f"Detecting shot boundaries locally ({detector.value}, {sensitivity.value})."
                ),
                progress_percent=15.0,
                details={
                    "detector": detector.value,
                    "sensitivity": sensitivity.value,
                    "min_scene_len_seconds": min_scene_sec,
                    "profile": profile.value,
                },
            )

        def _on_scene_progress(scene_pct: float) -> None:
            mapped = 15.0 + (scene_pct / 100.0) * (scene_pct_end - 15.0)
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=mapped,
                    message=f"Detecting shot boundaries ({int(scene_pct)}%)…",
                )

        scene_result = detect_video_scenes(
            source_path=canonical_source,
            detector=detector,
            sensitivity=sensitivity,
            min_scene_len_seconds=min_scene_sec,
            profile=profile,
            duration_seconds=duration_sec,
            fps_hint=fps_hint,
            cancel_check=cancel_flag.is_set,
            progress_callback=_on_scene_progress,
        )

        if cancel_flag.is_set():
            raise OperationCancelledError("Scene detection cancelled before persistence.")

        with self._session_factory() as session:
            persisted_scene_rows = repository.replace_scenes(
                session,
                video_id=video_id,
                scenes=scene_result.scenes,
            )
            persisted_tuples = [
                (row.id, row.scene_index, row.start_time_sec, row.end_time_sec)
                for row in persisted_scene_rows
            ]

        if not extract_keyframes:
            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=(
                        f"Detected {len(persisted_tuples)} "
                        f"{'scene' if len(persisted_tuples) == 1 else 'scenes'} offline "
                        f"with {scene_result.detector_name}."
                    ),
                    progress_percent=100.0,
                    video_id=video_id,
                    details={
                        "scene_count": len(persisted_tuples),
                        "detector_name": scene_result.detector_name,
                        "detector_params": scene_result.detector_params,
                        "total_frames_analyzed": scene_result.total_frames_analyzed,
                    },
                )
            return

        with self._session_factory() as session:
            self._job_manager.transition(
                session,
                job_id,
                JobStatus.EXTRACTING_FRAMES,
                message=(
                    f"Extracting representative keyframes across {len(persisted_tuples)} "
                    f"{'scene' if len(persisted_tuples) == 1 else 'scenes'}…"
                ),
                progress_percent=62.0,
                details={
                    "scene_count": len(persisted_tuples),
                    "detector_name": scene_result.detector_name,
                    "extraction_mode": ExtractionMode.SCENE.value,
                },
            )

        planned = plan_scene_keyframe_timestamps(
            persisted_scenes=persisted_tuples,
            profile=profile,
            duration_seconds=duration_sec or scene_result.duration_seconds,
        )

        def _on_frame_progress(frame_pct: float) -> None:
            mapped = 62.0 + (frame_pct / 100.0) * 22.0
            with self._session_factory() as prog_session:
                self._job_manager.update_progress(
                    prog_session,
                    job_id,
                    progress_percent=mapped,
                    message=f"Extracting scene keyframes ({int(frame_pct)}%)…",
                )

        frame_result = extract_scene_keyframes(
            source_path=canonical_source,
            video_id=video_id,
            artifacts_dir=self._config.artifacts_dir,
            temp_dir=job_temp_dir,
            planned_frames=[(p.scene_id, p.timestamp_sec) for p in planned],
            profile=profile,
            ffmpeg_bin=self._config.ffmpeg_bin,
            max_cpu_threads=max_threads,
            cancel_check=cancel_flag.is_set,
            progress_callback=_on_frame_progress,
        )

        if cancel_flag.is_set():
            raise OperationCancelledError("Scene keyframe extraction cancelled before persistence.")

        with self._session_factory() as session:
            persisted_frames = repository.replace_extracted_frames(
                session,
                video_id=video_id,
                frames=frame_result.frames,
            )

        visual_details = self._run_visual_analysis_stage(
            job_id=job_id,
            video_id=video_id,
            profile=profile,
            max_threads=max_threads,
            hardware_acceleration=hardware_acceleration,
            cancel_flag=cancel_flag,
            base_progress=82.0,
        )

        audio_details = self._run_audio_analysis_stage(
            job_id=job_id,
            video_id=video_id,
            canonical_source=canonical_source,
            job_temp_dir=job_temp_dir,
            duration_sec=duration_sec,
            max_threads=max_threads,
            cancel_flag=cancel_flag,
            base_progress=92.0,
            force=False,
            strict=False,
        )

        emb_count = int(visual_details.get("embedding_count", 0))
        audio_ok = bool(audio_details.get("audio_fingerprinted", False))
        summary_suffix = (
            f" and generated {emb_count} AI visual embeddings"
            if emb_count > 0
            else " with perceptual hashes"
        )
        if audio_ok:
            summary_suffix += " + audio fingerprint"

        with self._session_factory() as session:
            self._job_manager.transition(
                session,
                job_id,
                JobStatus.COMPLETED,
                message=(
                    f"Detected {len(persisted_tuples)} "
                    f"{'scene' if len(persisted_tuples) == 1 else 'scenes'}, extracted "
                    f"{len(persisted_frames)} keyframes{summary_suffix} offline."
                ),
                progress_percent=100.0,
                video_id=video_id,
                details={
                    "scene_count": len(persisted_tuples),
                    "detector_name": scene_result.detector_name,
                    "detector_params": scene_result.detector_params,
                    "total_frames_analyzed": scene_result.total_frames_analyzed,
                    "frame_count": len(persisted_frames),
                    "raw_candidate_count": frame_result.raw_candidate_count,
                    "pruned_duplicate_count": frame_result.pruned_duplicate_count,
                    "extraction_mode": ExtractionMode.SCENE.value,
                    **visual_details,
                    **audio_details,
                },
            )

    def _run_detect_scenes_job(self, job_id: str) -> None:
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
                extract_keyframes = bool(cfg.get("extract_keyframes", True))

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local workspace and verifying source video.",
                    progress_percent=5.0,
                )

            (
                max_threads,
                auto_clean,
                _,
                default_detector,
                default_sensitivity,
                default_min_scene,
                hardware_accel,
            ) = self._load_runtime_settings()

            detector = (
                SceneDetectorType(cfg["detector"]) if cfg.get("detector") else default_detector
            )
            sensitivity = (
                SceneSensitivity(cfg["sensitivity"])
                if cfg.get("sensitivity")
                else default_sensitivity
            )
            min_scene_sec = (
                float(cfg["min_scene_len_seconds"])
                if cfg.get("min_scene_len_seconds") is not None
                else default_min_scene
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
                meta = video.video_metadata
                duration_sec = meta.duration_seconds if meta else None
                fps_hint = meta.fps if meta else None

            canonical_source = validate_import_video_path(source_path_str)
            job_temp_dir = create_safe_job_temp_dir(self._config.temp_dir, job_id)

            if cancel_flag.is_set():
                raise OperationCancelledError("Scene detection cancelled before start.")

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.EXTRACTING_METADATA,
                    message="Verifying media metadata and poster thumbnail.",
                    progress_percent=10.0,
                )

            self._ensure_poster_thumbnail(
                video_id=video_id,
                canonical_source=canonical_source,
                duration_sec=duration_sec,
                job_temp_dir=job_temp_dir,
                max_threads=max_threads,
            )

            self._run_scene_pipeline(
                job_id=job_id,
                video_id=video_id,
                canonical_source=canonical_source,
                job_temp_dir=job_temp_dir,
                duration_sec=duration_sec,
                fps_hint=fps_hint,
                profile=profile,
                detector=detector,
                sensitivity=sensitivity,
                min_scene_sec=min_scene_sec,
                max_threads=max_threads,
                hardware_acceleration=hardware_accel,
                extract_keyframes=extract_keyframes,
                cancel_flag=cancel_flag,
            )

        except OperationCancelledError as exc:
            cancelled = True
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session, job_id, code=exc.code, message=exc.message, recoverable=False
                )
        except EmbeddingError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except IndexManagerError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except (MediaProcessingError, AudioProcessingError) as exc:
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
                    code="SCENE_DETECTION_ERROR",
                    message="Unexpected error while detecting video scenes locally.",
                    recoverable=True,
                )
        finally:
            if job_temp_dir is not None and (auto_clean or cancelled):
                cleanup_temp_dir(job_temp_dir, self._config.temp_dir)
            self._job_manager.unregister_active_job(job_id)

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
                mode = ExtractionMode(cfg.get("extraction_mode", ExtractionMode.SCENE.value))
                interval_override = cfg.get("interval_seconds")

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local workspace and verifying source video.",
                    progress_percent=5.0,
                )

            (
                max_threads,
                auto_clean,
                default_interval,
                default_detector,
                default_sensitivity,
                default_min_scene,
                hardware_accel,
            ) = self._load_runtime_settings()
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
                meta = video.video_metadata
                duration_sec = meta.duration_seconds if meta else None
                fps_hint = meta.fps if meta else None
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

            self._ensure_poster_thumbnail(
                video_id=video_id,
                canonical_source=canonical_source,
                duration_sec=duration_sec,
                job_temp_dir=job_temp_dir,
                max_threads=max_threads,
            )

            if cancel_flag.is_set():
                raise OperationCancelledError("Frame extraction cancelled by user.")

            if mode == ExtractionMode.SCENE:
                detector = (
                    SceneDetectorType(cfg["detector"]) if cfg.get("detector") else default_detector
                )
                sensitivity = (
                    SceneSensitivity(cfg["sensitivity"])
                    if cfg.get("sensitivity")
                    else default_sensitivity
                )
                min_scene_sec = (
                    float(cfg["min_scene_len_seconds"])
                    if cfg.get("min_scene_len_seconds") is not None
                    else default_min_scene
                )
                self._run_scene_pipeline(
                    job_id=job_id,
                    video_id=video_id,
                    canonical_source=canonical_source,
                    job_temp_dir=job_temp_dir,
                    duration_sec=duration_sec,
                    fps_hint=fps_hint,
                    profile=profile,
                    detector=detector,
                    sensitivity=sensitivity,
                    min_scene_sec=min_scene_sec,
                    max_threads=max_threads,
                    hardware_acceleration=hardware_accel,
                    extract_keyframes=True,
                    cancel_flag=cancel_flag,
                )
                return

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
                mapped = 15.0 + (ffmpeg_pct / 100.0) * 65.0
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

            visual_details = self._run_visual_analysis_stage(
                job_id=job_id,
                video_id=video_id,
                profile=profile,
                max_threads=max_threads,
                hardware_acceleration=hardware_accel,
                cancel_flag=cancel_flag,
                base_progress=80.0,
            )

            audio_details = self._run_audio_analysis_stage(
                job_id=job_id,
                video_id=video_id,
                canonical_source=canonical_source,
                job_temp_dir=job_temp_dir,
                duration_sec=duration_sec,
                max_threads=max_threads,
                cancel_flag=cancel_flag,
                base_progress=92.0,
                force=False,
                strict=False,
            )

            emb_count = int(visual_details.get("embedding_count", 0))
            audio_ok = bool(audio_details.get("audio_fingerprinted", False))
            visual_note = (
                f" and {emb_count} AI visual embeddings"
                if emb_count > 0
                else " with perceptual hashes"
            )
            if audio_ok:
                visual_note += " + audio fingerprint"

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=(
                        f"Extracted {len(persisted)} keyframes{visual_note} offline "
                        f"({result.pruned_duplicate_count} near-duplicates pruned)."
                        if result.pruned_duplicate_count > 0
                        else f"Extracted {len(persisted)} keyframes{visual_note} offline."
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
                        **visual_details,
                        **audio_details,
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
        except EmbeddingError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except IndexManagerError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except (MediaProcessingError, AudioProcessingError) as exc:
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

            max_threads, auto_clean, _, _, _, _, _ = self._load_runtime_settings()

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
        except (MediaProcessingError, AudioProcessingError) as exc:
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

    def _run_embed_video_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                profile = ProcessingProfile(job.profile)
                video_id = str(cfg.get("video_id") or job.video_id or "")
                preferred_model = cfg.get("model_version_id")
                recompute_fp = bool(cfg.get("recompute_fingerprints", False))

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local visual fingerprinting and embedding inference.",
                    progress_percent=5.0,
                )

            max_threads, _, _, _, _, _, hardware_accel = self._load_runtime_settings()

            with self._session_factory() as session:
                if session.get(Video, video_id) is None:
                    raise EmbeddingError(
                        "VIDEO_NOT_FOUND",
                        "Target video record no longer exists.",
                        retryable=False,
                    )
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.GENERATING_EMBEDDINGS,
                    message="Analyzing extracted keyframes locally…",
                    progress_percent=12.0,
                )

            visual_details = self._run_visual_analysis_stage(
                job_id=job_id,
                video_id=video_id,
                profile=profile,
                max_threads=max_threads,
                hardware_acceleration=hardware_accel,
                cancel_flag=cancel_flag,
                base_progress=15.0,
                recompute_fingerprints=recompute_fp,
                preferred_model_version_id=str(preferred_model) if preferred_model else None,
                require_model=bool(preferred_model),
                already_in_embedding_state=True,
            )

            emb_count = int(visual_details.get("embedding_count", 0))
            fp_count = int(visual_details.get("fingerprint_count", 0))
            model_label = visual_details.get("embedding_model_key")
            completion_msg = (
                f"Generated {emb_count} local visual embeddings ({model_label}) "
                f"and verified {fp_count} perceptual hashes."
                if emb_count > 0
                else (
                    f"Computed {fp_count} perceptual hashes offline. Install a local ONNX model in "
                    "Settings → Models to generate AI visual embeddings."
                )
            )

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=completion_msg,
                    progress_percent=100.0,
                    video_id=video_id,
                    details=visual_details,
                )

        except OperationCancelledError as exc:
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
        except EmbeddingError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except IndexManagerError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="VISUAL_EMBEDDING_ERROR",
                    message="Unexpected error while generating local visual embeddings.",
                    recoverable=True,
                )
        finally:
            self._job_manager.unregister_active_job(job_id)

    def _run_index_reference_job(self, job_id: str) -> None:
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
                preferred_mv = cfg.get("model_version_id")
                force = bool(cfg.get("force", False))

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Checking incremental reference indexing status.",
                    progress_percent=5.0,
                )

            (
                max_threads,
                auto_clean,
                _,
                default_detector,
                default_sensitivity,
                default_min_scene,
                hardware_accel,
            ) = self._load_runtime_settings()

            with self._session_factory() as session:
                video = session.get(Video, video_id)
                if video is None:
                    raise IndexManagerError("VIDEO_NOT_FOUND", "Reference clip no longer exists.")
                if video.role != VideoRole.REFERENCE.value:
                    raise IndexManagerError(
                        "NOT_A_REFERENCE_VIDEO",
                        "Only Reference Library videos can be indexed into the vector index.",
                    )
                resolved_model = self._model_manager.resolve_active_installed_model(
                    session, preferred_version_id=str(preferred_mv) if preferred_mv else None
                )
                if resolved_model is None:
                    raise EmbeddingError(
                        "MODEL_NOT_INSTALLED",
                        "Install a local ONNX vision model in Settings → Models before indexing.",
                        retryable=False,
                    )
                ver, reg, _, _ = resolved_model
                target_mv_id = ver.id
                model_key = reg.model_key
                source_path_str = video.source_path
                meta = video.video_metadata
                duration_sec = meta.duration_seconds if meta else None
                fps_hint = meta.fps if meta else None
                frame_count = len(repository.list_video_frames_with_fingerprints(session, video_id))
                existing_embs = repository.list_video_embeddings_for_model(
                    session, video_id, target_mv_id
                )

            # Fast incremental path: reuse persisted embeddings if present and not forced
            if not force and existing_embs and len(existing_embs) == frame_count:
                with self._session_factory() as session:
                    self._job_manager.transition(
                        session,
                        job_id,
                        JobStatus.GENERATING_EMBEDDINGS,
                        message=(
                            f"Updating local vector index from cached embeddings ({model_key})…"
                        ),
                        progress_percent=45.0,
                    )
                    idx_res = self._index_manager.index_reference_video(
                        session,
                        video_id=video_id,
                        model_version_id=target_mv_id,
                        force=False,
                    )
                    msg = (
                        "Reference clip already indexed and up to date (skipped unchanged vectors)."
                        if idx_res.skipped_unchanged
                        else (
                            f"Indexed {idx_res.indexed_vector_count} cached embeddings into "
                            f"local vector index ({model_key})."
                        )
                    )
                    self._job_manager.transition(
                        session,
                        job_id,
                        JobStatus.COMPLETED,
                        message=msg,
                        progress_percent=100.0,
                        video_id=video_id,
                        details={
                            "index_version_id": idx_res.index_version_id,
                            "model_version_id": target_mv_id,
                            "model_key": model_key,
                            "indexed_vector_count": idx_res.indexed_vector_count,
                            "total_index_entries": idx_res.total_index_entries,
                            "skipped_unchanged": idx_res.skipped_unchanged,
                            "reused_embeddings": True,
                        },
                    )
                return

            # If frames do not exist yet, run scene detection + keyframes + embed + auto-index
            if frame_count == 0:
                canonical_source = validate_import_video_path(source_path_str)
                job_temp_dir = create_safe_job_temp_dir(self._config.temp_dir, job_id)
                with self._session_factory() as session:
                    self._job_manager.transition(
                        session,
                        job_id,
                        JobStatus.EXTRACTING_METADATA,
                        message="Verifying media metadata and poster thumbnail.",
                        progress_percent=10.0,
                    )
                self._ensure_poster_thumbnail(
                    video_id=video_id,
                    canonical_source=canonical_source,
                    duration_sec=duration_sec,
                    job_temp_dir=job_temp_dir,
                    max_threads=max_threads,
                )
                self._run_scene_pipeline(
                    job_id=job_id,
                    video_id=video_id,
                    canonical_source=canonical_source,
                    job_temp_dir=job_temp_dir,
                    duration_sec=duration_sec,
                    fps_hint=fps_hint,
                    profile=profile,
                    detector=default_detector,
                    sensitivity=default_sensitivity,
                    min_scene_sec=default_min_scene,
                    max_threads=max_threads,
                    hardware_acceleration=hardware_accel,
                    extract_keyframes=True,
                    cancel_flag=cancel_flag,
                )
                return

            # Frames exist; generate (or force-refresh) embeddings & update USearch index
            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.GENERATING_EMBEDDINGS,
                    message=f"Generating embeddings and indexing reference clip ({model_key})…",
                    progress_percent=15.0,
                )

            visual_details = self._run_visual_analysis_stage(
                job_id=job_id,
                video_id=video_id,
                profile=profile,
                max_threads=max_threads,
                hardware_acceleration=hardware_accel,
                cancel_flag=cancel_flag,
                base_progress=20.0,
                recompute_fingerprints=force,
                preferred_model_version_id=target_mv_id,
                require_model=True,
                already_in_embedding_state=True,
            )

            canonical_source = validate_import_video_path(source_path_str)
            job_temp_dir = create_safe_job_temp_dir(self._config.temp_dir, job_id)
            audio_details = self._run_audio_analysis_stage(
                job_id=job_id,
                video_id=video_id,
                canonical_source=canonical_source,
                job_temp_dir=job_temp_dir,
                duration_sec=duration_sec,
                max_threads=max_threads,
                cancel_flag=cancel_flag,
                base_progress=92.0,
                force=force,
                strict=False,
            )

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=(
                        f"Indexed {visual_details.get('embedding_count', 0)} visual vectors "
                        f"for reference clip ({model_key})."
                    ),
                    progress_percent=100.0,
                    video_id=video_id,
                    details={**visual_details, **audio_details, "skipped_unchanged": False},
                )

        except OperationCancelledError as exc:
            cancelled = True
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session, job_id, code=exc.code, message=exc.message, recoverable=False
                )
        except (
            EmbeddingError,
            IndexManagerError,
            MediaProcessingError,
            AudioProcessingError,
        ) as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="INDEX_REFERENCE_ERROR",
                    message="Unexpected error while indexing reference clip.",
                    recoverable=True,
                )
        finally:
            if job_temp_dir is not None and (auto_clean or cancelled):
                cleanup_temp_dir(job_temp_dir, self._config.temp_dir)
            self._job_manager.unregister_active_job(job_id)

    def _run_rebuild_index_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                profile = ProcessingProfile(job.profile)
                preferred_mv = cfg.get("model_version_id")
                embed_missing = bool(cfg.get("embed_missing", True))

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing full local vector index rebuild.",
                    progress_percent=5.0,
                )

            max_threads, _, _, _, _, _, hardware_accel = self._load_runtime_settings()

            with self._session_factory() as session:
                resolved_model = self._model_manager.resolve_active_installed_model(
                    session, preferred_version_id=str(preferred_mv) if preferred_mv else None
                )
                if resolved_model is None:
                    raise EmbeddingError(
                        "MODEL_NOT_INSTALLED",
                        "Install a local ONNX vision model in Settings → Models before rebuilding.",
                        retryable=False,
                    )
                ver, reg, onnx_path, preprocess_profile = resolved_model
                target_mv_id = ver.id
                model_key = reg.model_key
                expected_sha = ver.expected_sha256
                embedding_dim = reg.embedding_dim

                ref_ids = list(
                    session.scalars(
                        select(Video.id)
                        .where(Video.role == VideoRole.REFERENCE.value)
                        .order_by(Video.created_at.asc())
                    ).all()
                )
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.GENERATING_EMBEDDINGS,
                    message=f"Rebuilding USearch vector index for {len(ref_ids)} reference clips…",
                    progress_percent=12.0,
                    details={"model_version_id": target_mv_id, "model_key": model_key},
                )

            # Optionally embed any reference clips that have keyframes but lack embeddings
            newly_embedded = 0
            if embed_missing and ref_ids:
                for idx_i, ref_id in enumerate(ref_ids):
                    if cancel_flag.is_set():
                        raise OperationCancelledError("Vector index rebuild cancelled by user.")
                    with self._session_factory() as session:
                        existing_embs = repository.list_video_embeddings_for_model(
                            session, ref_id, target_mv_id
                        )
                        if existing_embs:
                            if embedding_dim is None:
                                embedding_dim = existing_embs[0][1]
                            continue
                        frame_pairs = repository.list_video_frames_with_fingerprints(
                            session, ref_id
                        )
                        if not frame_pairs:
                            continue
                        frame_paths = [
                            (
                                frame.id,
                                resolve_confined_artifact_path(
                                    self._config.artifacts_dir,
                                    frame.relative_path,
                                    must_exist=True,
                                ),
                            )
                            for frame, _ in frame_pairs
                        ]

                    emb_res = self._embedder.embed_video_frames(
                        video_id=ref_id,
                        frame_entries=frame_paths,
                        model_version_id=target_mv_id,
                        onnx_path=onnx_path,
                        expected_sha256=expected_sha,
                        preprocess_profile=preprocess_profile,
                        profile=profile,
                        hardware_acceleration=hardware_accel,
                        max_cpu_threads=max_threads,
                        cancel_check=cancel_flag.is_set,
                    )
                    embedding_dim = emb_res.embedding_dim
                    with self._session_factory() as session:
                        repository.replace_video_embeddings(
                            session,
                            video_id=ref_id,
                            model_version_id=target_mv_id,
                            embeddings=emb_res.embeddings,
                        )
                    newly_embedded += 1
                    pct = 15.0 + ((idx_i + 1) / max(1, len(ref_ids))) * 40.0
                    with self._session_factory() as prog_session:
                        self._job_manager.update_progress(
                            prog_session,
                            job_id,
                            progress_percent=pct,
                            message=(
                                f"Prepared embeddings for {idx_i + 1}/{len(ref_ids)} references…"
                            ),
                        )

            # Determine embedding_dim from DB fallback if not set on registry
            with self._session_factory() as session:
                if embedding_dim is None:
                    sample_dim = session.scalar(
                        select(FrameEmbedding.embedding_dim)
                        .where(FrameEmbedding.model_version_id == target_mv_id)
                        .limit(1)
                    )
                    embedding_dim = int(sample_dim) if sample_dim is not None else 512

                def _on_rebuild_progress(pct: float) -> None:
                    mapped = 55.0 + (pct / 100.0) * 43.0
                    with self._session_factory() as prog_session:
                        self._job_manager.update_progress(
                            prog_session,
                            job_id,
                            progress_percent=mapped,
                            message=f"Writing USearch vector index ({int(pct)}%)…",
                        )

                rebuild_res = self._index_manager.rebuild_index_for_model(
                    session,
                    model_version_id=target_mv_id,
                    embedding_dim=int(embedding_dim),
                    cancel_check=cancel_flag.is_set,
                    progress_callback=_on_rebuild_progress,
                )

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=(
                        f"Rebuilt local vector index ({rebuild_res.indexed_video_count} "
                        f"references, {rebuild_res.total_vector_count} vectors)."
                    ),
                    progress_percent=100.0,
                    details={
                        "index_version_id": rebuild_res.index_version_id,
                        "model_version_id": rebuild_res.model_version_id,
                        "model_key": model_key,
                        "indexed_video_count": rebuild_res.indexed_video_count,
                        "skipped_unembedded_count": rebuild_res.skipped_unembedded_count,
                        "newly_embedded_count": newly_embedded,
                        "total_vector_count": rebuild_res.total_vector_count,
                        "checksum_sha256": rebuild_res.checksum_sha256,
                    },
                )

        except OperationCancelledError as exc:
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session, job_id, code=exc.code, message=exc.message, recoverable=False
                )
        except (EmbeddingError, IndexManagerError) as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="INDEX_REBUILD_ERROR",
                    message="Unexpected error while rebuilding local vector index.",
                    recoverable=True,
                )
        finally:
            self._job_manager.unregister_active_job(job_id)

    def _run_analyze_video_audio_job(self, job_id: str) -> None:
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
                force = bool(cfg.get("force", False))

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local audio extraction and fingerprinting.",
                    progress_percent=5.0,
                )

            max_threads, auto_clean, _, _, _, _, _ = self._load_runtime_settings()

            with self._session_factory() as session:
                video = session.get(Video, video_id)
                if video is None:
                    raise AudioProcessingError(
                        "VIDEO_NOT_FOUND",
                        "Target video record no longer exists.",
                        retryable=False,
                    )
                source_path_str = video.source_path
                meta = video.video_metadata
                duration_sec = meta.duration_seconds if meta else None

            canonical_source = validate_import_video_path(source_path_str)
            job_temp_dir = create_safe_job_temp_dir(self._config.temp_dir, job_id)

            if cancel_flag.is_set():
                raise OperationCancelledError("Audio analysis cancelled before start.")

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.ANALYZING_AUDIO,
                    message="Extracting mono audio and computing local fingerprint…",
                    progress_percent=15.0,
                )

            audio_details = self._run_audio_analysis_stage(
                job_id=job_id,
                video_id=video_id,
                canonical_source=canonical_source,
                job_temp_dir=job_temp_dir,
                duration_sec=duration_sec,
                max_threads=max_threads,
                cancel_flag=cancel_flag,
                base_progress=20.0,
                force=force,
                strict=True,
                already_in_audio_state=True,
            )

            sub_count = int(audio_details.get("audio_subfingerprint_count", 0))
            algo = str(audio_details.get("audio_algorithm") or "local")
            reused = bool(audio_details.get("audio_reused", False))
            msg = (
                f"Audio fingerprint is already up to date ({algo}, {sub_count} sub-fingerprints)."
                if reused
                else f"Generated local audio fingerprint ({algo}, {sub_count} sub-fingerprints)."
            )

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=msg,
                    progress_percent=100.0,
                    video_id=video_id,
                    details=audio_details,
                )

        except OperationCancelledError as exc:
            cancelled = True
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session, job_id, code=exc.code, message=exc.message, recoverable=False
                )
        except AudioProcessingError as exc:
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
                    code="AUDIO_ANALYSIS_ERROR",
                    message="Unexpected error while analyzing video audio locally.",
                    recoverable=True,
                )
        finally:
            if job_temp_dir is not None and (auto_clean or cancelled):
                cleanup_temp_dir(job_temp_dir, self._config.temp_dir)
            self._job_manager.unregister_active_job(job_id)

    def _run_match_video_segments_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                profile = ProcessingProfile(job.profile)
                video_id = str(cfg.get("video_id") or job.video_id or "")
                collection_id = cfg.get("collection_id")
                enable_mirror = cfg.get("enable_mirror")
                enable_crop = cfg.get("enable_crop")
                enable_border_trim = cfg.get("enable_border_trim")
                include_audio = bool(cfg.get("include_audio", True))
                max_references = int(cfg.get("max_references", 20))

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local temporal visual and audio segment matching.",
                    progress_percent=5.0,
                )

            max_threads, _, _, _, _, _, hardware_accel = self._load_runtime_settings()

            with self._session_factory() as session:
                if session.get(Video, video_id) is None:
                    raise MediaProcessingError(
                        "VIDEO_NOT_FOUND",
                        "Target video record no longer exists.",
                        retryable=False,
                    )
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.SEARCHING_REFERENCES,
                    message="Retrieving candidate references across local visual & audio indexes…",
                    progress_percent=12.0,
                    details={
                        "profile": profile.value,
                        "collection_id": collection_id,
                        "include_audio": include_audio,
                    },
                )

            def _on_stage_matching(candidate_count: int) -> None:
                with self._session_factory() as st_session:
                    self._job_manager.transition(
                        st_session,
                        job_id,
                        JobStatus.MATCHING_SEGMENTS,
                        message=(
                            f"Aligning temporal sequences across {candidate_count} "
                            f"candidate {'reference' if candidate_count == 1 else 'references'}…"
                        ),
                        progress_percent=50.0,
                        details={"candidate_video_references": candidate_count},
                    )

            def _on_progress(pct: float, msg: str) -> None:
                with self._session_factory() as prog_session:
                    self._job_manager.update_progress(
                        prog_session,
                        job_id,
                        progress_percent=pct,
                        message=msg,
                    )

            with self._session_factory() as session:
                outcome = run_multimodal_library_matching(
                    session,
                    query_video_id=video_id,
                    artifacts_dir=self._config.artifacts_dir,
                    index_manager=self._index_manager,
                    model_manager=self._model_manager,
                    embedder=self._embedder,
                    profile=profile,
                    hardware_acceleration=hardware_accel,
                    max_cpu_threads=max_threads,
                    fpcalc_bin=self._config.fpcalc_bin,
                    collection_id=str(collection_id) if collection_id else None,
                    enable_mirror=bool(enable_mirror) if enable_mirror is not None else None,
                    enable_crop=bool(enable_crop) if enable_crop is not None else None,
                    enable_border_trim=(
                        bool(enable_border_trim) if enable_border_trim is not None else None
                    ),
                    include_audio=include_audio,
                    max_references=max_references,
                    cancel_check=cancel_flag.is_set,
                    on_stage_matching=_on_stage_matching,
                    progress_callback=_on_progress,
                )

                if cancel_flag.is_set():
                    raise OperationCancelledError("Segment matching cancelled before persistence.")

                total_segments = repository.replace_video_matches(
                    session,
                    scan_job_id=job_id,
                    query_video_id=video_id,
                    matches=outcome.matches,
                )

                match_count = len(outcome.matches)
                summary_msg = (
                    f"Aligned {total_segments} matching "
                    f"{'segment' if total_segments == 1 else 'segments'} across "
                    f"{match_count} local {'reference' if match_count == 1 else 'references'}."
                    if match_count > 0
                    else (
                        f"Searched {outcome.searched_video_references} reference videos and "
                        f"{outcome.searched_audio_references} audio references — no aligned "
                        "matching segments exceeded threshold."
                    )
                )

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=summary_msg,
                    progress_percent=100.0,
                    video_id=video_id,
                    details={
                        "searched_video_references": outcome.searched_video_references,
                        "searched_audio_references": outcome.searched_audio_references,
                        "matched_references": match_count,
                        "matched_segments": total_segments,
                    },
                )

        except OperationCancelledError as exc:
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except KeyError as exc:
            code = str(exc.args[0]) if exc.args else "NOT_FOUND"
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=code,
                    message="Requested video or reference collection no longer exists.",
                    recoverable=False,
                )
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session, job_id, code=exc.code, message=exc.message, recoverable=False
                )
        except (
            EmbeddingError,
            IndexManagerError,
            MediaProcessingError,
            AudioProcessingError,
        ) as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=exc.retryable,
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="SEGMENT_MATCHING_ERROR",
                    message="Unexpected error while aligning temporal video/audio segments.",
                    recoverable=True,
                )
        finally:
            self._job_manager.unregister_active_job(job_id)

    def _generate_report_for_video(
        self,
        session: Session,
        *,
        scan_job_id: str,
        video_id: str,
        include_pdf: bool,
        licensing_verified: bool,
        licensing_note: str | None,
        collection_id: str | None,
        references_searched_video: int | None = None,
        references_searched_audio: int | None = None,
        collection_name: str | None = None,
    ) -> ReportRecordDTO:
        video_dto = repository.get_video(session, video_id)
        if video_dto is None:
            raise KeyError("VIDEO_NOT_FOUND")

        matches_data = repository.list_video_matches(session, video_id)
        if references_searched_video is None or references_searched_audio is None:
            ref_v, ref_a, resolved_col = repository.count_scoped_references(
                session, exclude_video_id=video_id, collection_id=collection_id
            )
            references_searched_video = ref_v
            references_searched_audio = ref_a
            collection_name = collection_name or resolved_col

        audio_checked = bool(video_dto.audio_fingerprint_count > 0)
        source_candidates = repository.list_source_candidates(session, video_id)
        online_ran, online_providers = repository.has_online_discovery_activity(session, video_id)
        scan_scope = "local_and_online" if online_ran else "local_only"

        assessment = assess_video_risk(
            video=video_dto,
            matches=matches_data.matches,
            references_searched_video=references_searched_video,
            references_searched_audio=references_searched_audio,
            collection_name=collection_name,
            audio_checked=audio_checked,
            licensing_verified=licensing_verified,
            licensing_note=licensing_note,
            scan_scope=scan_scope,
            source_candidates=source_candidates,
            online_providers_used=online_providers,
        )

        report_id = str(uuid.uuid4())
        created_at = utc_now_iso()
        markdown_text = render_investigation_markdown(
            report_id=report_id,
            created_at=created_at,
            video=video_dto,
            assessment=assessment,
            matches=matches_data.matches,
            source_candidates=source_candidates,
        )

        pdf_rel_path: str | None = None
        if include_pdf:
            frame_ids: set[str] = set()
            for match in matches_data.matches:
                for seg in match.segments:
                    for ev in seg.evidence:
                        if ev.query_frame_id:
                            frame_ids.add(ev.query_frame_id)
                        if ev.reference_frame_id:
                            frame_ids.add(ev.reference_frame_id)
            rel_map = repository.get_frame_relative_paths(session, frame_ids)
            pdf_info = export_investigation_pdf(
                report_id=report_id,
                created_at=created_at,
                artifacts_dir=self._config.artifacts_dir,
                video=video_dto,
                assessment=assessment,
                matches=matches_data.matches,
                frame_rel_paths=rel_map,
                source_candidates=source_candidates,
            )
            pdf_rel_path = pdf_info.relative_path

        return repository.create_report(
            session,
            report_id=report_id,
            scan_job_id=scan_job_id,
            video_id=video_id,
            overall_risk=assessment.overall_risk,
            scan_scope=assessment.scan_scope,
            references_searched_count=assessment.references_searched_count,
            audio_checked=assessment.audio_checked,
            licensing_verified=assessment.licensing_verified,
            summary_markdown=markdown_text,
            limitations=assessment.limitations,
            pdf_relative_path=pdf_rel_path,
            created_at=created_at,
            artifacts_dir_path=self._config.artifacts_dir,
        )

    def _run_generate_report_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                video_id = str(cfg.get("video_id") or job.video_id or "")
                include_pdf = bool(cfg.get("include_pdf", True))
                licensing_verified = bool(cfg.get("licensing_verified", False))
                raw_lic_note = cfg.get("licensing_note")
                licensing_note = str(raw_lic_note) if raw_lic_note is not None else None
                raw_col = cfg.get("collection_id")
                collection_id = str(raw_col) if raw_col else None

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message="Preparing local investigation report assembly.",
                    progress_percent=10.0,
                )

            if cancel_flag.is_set():
                raise OperationCancelledError("Report generation cancelled by user.")

            with self._session_factory() as session:
                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.GENERATING_REPORT,
                    message=(
                        "Classifying risk evidence and rendering PDF + Markdown report…"
                        if include_pdf
                        else "Classifying risk evidence and rendering Markdown report…"
                    ),
                    progress_percent=45.0,
                )
                report_dto = self._generate_report_for_video(
                    session,
                    scan_job_id=job_id,
                    video_id=video_id,
                    include_pdf=include_pdf,
                    licensing_verified=licensing_verified,
                    licensing_note=licensing_note,
                    collection_id=collection_id,
                )
                if cancel_flag.is_set():
                    raise OperationCancelledError("Report generation cancelled by user.")

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.COMPLETED,
                    message=(
                        f"Generated investigation report ({report_dto.overall_risk.value}"
                        + (", PDF ready)." if report_dto.has_pdf else ").")
                    ),
                    progress_percent=100.0,
                    video_id=video_id,
                    details={
                        "report_id": report_dto.id,
                        "overall_risk": report_dto.overall_risk.value,
                        "has_pdf": report_dto.has_pdf,
                        "references_searched_count": report_dto.references_searched_count,
                    },
                )
        except OperationCancelledError as exc:
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except KeyError as exc:
            code = str(exc.args[0]) if exc.args else "NOT_FOUND"
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code=code,
                    message="Requested video or collection no longer exists.",
                    recoverable=False,
                )
        except PathSecurityError as exc:
            with self._session_factory() as session:
                self._fail_if_active(
                    session, job_id, code=exc.code, message=exc.message, recoverable=False
                )
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="REPORT_GENERATION_ERROR",
                    message="Unexpected error while generating local investigation report.",
                    recoverable=True,
                )
        finally:
            self._job_manager.unregister_active_job(job_id)

    def _run_batch_scan_job(self, job_id: str) -> None:
        cancel_flag = self._job_manager.register_active_job(job_id)
        try:
            with self._session_factory() as session:
                job = session.get(ScanJob, job_id)
                if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
                    return
                cfg: dict[str, Any] = json.loads(job.config_json or "{}")
                profile = ProcessingProfile(job.profile)
                video_ids: list[str] = [str(v) for v in cfg.get("video_ids", []) if str(v).strip()]
                extraction_mode = ExtractionMode(
                    str(cfg.get("extraction_mode", ExtractionMode.SCENE.value))
                )
                raw_col = cfg.get("collection_id")
                collection_id = str(raw_col) if raw_col else None
                enable_mirror = cfg.get("enable_mirror")
                enable_crop = cfg.get("enable_crop")
                enable_border_trim = cfg.get("enable_border_trim")
                include_audio = bool(cfg.get("include_audio", True))
                generate_report = bool(cfg.get("generate_report", True))
                include_pdf = bool(cfg.get("include_pdf", True))

                if not video_ids:
                    self._fail_if_active(
                        session,
                        job_id,
                        code="EMPTY_BATCH",
                        message="Batch scan requires at least one imported video.",
                        recoverable=False,
                    )
                    return

                self._job_manager.transition(
                    session,
                    job_id,
                    JobStatus.INITIALIZING,
                    message=(
                        f"Starting sequential local batch investigation ({len(video_ids)} videos)."
                    ),
                    progress_percent=2.0,
                    details={"total_videos": len(video_ids)},
                )

            (
                max_threads,
                auto_clean,
                default_interval,
                default_detector,
                default_sensitivity,
                default_min_scene,
                hardware_accel,
            ) = self._load_runtime_settings()

            total_vids = len(video_ids)
            batch_items: list[dict[str, Any]] = []
            completed_count = 0
            failed_count = 0

            for idx_v, vid_id in enumerate(video_ids):
                if cancel_flag.is_set():
                    raise OperationCancelledError("Batch scan cancelled by user.")

                base_pct = (idx_v / float(total_vids)) * 96.0
                span_pct = 96.0 / float(total_vids)
                clip_temp_dir: Path | None = None
                clip_label = vid_id

                try:
                    with self._session_factory() as session:
                        video_dto = repository.get_video(session, vid_id)
                        if video_dto is None:
                            raise MediaProcessingError(
                                "VIDEO_NOT_FOUND",
                                "Video record no longer exists.",
                                retryable=False,
                            )
                        clip_label = video_dto.display_name
                        canonical_source = validate_import_video_path(video_dto.source_path)
                        duration_sec = (
                            video_dto.metadata.duration_seconds
                            if video_dto.metadata is not None
                            else None
                        )
                        has_audio = bool(
                            video_dto.metadata is not None and video_dto.metadata.has_audio
                        )
                        existing_frames = video_dto.extracted_frame_count
                        existing_audio_fps = video_dto.audio_fingerprint_count

                        if idx_v > 0:
                            cur_job = session.get(ScanJob, job_id)
                            if cur_job and JobStatus(cur_job.status) != JobStatus.INITIALIZING:
                                self._job_manager.transition(
                                    session,
                                    job_id,
                                    JobStatus.INITIALIZING,
                                    message=(
                                        f"[{idx_v + 1}/{total_vids}] Preparing {clip_label}…"
                                    ),
                                    progress_percent=round(base_pct + 1.0, 1),
                                )

                    clip_temp_dir = create_safe_job_temp_dir(
                        self._config.temp_dir, f"{job_id}_{idx_v}"
                    )

                    # Stage A: Scenes & keyframes when not yet extracted
                    if existing_frames == 0:
                        if extraction_mode == ExtractionMode.SCENE:
                            with self._session_factory() as session:
                                self._job_manager.transition(
                                    session,
                                    job_id,
                                    JobStatus.DETECTING_SCENES,
                                    message=(
                                        f"[{idx_v + 1}/{total_vids}] Detecting scenes for "
                                        f"{clip_label}…"
                                    ),
                                    progress_percent=round(base_pct + span_pct * 0.12, 1),
                                )
                            scene_res = detect_video_scenes(
                                source_path=canonical_source,
                                detector=default_detector,
                                sensitivity=default_sensitivity,
                                min_scene_len_seconds=default_min_scene,
                                profile=profile,
                                duration_seconds=duration_sec,
                                cancel_check=cancel_flag.is_set,
                            )
                            with self._session_factory() as session:
                                persisted_scenes = repository.replace_scenes(
                                    session, video_id=vid_id, scenes=scene_res.scenes
                                )
                                scene_tuples = [
                                    (s.id, s.scene_index, s.start_time_sec, s.end_time_sec)
                                    for s in persisted_scenes
                                ]
                                planned = plan_scene_keyframe_timestamps(
                                    persisted_scenes=scene_tuples,
                                    profile=profile,
                                    duration_seconds=duration_sec or scene_res.duration_seconds,
                                )
                                self._job_manager.transition(
                                    session,
                                    job_id,
                                    JobStatus.EXTRACTING_FRAMES,
                                    message=(
                                        f"[{idx_v + 1}/{total_vids}] Extracting scene keyframes "
                                        f"for {clip_label}…"
                                    ),
                                    progress_percent=round(base_pct + span_pct * 0.25, 1),
                                )
                            frame_res = extract_scene_keyframes(
                                source_path=canonical_source,
                                video_id=vid_id,
                                artifacts_dir=self._config.artifacts_dir,
                                temp_dir=clip_temp_dir,
                                planned_frames=[(p.scene_id, p.timestamp_sec) for p in planned],
                                profile=profile,
                                ffmpeg_bin=self._config.ffmpeg_bin,
                                max_cpu_threads=max_threads,
                                cancel_check=cancel_flag.is_set,
                            )
                        else:
                            with self._session_factory() as session:
                                self._job_manager.transition(
                                    session,
                                    job_id,
                                    JobStatus.EXTRACTING_FRAMES,
                                    message=(
                                        f"[{idx_v + 1}/{total_vids}] Extracting keyframes for "
                                        f"{clip_label}…"
                                    ),
                                    progress_percent=round(base_pct + span_pct * 0.20, 1),
                                )
                            frame_res = extract_video_frames(
                                source_path=canonical_source,
                                video_id=vid_id,
                                artifacts_dir=self._config.artifacts_dir,
                                temp_dir=clip_temp_dir,
                                extraction_mode=extraction_mode,
                                profile=profile,
                                duration_seconds=duration_sec,
                                interval_seconds=default_interval,
                                ffmpeg_bin=self._config.ffmpeg_bin,
                                max_cpu_threads=max_threads,
                                cancel_check=cancel_flag.is_set,
                            )
                        with self._session_factory() as session:
                            repository.replace_extracted_frames(
                                session, video_id=vid_id, frames=frame_res.frames
                            )

                    if cancel_flag.is_set():
                        raise OperationCancelledError("Batch scan cancelled by user.")

                    # Stage B: Perceptual hashes & optional ONNX embeddings
                    self._run_visual_analysis_stage(
                        job_id=job_id,
                        video_id=vid_id,
                        profile=profile,
                        max_threads=max_threads,
                        hardware_acceleration=hardware_accel,
                        cancel_flag=cancel_flag,
                        base_progress=round(base_pct + span_pct * 0.42, 1),
                        require_model=False,
                    )

                    if cancel_flag.is_set():
                        raise OperationCancelledError("Batch scan cancelled by user.")

                    # Stage C: Optional audio fingerprinting (non-fatal for silent videos)
                    if include_audio and has_audio and existing_audio_fps == 0:
                        self._run_audio_analysis_stage(
                            job_id=job_id,
                            video_id=vid_id,
                            canonical_source=canonical_source,
                            job_temp_dir=clip_temp_dir,
                            duration_sec=duration_sec,
                            max_threads=max_threads,
                            cancel_flag=cancel_flag,
                            base_progress=round(base_pct + span_pct * 0.56, 1),
                            strict=False,
                        )

                    if cancel_flag.is_set():
                        raise OperationCancelledError("Batch scan cancelled by user.")

                    # Stage D: Multimodal temporal segment matching
                    with self._session_factory() as session:
                        self._job_manager.transition(
                            session,
                            job_id,
                            JobStatus.SEARCHING_REFERENCES,
                            message=(
                                f"[{idx_v + 1}/{total_vids}] Searching local references for "
                                f"{clip_label}…"
                            ),
                            progress_percent=round(base_pct + span_pct * 0.65, 1),
                        )

                    def _on_clip_matching(
                        cand_count: int,
                        _label: str = clip_label,
                        _idx: int = idx_v,
                        _base: float = base_pct,
                        _span: float = span_pct,
                    ) -> None:
                        with self._session_factory() as st_session:
                            self._job_manager.transition(
                                st_session,
                                job_id,
                                JobStatus.MATCHING_SEGMENTS,
                                message=(
                                    f"[{_idx + 1}/{total_vids}] Aligning segments for "
                                    f"{_label} ({cand_count} candidates)…"
                                ),
                                progress_percent=round(_base + _span * 0.78, 1),
                            )

                    with self._session_factory() as session:
                        match_outcome = run_multimodal_library_matching(
                            session,
                            query_video_id=vid_id,
                            artifacts_dir=self._config.artifacts_dir,
                            index_manager=self._index_manager,
                            model_manager=self._model_manager,
                            embedder=self._embedder,
                            profile=profile,
                            hardware_acceleration=hardware_accel,
                            max_cpu_threads=max_threads,
                            fpcalc_bin=self._config.fpcalc_bin,
                            collection_id=collection_id,
                            enable_mirror=(
                                bool(enable_mirror) if enable_mirror is not None else None
                            ),
                            enable_crop=bool(enable_crop) if enable_crop is not None else None,
                            enable_border_trim=(
                                bool(enable_border_trim)
                                if enable_border_trim is not None
                                else None
                            ),
                            include_audio=include_audio,
                            cancel_check=cancel_flag.is_set,
                            on_stage_matching=_on_clip_matching,
                        )
                        seg_total = repository.replace_video_matches(
                            session,
                            scan_job_id=job_id,
                            query_video_id=vid_id,
                            matches=match_outcome.matches,
                        )

                        report_id: str | None = None
                        overall_risk: str | None = None
                        if generate_report:
                            self._job_manager.transition(
                                session,
                                job_id,
                                JobStatus.GENERATING_REPORT,
                                message=(
                                    f"[{idx_v + 1}/{total_vids}] Generating report for "
                                    f"{clip_label}…"
                                ),
                                progress_percent=round(base_pct + span_pct * 0.92, 1),
                            )
                            rep = self._generate_report_for_video(
                                session,
                                scan_job_id=job_id,
                                video_id=vid_id,
                                include_pdf=include_pdf,
                                licensing_verified=False,
                                licensing_note=None,
                                collection_id=collection_id,
                                references_searched_video=match_outcome.searched_video_references,
                                references_searched_audio=match_outcome.searched_audio_references,
                            )
                            report_id = rep.id
                            overall_risk = rep.overall_risk.value

                    completed_count += 1
                    batch_items.append(
                        {
                            "video_id": vid_id,
                            "display_name": clip_label,
                            "status": "completed",
                            "report_id": report_id,
                            "overall_risk": overall_risk,
                            "matched_segment_count": seg_total,
                            "error_message": None,
                        }
                    )

                except OperationCancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    failed_count += 1
                    err_text = str(exc) or "Unexpected error analyzing video."
                    batch_items.append(
                        {
                            "video_id": vid_id,
                            "display_name": clip_label,
                            "status": "failed",
                            "report_id": None,
                            "overall_risk": None,
                            "matched_segment_count": 0,
                            "error_message": err_text[:300],
                        }
                    )
                finally:
                    if clip_temp_dir is not None and auto_clean:
                        cleanup_temp_dir(clip_temp_dir, self._config.temp_dir)

            with self._session_factory() as session:
                if completed_count == 0 and failed_count > 0:
                    self._fail_if_active(
                        session,
                        job_id,
                        code="BATCH_ALL_ITEMS_FAILED",
                        message=f"All {failed_count} videos in the batch scan failed.",
                        recoverable=True,
                        details={
                            "total_videos": total_vids,
                            "completed_videos": completed_count,
                            "failed_videos": failed_count,
                            "items": batch_items,
                        },
                    )
                else:
                    msg = (
                        f"Batch scan finished: {completed_count}/{total_vids} "
                        f"{'video' if total_vids == 1 else 'videos'} completed"
                        + (f" ({failed_count} failed)." if failed_count > 0 else ".")
                    )
                    self._job_manager.transition(
                        session,
                        job_id,
                        JobStatus.COMPLETED,
                        message=msg,
                        progress_percent=100.0,
                        details={
                            "total_videos": total_vids,
                            "completed_videos": completed_count,
                            "failed_videos": failed_count,
                            "items": batch_items,
                        },
                    )

        except OperationCancelledError as exc:
            with self._session_factory() as session:
                self._job_manager.cancel_job(session, job_id, reason=str(exc))
        except Exception:  # noqa: BLE001
            with self._session_factory() as session:
                self._fail_if_active(
                    session,
                    job_id,
                    code="BATCH_SCAN_ERROR",
                    message="Unexpected error while running local batch video scan.",
                    recoverable=True,
                )
        finally:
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
