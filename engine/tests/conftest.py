"""Shared pytest fixtures for Kakapo VG local processing engine tests."""

from __future__ import annotations

import secrets
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kakapo_vg_engine.api.app import EngineRuntime, create_engine_app
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.security.auth import CORRELATION_ID_HEADER, REQUEST_ID_HEADER, TOKEN_HEADER


def generate_test_video(
    output_path: Path,
    *,
    duration: float = 1.5,
    width: int = 320,
    height: int = 180,
    fps: int = 24,
    include_audio: bool = True,
    video_codec: str = "libx264",
    audio_codec: str = "aac",
) -> Path:
    """Create a tiny real decodable video file using local FFmpeg for deterministic testing."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is required for media fixtures")

    cmd: list[str] = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration}:size={width}x{height}:rate={fps}",
    ]
    if include_audio:
        cmd.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={duration}",
            ]
        )

    cmd.extend(["-c:v", video_codec, "-pix_fmt", "yuv420p"])
    if include_audio:
        cmd.extend(["-c:a", audio_codec, "-shortest"])
    else:
        cmd.append("-an")

    cmd.append(str(output_path))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20.0)
    assert proc.returncode == 0, f"FFmpeg failed: {proc.stderr}"
    return output_path


@pytest.fixture
def auth_token() -> str:
    return secrets.token_hex(32)


@pytest.fixture
def engine_runtime(tmp_path: Path, auth_token: str) -> Iterator[EngineRuntime]:
    config = EngineConfig(
        data_dir=tmp_path / "kakapo_vg_data",
        auth_token=auth_token,
        allow_test_client=True,
    )
    runtime = create_engine_app(config)
    yield runtime
    runtime.job_worker.shutdown(wait=True)
    runtime.db_engine.dispose()


@pytest.fixture
def auth_headers(auth_token: str) -> dict[str, str]:
    return {
        TOKEN_HEADER: auth_token,
        REQUEST_ID_HEADER: "test-req-001",
        CORRELATION_ID_HEADER: "test-corr-001",
    }


@pytest.fixture
def api_client(engine_runtime: EngineRuntime) -> Iterator[TestClient]:
    with TestClient(engine_runtime.app) as client:
        yield client


@pytest.fixture(scope="session")
def sample_media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    media_dir = tmp_path_factory.mktemp("kakapo_vg_media")
    generate_test_video(media_dir / "sample_av.mp4", duration=1.5, width=320, height=180)
    generate_test_video(
        media_dir / "sample_silent.mkv",
        duration=1.0,
        width=160,
        height=120,
        include_audio=False,
    )
    generate_test_video(
        media_dir / "sample_clip.webm",
        duration=1.0,
        width=320,
        height=180,
        video_codec="libvpx",
        audio_codec="libopus",
    )
    # Malicious-looking leading dash filename to verify argument injection safety
    generate_test_video(media_dir / "-injected-flag.mp4", duration=1.0, width=160, height=90)
    # Spoofed extension: plain text masquerading as MP4
    (media_dir / "spoofed_text.mp4").write_text("not actually a video file", encoding="utf-8")
    # Corrupted binary garbage
    (media_dir / "corrupted.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42\xff\xfe\xfd" * 32)
    # Empty file
    (media_dir / "empty.mp4").write_bytes(b"")
    return media_dir
