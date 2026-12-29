"""Safe offline audio stream probing and FFmpeg 11,025 Hz mono PCM extraction."""

from __future__ import annotations

import json
import mimetypes
import subprocess
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kakapo_vg_engine.media.ffmpeg import (
    MediaProcessingError,
    _clamp_threads,
    _media_input_arg,
    _run_ffmpeg_cancellable,
    resolve_ffmpeg_binary,
)
from kakapo_vg_engine.media.ffprobe import _parse_float, _parse_int, _resolve_ffprobe_binary

NORMALIZED_SAMPLE_RATE = 11025
NORMALIZED_CHANNELS = 1


class AudioProcessingError(RuntimeError):
    """Structured error raised when local audio probing, extraction, or fingerprinting fails."""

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
class ProbedAudioInfo:
    container_format: str | None
    mime_type: str | None
    duration_seconds: float | None
    audio_codec: str
    sample_rate: int | None
    channels: int | None
    bitrate_bps: int | None
    audio_stream_count: int
    tags: dict[str, str] = field(default_factory=dict)


def probe_audio_file(
    path: Path,
    *,
    ffprobe_bin: str | None = None,
    timeout_sec: float = 30.0,
) -> ProbedAudioInfo:
    """Validate that a local file contains a decodable audio stream via FFprobe."""
    try:
        binary = _resolve_ffprobe_binary(ffprobe_bin)
    except Exception as exc:  # noqa: BLE001
        raise AudioProcessingError(
            "FFPROBE_NOT_FOUND",
            "FFprobe executable was not found. Install FFmpeg/FFprobe to inspect audio files.",
            retryable=False,
        ) from exc

    media_input = f"file:{path.resolve().as_posix()}"
    cmd = [
        binary,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "--",
        media_input,
    ]

    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioProcessingError(
            "AUDIO_PROBE_TIMEOUT",
            "Timed out while inspecting the audio file with FFprobe.",
            retryable=True,
        ) from exc
    except OSError as exc:
        raise AudioProcessingError(
            "FFPROBE_EXECUTION_ERROR",
            "Failed to launch FFprobe for audio validation.",
            retryable=True,
        ) from exc

    if proc.returncode != 0:
        raise AudioProcessingError(
            "INVALID_AUDIO_FILE",
            "The selected file could not be decoded as a valid audio container.",
            retryable=False,
            details={"ffprobe_exit_code": proc.returncode},
        )

    try:
        payload: dict[str, Any] = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise AudioProcessingError(
            "INVALID_AUDIO_FILE",
            "FFprobe returned unreadable metadata for the selected audio file.",
            retryable=False,
        ) from exc

    streams: list[dict[str, Any]] = payload.get("streams") or []
    fmt: dict[str, Any] = payload.get("format") or {}
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not audio_streams:
        raise AudioProcessingError(
            "NO_AUDIO_STREAM",
            "The selected file does not contain a valid decodable audio stream.",
            retryable=False,
        )

    primary = audio_streams[0]
    audio_codec = str(primary.get("codec_name") or "").strip().lower()
    if not audio_codec:
        raise AudioProcessingError(
            "INVALID_AUDIO_FILE",
            "Audio stream codec could not be determined.",
            retryable=False,
        )

    duration_seconds = _parse_float(fmt.get("duration")) or _parse_float(primary.get("duration"))
    if duration_seconds is not None and duration_seconds <= 0.0:
        raise AudioProcessingError(
            "INVALID_AUDIO_FILE",
            "Audio stream reports zero duration.",
            retryable=False,
        )

    sample_rate = _parse_int(primary.get("sample_rate"))
    channels = _parse_int(primary.get("channels"))
    bitrate_bps = _parse_int(fmt.get("bit_rate")) or _parse_int(primary.get("bit_rate"))
    format_name = str(fmt.get("format_name") or "").strip().lower() or None

    raw_tags = fmt.get("tags") or {}
    sanitized_tags: dict[str, str] = {}
    if isinstance(raw_tags, dict):
        for k, v in list(raw_tags.items())[:32]:
            sanitized_tags[str(k)[:64].lower()] = str(v)[:256]

    guessed_mime, _ = mimetypes.guess_type(path.name)

    return ProbedAudioInfo(
        container_format=format_name,
        mime_type=guessed_mime,
        duration_seconds=round(duration_seconds, 3) if duration_seconds is not None else None,
        audio_codec=audio_codec,
        sample_rate=sample_rate,
        channels=channels,
        bitrate_bps=bitrate_bps,
        audio_stream_count=len(audio_streams),
        tags=sanitized_tags,
    )


def extract_normalized_mono_wav(
    source_path: Path,
    output_wav_path: Path,
    *,
    stderr_log_path: Path,
    duration_seconds: float | None = None,
    ffmpeg_bin: str | None = None,
    max_cpu_threads: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
    timeout_sec: float = 900.0,
) -> float:
    """Decode any local audio/video input to ephemeral 11,025 Hz mono 16-bit PCM WAV.

    Returns the exact decoded WAV duration in seconds.
    """
    try:
        binary = resolve_ffmpeg_binary(ffmpeg_bin)
    except MediaProcessingError as exc:
        raise AudioProcessingError(
            exc.code, exc.message, retryable=exc.retryable, details=exc.details
        ) from exc

    threads = _clamp_threads(max_cpu_threads)
    output_wav_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        binary,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        str(threads),
        "-i",
        _media_input_arg(source_path),
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        str(NORMALIZED_CHANNELS),
        "-ar",
        str(NORMALIZED_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        "-progress",
        "pipe:1",
        str(output_wav_path),
    ]

    try:
        _run_ffmpeg_cancellable(
            cmd,
            stderr_log_path=stderr_log_path,
            duration_seconds=duration_seconds,
            cancel_check=cancel_check,
            progress_callback=progress_callback,
            timeout_sec=timeout_sec,
        )
    except MediaProcessingError as exc:
        raise AudioProcessingError(
            exc.code,
            "FFmpeg failed to extract a normalized mono audio stream.",
            retryable=exc.retryable,
            details=exc.details,
        ) from exc

    if not output_wav_path.is_file() or output_wav_path.stat().st_size <= 44:
        raise AudioProcessingError(
            "NO_AUDIO_SAMPLES",
            "FFmpeg produced no decodable audio samples for this file.",
            retryable=False,
        )

    try:
        with wave.open(str(output_wav_path), "rb") as wf:
            frame_count = wf.getnframes()
            rate = wf.getframerate()
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
    except (wave.Error, OSError) as exc:
        raise AudioProcessingError(
            "INVALID_NORMALIZED_WAV",
            "Normalized temporary PCM WAV could not be opened.",
            retryable=True,
        ) from exc

    if frame_count <= 0 or rate != NORMALIZED_SAMPLE_RATE or channels != 1 or sample_width != 2:
        raise AudioProcessingError(
            "INVALID_NORMALIZED_WAV",
            "Normalized temporary audio did not match 11,025 Hz mono 16-bit PCM format.",
            retryable=False,
        )

    return round(frame_count / float(rate), 3)
