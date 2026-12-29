"""Safe FFmpeg subprocess media processing: thumbnails, frames, and local preview proxies."""

from __future__ import annotations

import contextlib
import functools
import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

from kakapo_vg_engine.config import RESOURCE_PROFILES, resolve_tool_binary
from kakapo_vg_engine.contracts.schemas import ExtractionMode, ProcessingProfile
from kakapo_vg_engine.media.hashing import OperationCancelledError, compute_file_sha256
from kakapo_vg_engine.security.paths import ensure_confined_artifact_dir

_NATIVE_MP4_VIDEO_CODECS: frozenset[str] = frozenset({"h264", "avc1"})
_NATIVE_MP4_AUDIO_CODECS: frozenset[str] = frozenset({"aac", "mp3"})
_NATIVE_WEBM_VIDEO_CODECS: frozenset[str] = frozenset({"vp8", "vp9", "av1"})
_NATIVE_WEBM_AUDIO_CODECS: frozenset[str] = frozenset({"opus", "vorbis"})

# Maximum mean absolute difference (0..255 on 8x8 grayscale thumbnail) below which
# two consecutive frames are considered near-identical static repeats in adaptive mode.
_ADAPTIVE_DIFF_THRESHOLD = 6.0


class MediaProcessingError(RuntimeError):
    """Structured error raised when an FFmpeg processing operation fails."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}


@dataclass(frozen=True)
class GeneratedAssetInfo:
    relative_path: str
    absolute_path: Path
    file_size_bytes: int
    sha256_checksum: str
    mime_type: str
    width: int | None
    height: int | None


@dataclass(frozen=True)
class ExtractedFrameInfo:
    frame_index: int
    timestamp_sec: float
    extraction_mode: str
    width: int
    height: int
    relative_path: str
    sha256_checksum: str
    is_representative: bool
    scene_id: str | None = None


@dataclass(frozen=True)
class FrameExtractionResult:
    frames: list[ExtractedFrameInfo]
    raw_candidate_count: int
    pruned_duplicate_count: int
    effective_interval_seconds: float
    interval_clamped: bool


def resolve_ffmpeg_binary(ffmpeg_bin: str | None = None) -> str:
    resolved, _ = resolve_tool_binary("ffmpeg", ffmpeg_bin)
    if not resolved:
        raise MediaProcessingError(
            "FFMPEG_NOT_FOUND",
            "FFmpeg executable was not found. Install FFmpeg to process videos locally.",
            retryable=False,
        )
    return resolved


def is_natively_playable(
    container_format: str | None,
    video_codec: str | None,
    audio_codec: str | None,
    *,
    has_audio: bool = True,
    filename: str | None = None,
    mime_type: str | None = None,
) -> bool:
    """Return True when the container/codec pair plays reliably in macOS WKWebView & WebView2."""
    fmt = (container_format or "").lower()
    vcodec = (video_codec or "").lower()
    acodec = (audio_codec or "").lower()
    lower_name = (filename or "").lower()
    lower_mime = (mime_type or "").lower()

    if not fmt or not vcodec:
        return False

    if "avi" in fmt:
        return False

    # FFprobe reports both MKV and WebM as "matroska,webm"; require .webm/video/webm + WebM codecs.
    if "matroska" in fmt or "webm" in fmt:
        is_webm = lower_name.endswith(".webm") or lower_mime == "video/webm"
        if not is_webm or vcodec not in _NATIVE_WEBM_VIDEO_CODECS:
            return False
        return not has_audio or not acodec or acodec in _NATIVE_WEBM_AUDIO_CODECS

    if "mp4" in fmt or "mov" in fmt or "m4v" in fmt:
        if vcodec not in _NATIVE_MP4_VIDEO_CODECS:
            return False
        return not has_audio or not acodec or acodec in _NATIVE_MP4_AUDIO_CODECS

    return False


def _media_input_arg(source_path: Path) -> str:
    """Prefix local input with 'file:' so FFmpeg never treats names as flags or remote URLs."""
    return f"file:{source_path.resolve().as_posix()}"


def _clamp_threads(max_cpu_threads: int | None) -> int:
    logical = os.cpu_count() or 2
    if max_cpu_threads is None:
        return max(1, min(4, logical))
    return max(1, min(int(max_cpu_threads), logical))


@functools.lru_cache(maxsize=4)
def _available_encoders(ffmpeg_bin: str) -> frozenset[str]:
    try:
        proc = subprocess.run(  # noqa: S603
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return frozenset()

    encoders: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and len(parts[0]) == 6:
            encoders.add(parts[1])
    return frozenset(encoders)


def _run_ffmpeg_cancellable(
    cmd: list[str],
    *,
    stderr_log_path: Path,
    duration_seconds: float | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
    timeout_sec: float = 1800.0,
) -> None:
    """Execute FFmpeg with streaming -progress parsing, stderr file capture, and cancellation."""
    latest_time_us = 0
    progress_lock = threading.Lock()

    def _drain_progress(pipe: Any) -> None:
        nonlocal latest_time_us
        with contextlib.suppress(OSError, ValueError):
            for raw_line in pipe:
                line = raw_line.strip()
                if line.startswith("out_time_us="):
                    raw_val = line.split("=", 1)[1].strip()
                    if raw_val.isdigit():
                        with progress_lock:
                            latest_time_us = max(latest_time_us, int(raw_val))

    start_mono = time.monotonic()
    last_reported = -1.0

    with stderr_log_path.open("w", encoding="utf-8", errors="replace") as stderr_file:
        try:
            proc = subprocess.Popen(  # noqa: S603
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise MediaProcessingError(
                "FFMPEG_EXECUTION_ERROR",
                "Failed to launch FFmpeg for local media processing.",
                retryable=True,
            ) from exc

        reader = threading.Thread(
            target=_drain_progress,
            args=(proc.stdout,),
            name="kakapo-vg-ffmpeg-progress",
            daemon=True,
        )
        reader.start()

        try:
            while proc.poll() is None:
                if cancel_check is not None and cancel_check():
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5.0)
                    raise OperationCancelledError("Video processing cancelled by user.")

                if time.monotonic() - start_mono > timeout_sec:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5.0)
                    raise MediaProcessingError(
                        "FFMPEG_TIMEOUT",
                        "Local FFmpeg processing exceeded the configured timeout.",
                        retryable=True,
                    )

                if progress_callback is not None and duration_seconds and duration_seconds > 0.0:
                    with progress_lock:
                        elapsed_sec = latest_time_us / 1_000_000.0
                    pct = max(0.0, min(99.0, (elapsed_sec / duration_seconds) * 100.0))
                    if pct - last_reported >= 2.0:
                        last_reported = pct
                        progress_callback(pct)

                time.sleep(0.15)
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            reader.join(timeout=1.0)

    if proc.returncode != 0:
        err_tail = ""
        try:
            err_text = stderr_log_path.read_text(encoding="utf-8", errors="replace")
            err_tail = "\n".join(err_text.splitlines()[-5:]).strip()
        except OSError:
            pass
        raise MediaProcessingError(
            "FFMPEG_FAILED",
            "FFmpeg failed while processing the selected video.",
            retryable=False,
            details={
                "ffmpeg_exit_code": proc.returncode,
                "stderr_excerpt": err_tail[:400] if err_tail else None,
            },
        )


def _inspect_image_dimensions(path: Path) -> tuple[int, int]:
    with Image.open(path) as img:
        width, height = img.size
        img.verify()
    if width <= 0 or height <= 0:
        raise MediaProcessingError(
            "INVALID_OUTPUT_FRAME",
            "Extracted frame image had invalid dimensions.",
            retryable=False,
        )
    return width, height


def _grayscale_signature(path: Path) -> Image.Image:
    with Image.open(path) as img:
        return img.convert("L").resize((8, 8), Image.Resampling.BILINEAR)


def _frame_mad(sig_a: Image.Image, sig_b: Image.Image) -> float:
    diff = ImageChops.difference(sig_a, sig_b)
    stat = ImageStat.Stat(diff)
    return float(stat.mean[0])


def generate_video_thumbnail(
    *,
    source_path: Path,
    video_id: str,
    artifacts_dir: Path,
    temp_dir: Path,
    duration_seconds: float | None = None,
    ffmpeg_bin: str | None = None,
    max_cpu_threads: int | None = None,
) -> GeneratedAssetInfo:
    """Extract a 640x360 max poster JPEG thumbnail and move it atomically into artifacts."""
    binary = resolve_ffmpeg_binary(ffmpeg_bin)
    threads = _clamp_threads(max_cpu_threads)
    media_input = _media_input_arg(source_path)

    seek_candidates: list[float] = []
    if duration_seconds is not None and duration_seconds >= 0.4:
        seek_candidates.append(min(1.5, round(duration_seconds * 0.15, 3)))
    seek_candidates.append(0.0)

    tmp_thumb = temp_dir / f"poster_{video_id}.jpg"
    stderr_log = temp_dir / f"thumb_stderr_{video_id}.log"

    succeeded = False
    for seek_sec in seek_candidates:
        if tmp_thumb.exists():
            tmp_thumb.unlink()
        cmd = [
            binary,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            str(threads),
            "-ss",
            f"{seek_sec:.3f}",
            "-i",
            media_input,
            "-frames:v",
            "1",
            "-vf",
            "scale=w=640:h=360:force_original_aspect_ratio=decrease",
            "-q:v",
            "4",
            str(tmp_thumb),
        ]
        try:
            _run_ffmpeg_cancellable(
                cmd,
                stderr_log_path=stderr_log,
                timeout_sec=30.0,
            )
            if tmp_thumb.is_file() and tmp_thumb.stat().st_size > 0:
                succeeded = True
                break
        except MediaProcessingError:
            if seek_sec == 0.0:
                raise

    if not succeeded or not tmp_thumb.is_file() or tmp_thumb.stat().st_size == 0:
        raise MediaProcessingError(
            "THUMBNAIL_GENERATION_FAILED",
            "Unable to extract a poster thumbnail from this video stream.",
            retryable=False,
        )

    width, height = _inspect_image_dimensions(tmp_thumb)
    checksum = compute_file_sha256(tmp_thumb)
    file_size = tmp_thumb.stat().st_size

    target_dir = ensure_confined_artifact_dir(artifacts_dir, "thumbnails", video_id)
    final_path = target_dir / "poster.jpg"
    os.replace(tmp_thumb, final_path)

    return GeneratedAssetInfo(
        relative_path=f"thumbnails/{video_id}/poster.jpg",
        absolute_path=final_path,
        file_size_bytes=file_size,
        sha256_checksum=checksum,
        mime_type="image/jpeg",
        width=width,
        height=height,
    )


def extract_video_frames(
    *,
    source_path: Path,
    video_id: str,
    artifacts_dir: Path,
    temp_dir: Path,
    extraction_mode: ExtractionMode,
    profile: ProcessingProfile,
    duration_seconds: float | None = None,
    interval_seconds: float | None = None,
    ffmpeg_bin: str | None = None,
    max_cpu_threads: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
) -> FrameExtractionResult:
    """Extract timestamped JPEG keyframes offline with bounded memory, progress, and cancel."""
    if extraction_mode == ExtractionMode.SCENE:
        raise MediaProcessingError(
            "MODE_NOT_AVAILABLE",
            "Scene-based extraction requires M3 scene detection. Choose Adaptive, Fixed Interval, "
            "or High Accuracy mode.",
            retryable=False,
        )

    binary = resolve_ffmpeg_binary(ffmpeg_bin)
    threads = _clamp_threads(max_cpu_threads)
    limits = RESOURCE_PROFILES[profile.value]
    media_input = _media_input_arg(source_path)

    base_interval = float(interval_seconds or limits.frame_interval_seconds)
    if extraction_mode == ExtractionMode.HIGH_ACCURACY:
        raw_step = min(base_interval, 1.0)
        max_width = 1280
        jpeg_quality = "2"
    elif extraction_mode == ExtractionMode.ADAPTIVE:
        raw_step = max(0.5, round(base_interval * 0.6, 3))
        max_width = limits.max_frame_width
        jpeg_quality = "3"
    else:
        raw_step = base_interval
        max_width = limits.max_frame_width
        jpeg_quality = "4"

    interval_clamped = False
    if duration_seconds is not None and duration_seconds > 0.0:
        projected = duration_seconds / raw_step
        if projected > limits.max_frames_per_video:
            raw_step = round(duration_seconds / limits.max_frames_per_video, 3)
            interval_clamped = True

    raw_dir = temp_dir / "raw_frames"
    raw_dir.mkdir(parents=True, exist_ok=True)
    stderr_log = temp_dir / "extract_frames_stderr.log"

    max_height = int(round(max_width * 9 / 16))
    vf_chain = (
        f"fps=1/{raw_step:.4f},"
        f"scale=w={max_width}:h={max_height}:force_original_aspect_ratio=decrease"
    )
    out_pattern = str(raw_dir / "raw_%06d.jpg")

    cmd = [
        binary,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        str(threads),
        "-i",
        media_input,
        "-vf",
        vf_chain,
        "-q:v",
        jpeg_quality,
        "-progress",
        "pipe:1",
        out_pattern,
    ]

    _run_ffmpeg_cancellable(
        cmd,
        stderr_log_path=stderr_log,
        duration_seconds=duration_seconds,
        cancel_check=cancel_check,
        progress_callback=progress_callback,
        timeout_sec=1800.0,
    )

    raw_files = sorted(raw_dir.glob("raw_*.jpg"))
    # Very short clips (< raw_step) may occasionally produce 0 frames under fps filter; fallback.
    if not raw_files:
        fallback_path = raw_dir / "raw_000001.jpg"
        fallback_cmd = [
            binary,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            str(threads),
            "-i",
            media_input,
            "-frames:v",
            "1",
            "-vf",
            f"scale=w={max_width}:h={max_height}:force_original_aspect_ratio=decrease",
            "-q:v",
            jpeg_quality,
            str(fallback_path),
        ]
        _run_ffmpeg_cancellable(
            fallback_cmd,
            stderr_log_path=stderr_log,
            cancel_check=cancel_check,
            timeout_sec=30.0,
        )
        raw_files = sorted(raw_dir.glob("raw_*.jpg"))

    if not raw_files:
        raise MediaProcessingError(
            "NO_FRAMES_EXTRACTED",
            "FFmpeg did not output any decodable video frames for this file.",
            retryable=False,
        )

    raw_candidate_count = len(raw_files)
    max_adaptive_gap = max(base_interval * 2.0, 5.0)

    selected_candidates: list[tuple[Path, float]] = []
    pruned_count = 0
    last_kept_sig: Image.Image | None = None
    last_kept_ts = -1e9

    for idx, frame_path in enumerate(raw_files):
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Frame extraction cancelled by user.")

        ts = round(idx * raw_step, 3)
        if duration_seconds is not None and duration_seconds >= 0.0:
            ts = min(round(duration_seconds, 3), ts)

        if extraction_mode == ExtractionMode.ADAPTIVE and last_kept_sig is not None:
            sig = _grayscale_signature(frame_path)
            mad = _frame_mad(last_kept_sig, sig)
            if mad < _ADAPTIVE_DIFF_THRESHOLD and (ts - last_kept_ts) < max_adaptive_gap:
                pruned_count += 1
                continue
            last_kept_sig = sig
            last_kept_ts = ts
            selected_candidates.append((frame_path, ts))
        else:
            if extraction_mode == ExtractionMode.ADAPTIVE:
                last_kept_sig = _grayscale_signature(frame_path)
                last_kept_ts = ts
            selected_candidates.append((frame_path, ts))

    # Stage final frames into a fresh sibling dir then swap cleanly into artifacts/frames/{video_id}
    final_dir = ensure_confined_artifact_dir(artifacts_dir, "frames", video_id)
    staging_dir = temp_dir / "staged_frames"
    staging_dir.mkdir(parents=True, exist_ok=True)

    extracted: list[ExtractedFrameInfo] = []
    for kept_idx, (src_frame, ts) in enumerate(selected_candidates):
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Frame extraction cancelled by user.")

        width, height = _inspect_image_dimensions(src_frame)
        checksum = compute_file_sha256(src_frame, cancel_check=cancel_check)
        filename = f"frame_{kept_idx:06d}.jpg"
        staged_target = staging_dir / filename
        os.replace(src_frame, staged_target)

        extracted.append(
            ExtractedFrameInfo(
                frame_index=kept_idx,
                timestamp_sec=ts,
                extraction_mode=extraction_mode.value,
                width=width,
                height=height,
                relative_path=f"frames/{video_id}/{filename}",
                sha256_checksum=checksum,
                is_representative=True,
            )
        )

    # Clear previous frame files only once all new staged frames are verified ready
    for old_file in final_dir.glob("frame_*.jpg"):
        if old_file.is_file() and not old_file.is_symlink():
            old_file.unlink()
    for staged_file in sorted(staging_dir.glob("frame_*.jpg")):
        os.replace(staged_file, final_dir / staged_file.name)

    return FrameExtractionResult(
        frames=extracted,
        raw_candidate_count=raw_candidate_count,
        pruned_duplicate_count=pruned_count,
        effective_interval_seconds=raw_step,
        interval_clamped=interval_clamped,
    )


def extract_scene_keyframes(
    *,
    source_path: Path,
    video_id: str,
    artifacts_dir: Path,
    temp_dir: Path,
    planned_frames: list[tuple[str, float]],
    profile: ProcessingProfile,
    ffmpeg_bin: str | None = None,
    max_cpu_threads: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
) -> FrameExtractionResult:
    """Extract representative scene-linked keyframes via safe fast-seek FFmpeg with pruning.

    planned_frames is a list of (scene_id, timestamp_sec) targets ordered by time.
    """
    if not planned_frames:
        raise MediaProcessingError(
            "NO_FRAMES_EXTRACTED",
            "No target timestamps were planned for scene keyframe extraction.",
            retryable=False,
        )

    binary = resolve_ffmpeg_binary(ffmpeg_bin)
    threads = _clamp_threads(max_cpu_threads)
    limits = RESOURCE_PROFILES[profile.value]
    media_input = _media_input_arg(source_path)

    max_width = limits.max_frame_width
    max_height = int(round(max_width * 9 / 16))
    jpeg_quality = "2" if profile == ProcessingProfile.PERFORMANCE else "3"
    scale_filter = f"scale=w={max_width}:h={max_height}:force_original_aspect_ratio=decrease"

    raw_dir = temp_dir / "scene_raw_frames"
    raw_dir.mkdir(parents=True, exist_ok=True)
    stderr_log = temp_dir / "scene_frames_stderr.log"

    total_targets = len(planned_frames)
    captured: list[tuple[str, float, Path]] = []

    for idx, (scene_id, ts) in enumerate(planned_frames):
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Scene keyframe extraction cancelled by user.")

        out_path = raw_dir / f"cand_{idx:06d}.jpg"
        seek_candidates = [max(0.0, ts)]
        if ts > 0.25:
            seek_candidates.append(max(0.0, round(ts - 0.25, 3)))

        for seek_ts in seek_candidates:
            if out_path.exists():
                out_path.unlink()
            cmd = [
                binary,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-threads",
                str(threads),
                "-ss",
                f"{seek_ts:.3f}",
                "-i",
                media_input,
                "-frames:v",
                "1",
                "-vf",
                scale_filter,
                "-q:v",
                jpeg_quality,
                str(out_path),
            ]
            try:
                _run_ffmpeg_cancellable(
                    cmd,
                    stderr_log_path=stderr_log,
                    cancel_check=cancel_check,
                    timeout_sec=30.0,
                )
                if out_path.is_file() and out_path.stat().st_size > 0:
                    captured.append((scene_id, ts, out_path))
                    break
            except MediaProcessingError:
                continue

        if progress_callback is not None:
            pct = min(99.0, ((idx + 1) / total_targets) * 100.0)
            progress_callback(pct)

    if not captured:
        raise MediaProcessingError(
            "NO_FRAMES_EXTRACTED",
            "FFmpeg did not output any decodable representative frames for detected scenes.",
            retryable=False,
        )

    # Prune consecutive near-duplicate frames strictly INSIDE the same scene
    # (always keep at least 1 representative frame per scene, never prune across cuts).
    selected: list[tuple[str, float, Path]] = []
    pruned_count = 0
    last_sig_by_scene: dict[str, Image.Image] = {}

    for scene_id, ts, frame_path in captured:
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Scene keyframe extraction cancelled by user.")

        sig = _grayscale_signature(frame_path)
        prev_sig = last_sig_by_scene.get(scene_id)
        if prev_sig is not None and _frame_mad(prev_sig, sig) < _ADAPTIVE_DIFF_THRESHOLD:
            pruned_count += 1
            continue
        last_sig_by_scene[scene_id] = sig
        selected.append((scene_id, ts, frame_path))

    final_dir = ensure_confined_artifact_dir(artifacts_dir, "frames", video_id)
    staging_dir = temp_dir / "staged_scene_frames"
    staging_dir.mkdir(parents=True, exist_ok=True)

    extracted: list[ExtractedFrameInfo] = []
    for kept_idx, (scene_id, ts, src_frame) in enumerate(selected):
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Scene keyframe extraction cancelled by user.")

        width, height = _inspect_image_dimensions(src_frame)
        checksum = compute_file_sha256(src_frame, cancel_check=cancel_check)
        filename = f"frame_{kept_idx:06d}.jpg"
        staged_target = staging_dir / filename
        os.replace(src_frame, staged_target)

        extracted.append(
            ExtractedFrameInfo(
                frame_index=kept_idx,
                timestamp_sec=ts,
                extraction_mode=ExtractionMode.SCENE.value,
                width=width,
                height=height,
                relative_path=f"frames/{video_id}/{filename}",
                sha256_checksum=checksum,
                is_representative=True,
                scene_id=scene_id,
            )
        )

    for old_file in final_dir.glob("frame_*.jpg"):
        if old_file.is_file() and not old_file.is_symlink():
            old_file.unlink()
    for staged_file in sorted(staging_dir.glob("frame_*.jpg")):
        os.replace(staged_file, final_dir / staged_file.name)

    return FrameExtractionResult(
        frames=extracted,
        raw_candidate_count=len(captured),
        pruned_duplicate_count=pruned_count,
        effective_interval_seconds=0.0,
        interval_clamped=False,
    )


def generate_preview_proxy(
    *,
    source_path: Path,
    video_id: str,
    artifacts_dir: Path,
    temp_dir: Path,
    duration_seconds: float | None = None,
    source_video_codec: str | None = None,
    source_audio_codec: str | None = None,
    has_audio: bool = True,
    ffmpeg_bin: str | None = None,
    max_cpu_threads: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
) -> GeneratedAssetInfo:
    """Create a local web-playable 720p MP4 (or WebM fallback) preview proxy for MKV/AVI/etc."""
    binary = resolve_ffmpeg_binary(ffmpeg_bin)
    threads = _clamp_threads(max_cpu_threads)
    media_input = _media_input_arg(source_path)
    stderr_log = temp_dir / f"proxy_stderr_{video_id}.log"

    vcodec = (source_video_codec or "").lower()
    acodec = (source_audio_codec or "").lower()

    # Fast zero-transcode remux when container is MKV/MOV/AVI but codecs are already MP4-native
    can_fast_remux = vcodec in _NATIVE_MP4_VIDEO_CODECS and (
        not has_audio or acodec in _NATIVE_MP4_AUDIO_CODECS
    )

    if can_fast_remux:
        tmp_out = temp_dir / f"preview_{video_id}.mp4"
        cmd = [
            binary,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            str(threads),
            "-i",
            media_input,
            "-map",
            "0:v:0",
        ]
        if has_audio:
            cmd.extend(["-map", "0:a:0?", "-c:a", "copy"])
        else:
            cmd.append("-an")
        cmd.extend(["-c:v", "copy", "-movflags", "+faststart", "-progress", "pipe:1", str(tmp_out)])
        try:
            _run_ffmpeg_cancellable(
                cmd,
                stderr_log_path=stderr_log,
                duration_seconds=duration_seconds,
                cancel_check=cancel_check,
                progress_callback=progress_callback,
                timeout_sec=600.0,
            )
            if tmp_out.is_file() and tmp_out.stat().st_size > 0:
                return _finalize_preview_asset(
                    tmp_out=tmp_out,
                    video_id=video_id,
                    artifacts_dir=artifacts_dir,
                    ext="mp4",
                    mime_type="video/mp4",
                    cancel_check=cancel_check,
                )
        except MediaProcessingError:
            if tmp_out.exists():
                tmp_out.unlink()

    encoders = _available_encoders(binary)
    encoder_plans: list[tuple[str, str, list[str]]] = []
    if "libopenh264" in encoders:
        encoder_plans.append(
            ("mp4", "video/mp4", ["-c:v", "libopenh264", "-pix_fmt", "yuv420p", "-b:v", "1800k"])
        )
    if "libx264" in encoders:
        encoder_plans.append(
            (
                "mp4",
                "video/mp4",
                ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p"],
            )
        )
    if "h264_videotoolbox" in encoders:
        encoder_plans.append(
            (
                "mp4",
                "video/mp4",
                ["-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", "-b:v", "1800k"],
            )
        )
    if "libvpx-vp9" in encoders:
        encoder_plans.append(
            (
                "webm",
                "video/webm",
                [
                    "-c:v",
                    "libvpx-vp9",
                    "-deadline",
                    "realtime",
                    "-cpu-used",
                    "5",
                    "-crf",
                    "33",
                    "-b:v",
                    "0",
                ],
            )
        )
    elif "libvpx" in encoders:
        encoder_plans.append(
            ("webm", "video/webm", ["-c:v", "libvpx", "-deadline", "realtime", "-b:v", "1500k"])
        )

    if not encoder_plans:
        raise MediaProcessingError(
            "NO_WEB_ENCODER_AVAILABLE",
            "Local FFmpeg installation does not include a supported H.264 or VP8/VP9 encoder "
            "for preview proxy generation.",
            retryable=False,
        )

    last_error: MediaProcessingError | None = None
    scale_filter = (
        "scale='min(1280,iw)':'min(720,ih)':"
        "force_original_aspect_ratio=decrease:force_divisible_by=2"
    )

    for ext, mime_type, video_args in encoder_plans:
        tmp_out = temp_dir / f"preview_{video_id}.{ext}"
        if tmp_out.exists():
            tmp_out.unlink()

        cmd = [
            binary,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            str(threads),
            "-i",
            media_input,
            "-map",
            "0:v:0",
            "-vf",
            scale_filter,
            *video_args,
        ]
        if has_audio:
            audio_args = (
                ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "128k"]
                if ext == "mp4"
                else ["-map", "0:a:0?", "-c:a", "libopus", "-b:a", "96k"]
            )
            cmd.extend(audio_args)
        else:
            cmd.append("-an")

        if ext == "mp4":
            cmd.extend(["-movflags", "+faststart"])

        cmd.extend(["-progress", "pipe:1", str(tmp_out)])
        try:
            _run_ffmpeg_cancellable(
                cmd,
                stderr_log_path=stderr_log,
                duration_seconds=duration_seconds,
                cancel_check=cancel_check,
                progress_callback=progress_callback,
                timeout_sec=1800.0,
            )
            if tmp_out.is_file() and tmp_out.stat().st_size > 0:
                return _finalize_preview_asset(
                    tmp_out=tmp_out,
                    video_id=video_id,
                    artifacts_dir=artifacts_dir,
                    ext=ext,
                    mime_type=mime_type,
                    cancel_check=cancel_check,
                )
        except MediaProcessingError as exc:
            last_error = exc
            if tmp_out.exists():
                tmp_out.unlink()

    if last_error is not None:
        raise last_error
    raise MediaProcessingError(
        "PREVIEW_PROXY_FAILED",
        "Failed to generate a local playable preview proxy.",
        retryable=False,
    )


def _finalize_preview_asset(
    *,
    tmp_out: Path,
    video_id: str,
    artifacts_dir: Path,
    ext: str,
    mime_type: str,
    cancel_check: Callable[[], bool] | None = None,
) -> GeneratedAssetInfo:
    checksum = compute_file_sha256(tmp_out, cancel_check=cancel_check)
    file_size = tmp_out.stat().st_size
    target_dir = ensure_confined_artifact_dir(artifacts_dir, "previews", video_id)

    for stale in target_dir.glob("preview.*"):
        if stale.is_file() and not stale.is_symlink():
            stale.unlink()

    final_name = f"preview.{ext}"
    final_path = target_dir / final_name
    os.replace(tmp_out, final_path)

    return GeneratedAssetInfo(
        relative_path=f"previews/{video_id}/{final_name}",
        absolute_path=final_path,
        file_size_bytes=file_size,
        sha256_checksum=checksum,
        mime_type=mime_type,
        width=None,
        height=None,
    )
