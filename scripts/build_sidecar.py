#!/usr/bin/env python3
"""Freeze the Kakapo VG Python 3.12 engine into a PyInstaller --onedir bundle.

Stages the resulting sidecar directory into `src-tauri/resources/sidecar/kakapo-vg-engine/`
ready for Tauri 2 resource bundling (`src-tauri/tauri.release.conf.json`).
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = REPO_ROOT / "engine"
SPEC_PATH = ENGINE_DIR / "packaging" / "kakapo_vg_engine.spec"
DEFAULT_STAGE_DIR = REPO_ROOT / "src-tauri" / "resources" / "sidecar" / "kakapo-vg-engine"


def build_sidecar(stage_dir: Path, *, skip_sync: bool = False) -> Path:
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise RuntimeError("`uv` was not found on PATH. Install uv to build the sidecar.")

    if not skip_sync:
        sync_cmd = [uv_bin, "sync", "--python", "3.12", "--extra", "packaging"]
        print("Running:", " ".join(sync_cmd), flush=True)
        subprocess.run(sync_cmd, cwd=ENGINE_DIR, check=True)  # noqa: S603

    dist_dir = ENGINE_DIR / "dist"
    work_dir = ENGINE_DIR / "build" / "pyinstaller"
    config_dir = work_dir / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    pyinstaller_env = os.environ.copy()
    pyinstaller_env["PYINSTALLER_CONFIG_DIR"] = str(config_dir)

    pyinstaller_cmd = [
        uv_bin,
        "run",
        "--offline",
        "--extra",
        "packaging",
        "pyinstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        str(SPEC_PATH),
    ]
    print("Running:", " ".join(pyinstaller_cmd), flush=True)
    subprocess.run(pyinstaller_cmd, cwd=ENGINE_DIR, env=pyinstaller_env, check=True)  # noqa: S603

    built_dir = dist_dir / "kakapo-vg-engine"
    exe_name = "kakapo-vg-engine.exe" if os.name == "nt" else "kakapo-vg-engine"
    built_exe = built_dir / exe_name
    if not built_exe.is_file():
        raise FileNotFoundError(f"Expected frozen sidecar executable not found: {built_exe}")

    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(built_dir, stage_dir, symlinks=True)

    staged_exe = stage_dir / exe_name
    if os.name != "nt":
        mode = staged_exe.stat().st_mode
        staged_exe.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    total_bytes = sum(p.stat().st_size for p in stage_dir.rglob("*") if p.is_file() and not p.is_symlink())
    print(
        f"Staged frozen sidecar: {staged_exe} ({total_bytes / (1024 * 1024):.1f} MiB total)",
        flush=True,
    )
    return staged_exe


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and stage the Kakapo VG PyInstaller sidecar.")
    parser.add_argument(
        "--stage-dir",
        type=Path,
        default=DEFAULT_STAGE_DIR,
        help="Destination directory for staged --onedir bundle.",
    )
    parser.add_argument(
        "--skip-sync",
        action="store_true",
        help="Skip `uv sync --extra packaging` when environment is already synced.",
    )
    args = parser.parse_args()
    build_sidecar(args.stage_dir.resolve(), skip_sync=args.skip_sync)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
