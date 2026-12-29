# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build specification for the Kakapo VG local engine sidecar.

Produces a self-contained directory bundle (`dist/kakapo-vg-engine/`) suitable for
Tauri 2 `bundle.resources` packaging on macOS Apple Silicon (arm64) and Windows (x64)
without per-launch /tmp extraction or Gatekeeper onefile decompression penalties.
"""

from __future__ import annotations

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
ENGINE_DIR = SPEC_DIR.parent
ENTRY_SCRIPT = ENGINE_DIR / "kakapo_vg_engine" / "__main__.py"

datas: list[tuple[str, str]] = [
    (str(ENGINE_DIR / "alembic"), "alembic"),
    (str(ENGINE_DIR / "alembic.ini"), "."),
]
binaries: list[tuple[str, str]] = []
hiddenimports: list[str] = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "sqlalchemy.dialects.sqlite",
    "sqlalchemy.sql.default_comparator",
    "alembic.runtime.migration",
    "alembic.script",
    "scenedetect.detectors",
    "scenedetect.backends.opencv",
    "reportlab.graphics.barcode",
    "reportlab.platypus",
]

# Collect native libraries and dynamic package metadata cleanly
for pkg in ("onnxruntime", "usearch", "cv2", "PIL", "reportlab", "scenedetect"):
    pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
    datas.extend(pkg_datas)
    binaries.extend(pkg_bins)
    hiddenimports.extend(pkg_hidden)

hiddenimports.extend(collect_submodules("kakapo_vg_engine"))
hiddenimports.extend(collect_submodules("pydantic"))

excludes = [
    "tkinter",
    "_tkinter",
    "matplotlib",
    "pytest",
    "mypy",
    "ruff",
    "onnx",
    "IPython",
    "jupyter",
    "PyQt5",
    "PyQt6",
    "PySide6",
]

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(ENGINE_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="kakapo-vg-engine",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # Never UPX-pack macOS Hardened Runtime or Windows Authenticode binaries
    console=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="kakapo-vg-engine",
)
