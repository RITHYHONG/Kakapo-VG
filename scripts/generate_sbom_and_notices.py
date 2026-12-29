#!/usr/bin/env python3
"""Generate CycloneDX 1.5 SBOM and consolidated THIRD_PARTY_NOTICES.txt offline.

Parses:
- `package-lock.json` (npm frontend dependencies)
- `src-tauri/Cargo.lock` (Rust / Tauri host crates)
- `engine/uv.lock` (Python 3.12 engine wheels)
Plus declared LGPLv2.1+ external CLI binaries (FFmpeg, FFprobe, Chromaprint) and
Apache-2.0 / MIT pretrained ONNX visual models.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = REPO_ROOT / "src-tauri" / "resources" / "licenses"


def _parse_npm_lock(lock_path: Path) -> list[dict[str, Any]]:
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    packages: dict[str, Any] = data.get("packages", {})
    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for rel_path, meta in packages.items():
        if not rel_path or not isinstance(meta, dict):
            continue
        if meta.get("dev"):
            continue
        name = meta.get("name") or rel_path.split("node_modules/")[-1]
        version = str(meta.get("version") or "unknown")
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        lic = meta.get("license")
        comp: dict[str, Any] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{name}@{version}",
            "properties": [{"name": "kakapo:ecosystem", "value": "npm"}],
        }
        if isinstance(lic, str) and lic.strip():
            comp["licenses"] = [{"license": {"id": lic.strip()}}]
        components.append(comp)
    return sorted(components, key=lambda c: (c["name"], c["version"]))


def _parse_cargo_lock(lock_path: Path) -> list[dict[str, Any]]:
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for pkg in data.get("package", []):
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or "")
        version = str(pkg.get("version") or "unknown")
        if not name or name == "kakapo-vg":
            continue
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:cargo/{name}@{version}",
                "properties": [{"name": "kakapo:ecosystem", "value": "cargo"}],
            }
        )
    return sorted(components, key=lambda c: (c["name"], c["version"]))


def _parse_uv_lock(lock_path: Path) -> list[dict[str, Any]]:
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    dev_only = {"mypy", "pytest", "ruff", "onnx", "iniconfig", "pluggy", "pyinstaller"}
    for pkg in data.get("package", []):
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or "")
        version = str(pkg.get("version") or "unknown")
        if not name or name in {"kakapo-vg-engine"} or name.lower() in dev_only:
            continue
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:pypi/{name}@{version}",
                "properties": [{"name": "kakapo:ecosystem", "value": "pypi"}],
            }
        )
    return sorted(components, key=lambda c: (c["name"], c["version"]))


def _external_and_model_components() -> list[dict[str, Any]]:
    return [
        {
            "type": "application",
            "name": "ffmpeg",
            "version": "7.1.1 / BtbN-8.1-lgpl",
            "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}],
            "externalReferences": [
                {"type": "vcs", "url": "https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz"},
                {"type": "distribution", "url": "https://github.com/BtbN/FFmpeg-Builds/releases"},
            ],
            "properties": [
                {"name": "kakapo:ecosystem", "value": "external-cli-subprocess"},
                {"name": "kakapo:gpl-excluded", "value": "true"},
            ],
        },
        {
            "type": "application",
            "name": "chromaprint-fpcalc",
            "version": "1.6.2",
            "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}],
            "externalReferences": [
                {
                    "type": "vcs",
                    "url": "https://github.com/acoustid/chromaprint/releases/download/v1.6.2/chromaprint-1.6.2.tar.gz",
                }
            ],
            "properties": [{"name": "kakapo:ecosystem", "value": "external-cli-subprocess"}],
        },
        {
            "type": "machine-learning-model",
            "name": "siglip-base-patch16-224",
            "version": "v1 (opt-in download)",
            "licenses": [{"license": {"id": "Apache-2.0"}}],
            "properties": [{"name": "kakapo:ecosystem", "value": "onnx-model-opt-in"}],
        },
        {
            "type": "machine-learning-model",
            "name": "openclip-vit-b-32-laion2b",
            "version": "v1 (opt-in download)",
            "licenses": [{"license": {"id": "MIT"}}],
            "properties": [{"name": "kakapo:ecosystem", "value": "onnx-model-opt-in"}],
        },
    ]


def build_cyclonedx_sbom(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    pkg_json = json.loads((repo_root / "package.json").read_text(encoding="utf-8"))
    app_version = str(pkg_json.get("version") or "1.0.0")

    npm_components = _parse_npm_lock(repo_root / "package-lock.json")
    cargo_components = _parse_cargo_lock(repo_root / "src-tauri" / "Cargo.lock")
    python_components = _parse_uv_lock(repo_root / "engine" / "uv.lock")
    ext_components = _external_and_model_components()

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'kakapo-vg:{app_version}')}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {
                "type": "application",
                "name": "Kakapo VG",
                "version": app_version,
                "licenses": [{"license": {"id": "Apache-2.0"}}],
                "purl": f"pkg:generic/kakapo-vg@{app_version}",
            },
        },
        "components": ext_components + python_components + npm_components + cargo_components,
    }


def render_third_party_notices(sbom: dict[str, Any], repo_root: Path = REPO_ROOT) -> str:
    app_version = sbom["metadata"]["component"]["version"]
    components: list[dict[str, Any]] = sbom["components"]

    def _by_eco(eco: str) -> list[dict[str, Any]]:
        return [
            c
            for c in components
            if any(p.get("name") == "kakapo:ecosystem" and p.get("value") == eco for p in c.get("properties", []))
        ]

    npm_list = _by_eco("npm")
    cargo_list = _by_eco("cargo")
    pypi_list = _by_eco("pypi")

    lines = [
        "================================================================================",
        f"KAKAPO VG v{app_version} — THIRD-PARTY SOFTWARE NOTICES & LICENSES",
        "================================================================================",
        "",
        "Kakapo VG is open-source software licensed under the Apache License, Version 2.0.",
        "Copyright (c) 2026 Kakapo VG Contributors.",
        "Repository: https://github.com/RITHYHONG/Kakapo-VG",
        "",
        "--------------------------------------------------------------------------------",
        "1. BUNDLED EXTERNAL LGPLv2.1+ CLI BINARIES (SUBPROCESS ISOLATION ONLY)",
        "--------------------------------------------------------------------------------",
        "Kakapo VG invokes FFmpeg, FFprobe, and Chromaprint (fpcalc) exclusively as",
        "external child processes (shell=False) and does not link against them.",
        "Release bundles ship strictly LGPLv2.1+ builds compiled WITHOUT --enable-gpl",
        "and WITHOUT --enable-nonfree.",
        "",
        "  * FFmpeg & FFprobe (LGPLv2.1+)",
        "    - macOS arm64 official source: https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz",
        "      SHA-256: 733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1",
        "    - Windows x64 LGPL shared builds: https://github.com/BtbN/FFmpeg-Builds/releases",
        "    - License text: LICENSE-LGPL-2.1.txt (or https://www.gnu.org/licenses/old-licenses/lgpl-2.1.txt)",
        "",
        "  * Chromaprint / fpcalc v1.6.2 (LGPLv2.1+ / portions MIT)",
        "    - Source archive: https://github.com/acoustid/chromaprint/releases/download/v1.6.2/chromaprint-1.6.2.tar.gz",
        "      SHA-256: d54ada62c16b2db396d3251ec54fc7a58909c163131a1cfcf7fa6407dbc14360",
        "",
        "  * User Binary Substitution (LGPLv2.1 §6):",
        "    Override any bundled tool at launch without modifying the app bundle via:",
        "      KAKAPO_VG_FFMPEG_BIN=/path/to/ffmpeg",
        "      KAKAPO_VG_FFPROBE_BIN=/path/to/ffprobe",
        "      KAKAPO_VG_FPCALC_BIN=/path/to/fpcalc",
        "",
        "--------------------------------------------------------------------------------",
        "2. OPTIONAL PRETRAINED AI MODELS (USER-TRIGGERED DOWNLOAD ONLY)",
        "--------------------------------------------------------------------------------",
        "  * Google SigLIP Base (Patch16-224) — Apache License 2.0",
        "  * OpenCLIP ViT-B/32 (laion2b_s34b_b79k) — MIT License",
        "  (Apple MobileCLIP weights are strictly excluded due to research-only terms.)",
        "",
        "--------------------------------------------------------------------------------",
        "3. OPTIONAL EXTERNAL SERVICES (DISABLED BY DEFAULT)",
        "--------------------------------------------------------------------------------",
        "  * AcoustID Public Web Service v2: Free strictly for NON-COMMERCIAL use.",
        "    Commercial use requires a commercial license from AcoustID OÜ.",
        "  * YouTube Data API v3 / Public oEmbed: Subject to Google / Vimeo API Terms.",
        "    Kakapo VG never accesses YouTube Content ID or Meta Rights Manager.",
        "",
        "--------------------------------------------------------------------------------",
        f"4. PYTHON 3.12 ENGINE PACKAGES ({len(pypi_list)} components)",
        "--------------------------------------------------------------------------------",
        *[f"  - {c['name']} {c['version']} ({c['purl']})" for c in pypi_list],
        "",
        "--------------------------------------------------------------------------------",
        f"5. FRONTEND RUNTIME PACKAGES ({len(npm_list)} components)",
        "--------------------------------------------------------------------------------",
        *[
            f"  - {c['name']} {c['version']}"
            + (
                f" [{c['licenses'][0]['license']['id']}]"
                if c.get("licenses")
                else ""
            )
            for c in npm_list
        ],
        "",
        "--------------------------------------------------------------------------------",
        f"6. RUST / TAURI HOST CRATES ({len(cargo_list)} components)",
        "--------------------------------------------------------------------------------",
        *[f"  - {c['name']} {c['version']} ({c['purl']})" for c in cargo_list],
        "",
    ]

    provenance = repo_root / "src-tauri" / "resources" / "licenses" / "LGPL_SOURCE_PROVENANCE.txt"
    if provenance.is_file():
        lines.extend(
            [
                "--------------------------------------------------------------------------------",
                "7. BUILD-TIME LGPL BINARY PROVENANCE",
                "--------------------------------------------------------------------------------",
                provenance.read_text(encoding="utf-8").strip(),
                "",
            ]
        )

    return "\n".join(lines)


def generate_all(output_dir: Path, repo_root: Path = REPO_ROOT) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    sbom = build_cyclonedx_sbom(repo_root)
    sbom_path = output_dir / "SBOM-cyclonedx.json"
    sbom_path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")

    notices_text = render_third_party_notices(sbom, repo_root)
    notices_path = output_dir / "THIRD_PARTY_NOTICES.txt"
    notices_path.write_text(notices_text, encoding="utf-8")

    apache_license = repo_root / "LICENSE"
    if apache_license.is_file():
        shutil.copy2(apache_license, output_dir / "LICENSE-APACHE-2.0.txt")

    lgpl_compliance = repo_root / "licenses" / "LGPL-2.1-COMPLIANCE.md"
    if lgpl_compliance.is_file():
        shutil.copy2(lgpl_compliance, output_dir / "LGPL-2.1-COMPLIANCE.md")

    print(
        f"Generated SBOM ({len(sbom['components'])} components) -> {sbom_path}",
        flush=True,
    )
    print(f"Generated consolidated notices -> {notices_path}", flush=True)
    return sbom_path, notices_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate CycloneDX 1.5 SBOM and THIRD_PARTY_NOTICES.txt for Kakapo VG."
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()
    generate_all(args.output_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
