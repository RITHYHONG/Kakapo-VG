"""Runtime configuration, resource profiles, and hardware/toolchain probing."""

from __future__ import annotations

import contextlib
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

_TOOL_ENV_OVERRIDES: dict[str, str] = {
    "ffmpeg": "KAKAPO_VG_FFMPEG_BIN",
    "ffprobe": "KAKAPO_VG_FFPROBE_BIN",
    "fpcalc": "KAKAPO_VG_FPCALC_BIN",
}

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


def resolve_tool_binary(
    binary_name: str,
    override: str | None = None,
) -> tuple[str | None, str]:
    """Resolve an external media/audio CLI binary and report its provenance source.

    Precedence (ADR-006 LGPL user-replaceability):
    1. User environment variable override (`KAKAPO_VG_FFMPEG_BIN`, etc.) if regular file.
    2. Explicit path supplied by the host bootstrap payload if regular file.
    3. Bundled `bin/` sibling relative to a frozen PyInstaller executable.
    4. System `PATH` lookup via `shutil.which`.
    """
    exe_suffix = ".exe" if os.name == "nt" else ""
    env_var = _TOOL_ENV_OVERRIDES.get(binary_name)
    if env_var:
        env_raw = os.environ.get(env_var, "").strip()
        if env_raw:
            env_path = Path(env_raw).expanduser()
            if env_path.is_file():
                return str(env_path.resolve()), "user_override"

    if override:
        explicit_path = Path(override).expanduser()
        if explicit_path.is_file():
            resolved_explicit = explicit_path.resolve()
            parts_lower = {p.lower() for p in resolved_explicit.parts}
            source = "bundled" if "bin" in parts_lower or "resources" in parts_lower else "explicit"
            return str(resolved_explicit), source
        which_override = shutil.which(override)
        if which_override:
            return which_override, "explicit"
        return None, "unavailable"

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # Layout: <resources>/sidecar/kakapo-vg-engine/kakapo-vg-engine -> <resources>/bin/<tool>
        for candidate in (
            exe_dir / "bin" / f"{binary_name}{exe_suffix}",
            exe_dir.parent / "bin" / f"{binary_name}{exe_suffix}",
            exe_dir.parent.parent / "bin" / f"{binary_name}{exe_suffix}",
        ):
            if candidate.is_file():
                return str(candidate.resolve()), "bundled"

    found = shutil.which(binary_name)
    if found:
        return found, "system_path"

    return None, "unavailable"


def _probe_binary_version(binary_name: str, override: str | None = None) -> dict[str, Any]:
    resolved, source = resolve_tool_binary(binary_name, override)
    if not resolved:
        return {
            "available": False,
            "path": None,
            "version": None,
            "gpl_enabled": None,
            "nonfree_enabled": None,
            "lgpl_compliant": None,
            "source": source,
        }

    try:
        proc = subprocess.run(  # noqa: S603
            [resolved, "-version"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {
            "available": False,
            "path": resolved,
            "version": None,
            "gpl_enabled": None,
            "nonfree_enabled": None,
            "lgpl_compliant": None,
            "source": source,
        }

    output = proc.stdout or proc.stderr or ""
    first_line = output.splitlines()[0].strip() if output.splitlines() else None
    available = proc.returncode == 0
    if binary_name in {"ffmpeg", "ffprobe"}:
        gpl_enabled: bool | None = "--enable-gpl" in output if output else None
        nonfree_enabled: bool | None = "--enable-nonfree" in output if output else None
        lgpl_compliant: bool | None = (
            available and gpl_enabled is False and nonfree_enabled is False
            if gpl_enabled is not None and nonfree_enabled is not None
            else None
        )
    else:
        gpl_enabled = None
        nonfree_enabled = None
        lgpl_compliant = available if available else None

    return {
        "available": available,
        "path": resolved,
        "version": first_line,
        "gpl_enabled": gpl_enabled,
        "nonfree_enabled": nonfree_enabled,
        "lgpl_compliant": lgpl_compliant,
        "source": source,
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
        "bundled_mode": bool(getattr(sys, "frozen", False)),
        "ffmpeg": ffmpeg_info,
        "ffprobe": ffprobe_info,
        "fpcalc": fpcalc_info,
    }
