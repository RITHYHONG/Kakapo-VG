#!/usr/bin/env python3
"""Strict build-time LGPLv2.1+ compliance gate for bundled FFmpeg, FFprobe, and fpcalc.

Hard-fails release builds if any staged FFmpeg/FFprobe binary contains GPL or non-free
configuration flags, or if macOS binaries link against non-system Homebrew dylibs.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import subprocess
from pathlib import Path

FORBIDDEN_FFMPEG_FLAGS: tuple[str, ...] = (
    "--enable-gpl",
    "--enable-nonfree",
    "--enable-libx264",
    "--enable-libx265",
    "--enable-libxvid",
    "--enable-libfdk-aac",
)

FORBIDDEN_MACOS_DYLIB_PREFIXES: tuple[str, ...] = (
    "/opt/homebrew/",
    "/usr/local/",
    "/opt/local/",
)

REQUIRED_WINDOWS_DLL_PREFIXES: tuple[str, ...] = (
    "avcodec-",
    "avformat-",
    "avutil-",
    "swscale-",
    "swresample-",
)


def audit_ffmpeg_version_output(tool_name: str, output: str) -> list[str]:
    """Return a list of LGPL compliance violations found in `ffmpeg/ffprobe -version` output."""
    violations: list[str] = []
    if not output.strip():
        return [f"{tool_name}: empty -version output."]

    lower = output.lower()
    for flag in FORBIDDEN_FFMPEG_FLAGS:
        if flag in lower:
            violations.append(f"{tool_name}: forbidden build flag detected ({flag}).")

    if re.search(r"license:\s*gpl", lower) or "gpl version" in lower:
        violations.append(f"{tool_name}: GPL license banner detected in output.")

    if "configuration:" not in lower:
        violations.append(f"{tool_name}: missing 'configuration:' line in -version output.")

    return violations


def audit_macos_otool_output(binary_label: str, otool_output: str) -> list[str]:
    """Verify macOS Mach-O binaries link only against macOS system libs or @loader_path."""
    violations: list[str] = []
    lines = otool_output.splitlines()[1:]  # skip header line
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        dep = stripped.split(" ", 1)[0]
        for forbidden in FORBIDDEN_MACOS_DYLIB_PREFIXES:
            if dep.startswith(forbidden):
                violations.append(
                    f"{binary_label}: links to non-portable host library '{dep}'."
                )
                break
        else:
            allowed = (
                dep.startswith("/usr/lib/")
                or dep.startswith("/System/Library/")
                or dep.startswith("@loader_path/")
                or dep.startswith("@executable_path/")
                or dep.startswith("@rpath/")
            )
            if not allowed:
                violations.append(
                    f"{binary_label}: unexpected absolute dynamic library path '{dep}'."
                )
    return violations


def verify_staged_bin_dir(bin_dir: Path, *, target_os: str | None = None) -> list[str]:
    """Verify all required LGPL binaries in `bin_dir` and return a list of violations."""
    resolved_os = target_os or ("windows" if platform.system().lower().startswith("win") else "macos")
    exe_suffix = ".exe" if resolved_os == "windows" else ""
    violations: list[str] = []

    for tool in ("ffmpeg", "ffprobe", "fpcalc"):
        tool_path = bin_dir / f"{tool}{exe_suffix}"
        if not tool_path.is_file():
            violations.append(f"Missing required staged binary: {tool_path}")
            continue

        proc = subprocess.run(  # noqa: S603
            [str(tool_path), "-version"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode != 0:
            violations.append(f"{tool}: exited with code {proc.returncode}: {output.strip()[:200]}")
            continue

        if tool in {"ffmpeg", "ffprobe"}:
            violations.extend(audit_ffmpeg_version_output(tool, output))
        elif "fpcalc" not in output.lower():
            violations.append(f"fpcalc: unexpected -version output: {output.strip()[:120]}")

    if resolved_os == "macos" and os.name == "posix":
        mach_o_targets = [
            bin_dir / "ffmpeg",
            bin_dir / "ffprobe",
            bin_dir / "fpcalc",
            *[p for p in sorted(bin_dir.glob("*.dylib")) if p.is_file() and not p.is_symlink()],
        ]
        for target in mach_o_targets:
            if not target.is_file():
                continue
            otool = subprocess.run(  # noqa: S603
                ["/usr/bin/otool", "-L", str(target)],
                capture_output=True,
                text=True,
                timeout=10.0,
                check=False,
            )
            if otool.returncode != 0:
                violations.append(f"otool -L failed for {target.name}: {otool.stderr.strip()}")
            else:
                violations.extend(audit_macos_otool_output(target.name, otool.stdout))

    if resolved_os == "windows":
        dll_names = [p.name.lower() for p in bin_dir.glob("*.dll")]
        for prefix in REQUIRED_WINDOWS_DLL_PREFIXES:
            if not any(name.startswith(prefix) for name in dll_names):
                violations.append(
                    f"Windows LGPL shared build missing expected '{prefix}*.dll' in {bin_dir}"
                )

    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify LGPLv2.1+ compliance of staged binaries.")
    parser.add_argument(
        "--bin-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "src-tauri" / "resources" / "bin",
    )
    parser.add_argument("--os", dest="target_os", choices=["macos", "windows"], default=None)
    args = parser.parse_args()

    violations = verify_staged_bin_dir(args.bin_dir.resolve(), target_os=args.target_os)
    if violations:
        print("LGPL COMPLIANCE GATE FAILED:", flush=True)
        for item in violations:
            print(f"  - {item}", flush=True)
        return 1

    print(f"LGPL COMPLIANCE GATE PASSED for {args.bin_dir.resolve()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
