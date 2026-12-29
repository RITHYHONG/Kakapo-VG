"""Safe FFprobe subprocess media validation and technical metadata extraction."""

from __future__ import annotations

import json
import mimetypes
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from kakapo_vg_engine.config import resolve_tool_binary

# Formats accepted as decodable video containers (never rely on file extension alone).
_IMAGE_ONLY_CODECS: frozenset[str] = frozenset({"png", "mjpeg", "bmp", "gif", "webp", "tiff"})


class MediaValidationError(ValueError):
    """Raised when FFprobe rejects a file as unsupported, corrupted, or lacking video."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class ProbedMediaInfo:
    container_format: str | None
    mime_type: str | None
    duration_seconds: float | None
    width: int
    height: int
    fps: float | None
    video_codec: str
    video_profile: str | None
    pixel_format: str | None
    audio_codec: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    bitrate_bps: int | None
    stream_count: int
    video_stream_count: int
    audio_stream_count: int
    has_audio: bool
    creation_time_utc: str | None
    ffprobe_version: str | None
    tags: dict[str, str] = field(default_factory=dict)


def _parse_fps(raw_rate: str | None) -> float | None:
    if not raw_rate or raw_rate in {"0/0", "N/A"}:
        return None
    try:
        frac = Fraction(raw_rate)
        if frac.denominator == 0 or frac.numerator <= 0:
            return None
        val = float(frac)
        return round(val, 4) if 0.0 < val <= 1000.0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _parse_float(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        value = float(raw)
        return value if value >= 0.0 else None
    except (TypeError, ValueError):
        return None


def _parse_int(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        value = int(float(raw))
        return value if value >= 0 else None
    except (TypeError, ValueError):
        return None


def _resolve_ffprobe_binary(ffprobe_bin: str | None = None) -> str:
    resolved, _ = resolve_tool_binary("ffprobe", ffprobe_bin)
    if not resolved:
        raise MediaValidationError(
            "FFPROBE_NOT_FOUND",
            "FFprobe executable was not found. Install FFprobe/FFmpeg to import videos.",
        )
    return resolved


def _get_ffprobe_version(ffprobe_bin: str) -> str | None:
    try:
        proc = subprocess.run(  # noqa: S603
            [ffprobe_bin, "-version"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def probe_video_file(
    path: Path,
    *,
    ffprobe_bin: str | None = None,
    timeout_sec: float = 30.0,
) -> ProbedMediaInfo:
    """Validate actual container & video streams via FFprobe (never shell=True)."""
    binary = _resolve_ffprobe_binary(ffprobe_bin)

    # Prefix with 'file:' so FFprobe never treats filenames containing ':' or '-' as URLs/flags.
    media_input = f"file:{path.as_posix()}"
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
        raise MediaValidationError(
            "MEDIA_PROBE_TIMEOUT",
            "Timed out while inspecting the media file with FFprobe.",
        ) from exc
    except OSError as exc:
        raise MediaValidationError(
            "FFPROBE_EXECUTION_ERROR",
            "Failed to launch FFprobe for media validation.",
        ) from exc

    if proc.returncode != 0:
        raise MediaValidationError(
            "INVALID_MEDIA_FILE",
            "The selected file could not be decoded as a valid media container.",
            details={"ffprobe_exit_code": proc.returncode},
        )

    try:
        payload: dict[str, Any] = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaValidationError(
            "INVALID_MEDIA_FILE",
            "FFprobe returned unreadable media metadata for the selected file.",
        ) from exc

    streams: list[dict[str, Any]] = payload.get("streams") or []
    fmt: dict[str, Any] = payload.get("format") or {}

    video_streams = [
        s
        for s in streams
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
    ]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

    if not video_streams:
        raise MediaValidationError(
            "INVALID_MEDIA_FILE",
            "The selected file does not contain a valid decodable video stream.",
            details={"reason": "no_video_stream"},
        )

    primary_video = video_streams[0]
    video_codec = str(primary_video.get("codec_name") or "").strip().lower()
    format_name = str(fmt.get("format_name") or "").strip().lower() or None

    # Reject single still images disguised as videos (e.g. PNG/JPEG renamed .mp4)
    if (
        video_codec in _IMAGE_ONLY_CODECS
        and format_name
        and ("pipe" in format_name or "image2" in format_name or format_name.endswith("_pipe"))
    ):
        raise MediaValidationError(
            "INVALID_MEDIA_FILE",
            "The selected file appears to be a static image rather than a video container.",
            details={"reason": "static_image_rejected", "codec": video_codec},
        )

    width = _parse_int(primary_video.get("width")) or 0
    height = _parse_int(primary_video.get("height")) or 0
    if width <= 0 or height <= 0 or not video_codec:
        raise MediaValidationError(
            "INVALID_MEDIA_FILE",
            "Video stream dimensions or codec are invalid or corrupted.",
            details={"reason": "invalid_video_dimensions"},
        )

    duration_seconds = _parse_float(fmt.get("duration")) or _parse_float(
        primary_video.get("duration")
    )
    fps = _parse_fps(primary_video.get("avg_frame_rate")) or _parse_fps(
        primary_video.get("r_frame_rate")
    )
    bitrate_bps = _parse_int(fmt.get("bit_rate")) or _parse_int(primary_video.get("bit_rate"))

    primary_audio = audio_streams[0] if audio_streams else None
    audio_codec = (
        str(primary_audio.get("codec_name")).strip().lower()
        if primary_audio and primary_audio.get("codec_name")
        else None
    )
    audio_sample_rate = _parse_int(primary_audio.get("sample_rate")) if primary_audio else None
    audio_channels = _parse_int(primary_audio.get("channels")) if primary_audio else None

    raw_tags = fmt.get("tags") or {}
    sanitized_tags: dict[str, str] = {}
    if isinstance(raw_tags, dict):
        for k, v in list(raw_tags.items())[:32]:
            sanitized_tags[str(k)[:64]] = str(v)[:256]

    creation_time = sanitized_tags.get("creation_time") or sanitized_tags.get("CREATION_TIME")
    guessed_mime, _ = mimetypes.guess_type(path.name)

    return ProbedMediaInfo(
        container_format=format_name,
        mime_type=guessed_mime,
        duration_seconds=round(duration_seconds, 3) if duration_seconds is not None else None,
        width=width,
        height=height,
        fps=fps,
        video_codec=video_codec,
        video_profile=str(primary_video.get("profile")) if primary_video.get("profile") else None,
        pixel_format=str(primary_video.get("pix_fmt")) if primary_video.get("pix_fmt") else None,
        audio_codec=audio_codec,
        audio_sample_rate=audio_sample_rate,
        audio_channels=audio_channels,
        bitrate_bps=bitrate_bps,
        stream_count=len(streams),
        video_stream_count=len(video_streams),
        audio_stream_count=len(audio_streams),
        has_audio=len(audio_streams) > 0,
        creation_time_utc=creation_time,
        ffprobe_version=_get_ffprobe_version(binary),
        tags=sanitized_tags,
    )
