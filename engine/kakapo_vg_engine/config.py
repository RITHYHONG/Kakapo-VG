"""Runtime configuration, resource profiles, and hardware/toolchain probing."""

from __future__ import annotations

import contextlib
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

SUPPORTED_VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
)

SUPPORTED_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".opus", ".wma"}
)

DEFAULT_SETTINGS: dict[str, tuple[str, Any]] = {
    "processing.profile": ("processing", "balanced"),
    "processing.max_memory_mb": ("processing", 2560),
    "processing.max_cpu_threads": ("processing", max(1, min(4, (os.cpu_count() or 2)))),
    "processing.hardware_acceleration": ("processing", "auto"),
    "processing.frame_interval_seconds": ("processing", 2.5),
    "processing.extraction_mode": ("processing", "scene"),
    "processing.scene_detector": ("processing", "adaptive"),
    "processing.scene_sensitivity": ("processing", "default"),
    "processing.min_scene_len_seconds": ("processing", 0.6),
    "processing.active_visual_model": ("processing", None),
    "storage.copy_imported_videos": ("storage", False),
    "storage.auto_clean_temp": ("storage", True),
    "privacy.online_discovery_enabled": ("privacy", False),
    "privacy.telemetry_enabled": ("privacy", False),
    "discovery.youtube_api_enabled": ("discovery", False),
    "discovery.acoustid_enabled": ("discovery", False),
    "ui.theme": ("ui", "dark"),
}


@dataclass(frozen=True)
class ProfileLimits:
    name: str
    target_peak_ram_mb: int
    frame_interval_seconds: float
    batch_size: int
    max_concurrent_jobs: int
    allow_hardware_acceleration: bool
    max_frame_width: int
    max_frames_per_video: int


RESOURCE_PROFILES: dict[str, ProfileLimits] = {
    "eco": ProfileLimits(
        name="eco",
        target_peak_ram_mb=1200,
        frame_interval_seconds=5.0,
        batch_size=4,
        max_concurrent_jobs=1,
        allow_hardware_acceleration=False,
        max_frame_width=960,
        max_frames_per_video=2000,
    ),
    "balanced": ProfileLimits(
        name="balanced",
        target_peak_ram_mb=2560,
        frame_interval_seconds=2.5,
        batch_size=8,
        max_concurrent_jobs=1,
        allow_hardware_acceleration=True,
        max_frame_width=1280,
        max_frames_per_video=4000,
    ),
    "performance": ProfileLimits(
        name="performance",
        target_peak_ram_mb=4096,
        frame_interval_seconds=1.0,
        batch_size=16,
        max_concurrent_jobs=2,
        allow_hardware_acceleration=True,
        max_frame_width=1280,
        max_frames_per_video=8000,
    ),
}


@dataclass
class EngineConfig:
    data_dir: Path
    auth_token: str
    host: str = "127.0.0.1"
    port: int = 0
    parent_pid: int | None = None
    ffmpeg_bin: str | None = None
    ffprobe_bin: str | None = None
    fpcalc_bin: str | None = None
    allow_test_client: bool = False
    _allowed_hosts: set[str] = field(default_factory=set)

    @property
    def db_dir(self) -> Path:
        return self.data_dir / "db"

    @property
    def db_path(self) -> Path:
        return self.db_dir / "kakapo_vg.db"

    @property
    def backup_dir(self) -> Path:
        return self.db_dir / "backups"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def temp_dir(self) -> Path:
        return self.data_dir / "temp"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_directories(self) -> None:
        for directory in (
            self.data_dir,
            self.db_dir,
            self.backup_dir,
            self.backup_dir / "indexes",
            self.artifacts_dir,
            self.artifacts_dir / "thumbnails",
            self.artifacts_dir / "frames",
            self.artifacts_dir / "previews",
            self.artifacts_dir / "embeddings",
            self.artifacts_dir / "indexes",
            self.artifacts_dir / "reports",
            self.models_dir,
            self.models_dir / "cache",
            self.temp_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                with contextlib.suppress(OSError):
                    os.chmod(directory, 0o700)


def _probe_binary_version(binary_name: str, override: str | None = None) -> dict[str, Any]:
    resolved = override or shutil.which(binary_name)
    if not resolved:
        return {"available": False, "path": None, "version": None, "gpl_enabled": None}

    try:
        proc = subprocess.run(  # noqa: S603
            [resolved, "-version"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"available": False, "path": resolved, "version": None, "gpl_enabled": None}

    output = proc.stdout or proc.stderr or ""
    first_line = output.splitlines()[0].strip() if output.splitlines() else None
    gpl_enabled = "--enable-gpl" in output if output else None
    return {
        "available": proc.returncode == 0,
        "path": resolved,
        "version": first_line,
        "gpl_enabled": gpl_enabled,
    }


def detect_hardware(
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    fpcalc_bin: str | None = None,
) -> dict[str, Any]:
    """Detect local OS, CPU, memory, ONNX EPs (when installed), and FFmpeg status."""
    vm = psutil.virtual_memory()
    total_ram_mb = int(vm.total // (1024 * 1024))
    available_ram_mb = int(vm.available // (1024 * 1024))

    system_name = platform.system()
    machine = platform.machine()

    execution_providers: list[str] = ["CPUExecutionProvider"]
    onnxruntime_installed = False
    try:
        import onnxruntime as ort

        with contextlib.suppress(Exception):
            ort.disable_telemetry_events()
        onnxruntime_installed = True
        local_provider_allowlist = {
            "CoreMLExecutionProvider",
            "DmlExecutionProvider",
            "CUDAExecutionProvider",
            "ROCMExecutionProvider",
            "OpenVINOExecutionProvider",
            "CPUExecutionProvider",
        }
        detected = [p for p in ort.get_available_providers() if p in local_provider_allowlist]
        execution_providers = detected or ["CPUExecutionProvider"]
    except ImportError:
        pass

    recommended_profile = "eco" if total_ram_mb <= 6144 else "balanced"
    if total_ram_mb >= 16384:
        recommended_profile = "balanced"

    ffmpeg_info = _probe_binary_version("ffmpeg", ffmpeg_bin)
    ffprobe_info = _probe_binary_version("ffprobe", ffprobe_bin)
    fpcalc_info = _probe_binary_version("fpcalc", fpcalc_bin)

    return {
        "os": system_name,
        "os_release": platform.release(),
        "architecture": machine,
        "python_version": platform.python_version(),
        "cpu_physical_cores": psutil.cpu_count(logical=False) or 1,
        "cpu_logical_cores": psutil.cpu_count(logical=True) or 1,
        "total_ram_mb": total_ram_mb,
        "available_ram_mb": available_ram_mb,
        "constrained_memory": total_ram_mb <= 8192,
        "recommended_profile": recommended_profile,
        "onnxruntime_installed": onnxruntime_installed,
        "available_execution_providers": execution_providers,
        "ffmpeg": ffmpeg_info,
        "ffprobe": ffprobe_info,
        "fpcalc": fpcalc_info,
    }
