"""M10 release readiness tests: frozen sidecar resolution, LGPL gate, and SBOM/notices."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from kakapo_vg_engine.config import detect_hardware, resolve_tool_binary
from kakapo_vg_engine.db.engine import resolve_alembic_dir

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_resolve_alembic_dir_handles_dev_and_frozen_meipass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev_dir = resolve_alembic_dir()
    assert (dev_dir / "env.py").is_file()

    fake_meipass = tmp_path / "meipass"
    fake_alembic = fake_meipass / "alembic"
    fake_alembic.mkdir(parents=True)
    (fake_alembic / "env.py").write_text("# frozen alembic env\n", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)

    assert resolve_alembic_dir() == fake_alembic


def test_resolve_tool_binary_precedence_and_user_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_ffmpeg = tmp_path / "custom_ffmpeg"
    user_ffmpeg.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    bundled_dir = tmp_path / "resources" / "bin"
    bundled_dir.mkdir(parents=True)
    bundled_ffmpeg = bundled_dir / "ffmpeg"
    bundled_ffmpeg.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    # 1. Explicit bundled binary resolves as "bundled" when no env override is set
    monkeypatch.delenv("KAKAPO_VG_FFMPEG_BIN", raising=False)
    resolved_path, source = resolve_tool_binary("ffmpeg", str(bundled_ffmpeg))
    assert resolved_path == str(bundled_ffmpeg.resolve())
    assert source == "bundled"

    # 2. User env override takes strict precedence (ADR-006 LGPL user replaceability)
    monkeypatch.setenv("KAKAPO_VG_FFMPEG_BIN", str(user_ffmpeg))
    override_path, override_source = resolve_tool_binary("ffmpeg", str(bundled_ffmpeg))
    assert override_path == str(user_ffmpeg.resolve())
    assert override_source == "user_override"

    # 3. Directory paths in env override are rejected safely
    monkeypatch.setenv("KAKAPO_VG_FFMPEG_BIN", str(tmp_path))
    fallback_path, fallback_source = resolve_tool_binary("ffmpeg", str(bundled_ffmpeg))
    assert fallback_path == str(bundled_ffmpeg.resolve())
    assert fallback_source == "bundled"


def test_detect_hardware_exposes_lgpl_and_bundled_fields() -> None:
    hw: dict[str, Any] = detect_hardware()
    assert "bundled_mode" in hw
    assert hw["bundled_mode"] is False
    for key in ("ffmpeg", "ffprobe", "fpcalc"):
        assert "source" in hw[key]
        assert "lgpl_compliant" in hw[key]
        assert "nonfree_enabled" in hw[key]


def test_lgpl_compliance_gate_accepts_lgpl_and_rejects_gpl_and_homebrew() -> None:
    import verify_lgpl_binaries as gate

    clean_ffmpeg = (
        "ffmpeg version 7.1.1 Copyright (c) 2000-2025 the FFmpeg developers\n"
        "built with Apple clang version 16.0.0\n"
        "configuration: --disable-gpl --disable-nonfree --enable-shared "
        "--enable-videotoolbox --enable-audiotoolbox\n"
        "libavutil      59. 39.100 / 59. 39.100\n"
    )
    assert gate.audit_ffmpeg_version_output("ffmpeg", clean_ffmpeg) == []

    gpl_ffmpeg = (
        "ffmpeg version 9.0.1\n"
        "configuration: --prefix=/opt/homebrew --enable-gpl --enable-libx264\n"
    )
    gpl_violations = gate.audit_ffmpeg_version_output("ffmpeg", gpl_ffmpeg)
    assert any("--enable-gpl" in v for v in gpl_violations)
    assert any("--enable-libx264" in v for v in gpl_violations)

    nonfree_ffmpeg = "ffmpeg version 7.1.1\nconfiguration: --enable-nonfree --enable-libfdk-aac\n"
    nonfree_violations = gate.audit_ffmpeg_version_output("ffmpeg", nonfree_ffmpeg)
    assert any("--enable-nonfree" in v for v in nonfree_violations)

    clean_otool = (
        "ffmpeg:\n"
        "\t@loader_path/libavcodec.61.dylib (compatibility version 61.0.0)\n"
        "\t/System/Library/Frameworks/VideoToolbox.framework/Versions/A/VideoToolbox\n"
        "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0)\n"
    )
    assert gate.audit_macos_otool_output("ffmpeg", clean_otool) == []

    dirty_otool = (
        "ffmpeg:\n"
        "\t/opt/homebrew/opt/x264/lib/libx264.164.dylib (compatibility version 0.0.0)\n"
    )
    otool_violations = gate.audit_macos_otool_output("ffmpeg", dirty_otool)
    assert any("/opt/homebrew/" in v for v in otool_violations)


def test_sbom_and_third_party_notices_generation(tmp_path: Path) -> None:
    import generate_sbom_and_notices as sbom_gen

    sbom_path, notices_path = sbom_gen.generate_all(tmp_path, repo_root=REPO_ROOT)
    assert sbom_path.is_file()
    assert notices_path.is_file()
    assert (tmp_path / "LICENSE-APACHE-2.0.txt").is_file()
    assert (tmp_path / "LGPL-2.1-COMPLIANCE.md").is_file()

    sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.5"
    assert sbom["metadata"]["component"]["name"] == "Kakapo VG"
    assert sbom["metadata"]["component"]["version"] == "1.0.0"

    component_names = {c["name"] for c in sbom["components"]}
    for expected in ("ffmpeg", "chromaprint-fpcalc", "siglip-base-patch16-224", "react", "tauri"):
        assert expected in component_names, f"Missing expected SBOM component: {expected}"

    notices = notices_path.read_text(encoding="utf-8")
    assert "KAKAPO VG v1.0.0" in notices
    assert "LGPLv2.1+" in notices
    assert "KAKAPO_VG_FFMPEG_BIN" in notices
    assert "NON-COMMERCIAL" in notices
    assert "Apache License 2.0" in notices
