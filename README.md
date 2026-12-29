<p align="center">
  <img src="src/assets/kakapo-vg-logo.png" alt="Kakapo VG Logo" width="112" />
</p>

<h1 align="center">Kakapo VG</h1>

<p align="center">
  <strong>Local-First, Offline-First Desktop Video Copyright &amp; Similarity Investigator</strong>
</p>

<p align="center">
  <a href="https://github.com/RITHYHONG/Kakapo-VG/actions/workflows/ci.yml">
    <img src="https://github.com/RITHYHONG/Kakapo-VG/actions/workflows/ci.yml/badge.svg" alt="CI Status" />
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache 2.0" />
  </a>
  <img src="https://img.shields.io/badge/Release-v1.0.0-111114.svg" alt="Release: v1.0.0" />
  <img src="https://img.shields.io/badge/Platforms-macOS%20arm64%20%7C%20Windows%20x64-111114.svg" alt="Platforms: macOS arm64 | Windows x64" />
  <img src="https://img.shields.io/badge/Privacy-100%25%20Local%20%26%20Offline-166534.svg" alt="100% Local and Offline" />
</p>

---

**Kakapo VG** is an open-source, local-first desktop application for **macOS** and **Windows** that helps content creators, video editors, social media managers, and publishers inspect local video files for exact duplicates, visually similar scenes, and matching audio against a local reference library before publishing to platforms such as YouTube or Facebook.

> **Important Legal & Product Boundary:** Kakapo VG is a local copyright investigation and content similarity analysis tool. It is **not** YouTube Content ID, **not** Meta Rights Manager, **not** a universal copyright registry, and **not** a legal determination engine. Finding no match in a local scan never proves a video is licensed or copyright-free.

---

## Core Design Principles

- **Offline-First & Private:** Zero automatic video uploads, zero cloud AI dependency, and zero background telemetry.
- **Non-Destructive:** Original videos remain untouched in their original folder. Deleting a record from Kakapo VG removes only local metadata and derived artifacts.
- **Zero-Trust Local IPC:** All React-to-Python communication routes through the Tauri 2 Rust host over a loopback-only (`127.0.0.1`) ephemeral port authenticated with a 256-bit CSPRNG token passed via stdin.
- **Constrained-Hardware Friendly:** Designed from day one to run cleanly within an **8 GB RAM** baseline (Apple Silicon M2 + Windows x64).

---

## Architecture Summary

| Layer | Technology | Responsibility |
|---|---|---|
| Desktop Host | **Tauri 2 (Rust)** | Native window lifecycle, native file dialogs, authenticated Python sidecar supervision, crash recovery, OS packaging |
| Desktop UI | **React 19, TypeScript, Vite, Tailwind CSS, Radix UI, Zustand, TanStack Query, Zod** | Studio Monochrome desktop workspace (Dashboard, Video Scanner, Analysis Results, Reference Library, Scan History, Settings) |
| Processing Engine | **Python 3.12 (FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, FFmpeg/FFprobe)** | Local media validation, streaming SHA-256 hashing, scene detection (M3), vision-only ONNX CLIP/SigLIP inference (M4), USearch vector index (M5), Chromaprint audio fingerprinting (M6), temporal alignment (M7), PDF reporting (M8) |
| Persistent Storage | **SQLite (WAL mode) + Versioned Local Artifacts** | Normalized 22-table application metadata store; extracted frames, embeddings, and vector indexes stored outside SQLite |

---

## Quick Start (Development)

### Prerequisites
- **Node.js** `22.x` & **npm** `10+`
- **Python** `3.11` or `3.12` (managed via **[uv](https://docs.astral.sh/uv/)**)
- **Rust** stable toolchain (`rustc`, `cargo`, `clippy`) + Xcode CLT (macOS) or Visual Studio C++ Build Tools + WebView2 (Windows)
- **FFmpeg & FFprobe** on `PATH` (for development; LGPLv2.1+ binaries bundled at M10 release)
- **Chromaprint (`fpcalc`)** required starting at **M6**

### Run Locally
```bash
# 1. Clone the repository
git clone https://github.com/RITHYHONG/Kakapo-VG.git
cd Kakapo-VG

# 2. Install frontend dependencies
npm install

# 3. Set up the Python 3.12 engine environment
cd engine && uv sync --python 3.12 --extra dev && cd ..

# 4. Run the full 3-stack verification suite (Python, Frontend, Rust, SBOM)
./scripts/verify_all.sh

# 5. Launch the native desktop application
npm run tauri dev
```

---

## Packaging & Releases (`v1.0.0`)

- **macOS Apple Silicon (`arm64`):** `.dmg` / `.app` bundling the frozen PyInstaller `--onedir` Python 3.12 sidecar, source-compiled strictly **LGPLv2.1+** FFmpeg/FFprobe (`VideoToolbox`/`AudioToolbox`), Chromaprint `fpcalc 1.6.2`, CycloneDX 1.5 SBOM, and `THIRD_PARTY_NOTICES.txt`.
- **Windows (`x64`):** `.msi` & NSIS `.exe` installers bundling the frozen sidecar, BtbN strictly **LGPLv2.1+** shared FFmpeg/FFprobe, Chromaprint `fpcalc 1.6.2`, Win32 Job Object orphan-process protection, CycloneDX 1.5 SBOM, and `THIRD_PARTY_NOTICES.txt`.
- See [PACKAGING.md](PACKAGING.md) for local packaging, LGPL compliance verification, and signing secrets, and [RELEASE.md](RELEASE.md) for the release & clean-machine QA checklist.

---

## Project Documentation

| Document | Purpose |
|---|---|
| [PROJECT_SPEC.md](PROJECT_SPEC.md) | Authoritative product scope, requirements, and legal/product boundaries |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Complete system architecture, IPC contracts, process supervision, cross-platform design |
| [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) | Normalized 22-table SQLite schema, ER relationships, migration and backup policy |
| [PROCESSING_PIPELINE.md](PROCESSING_PIPELINE.md) | End-to-end media, CV, vector search, audio, temporal matching, and risk evidence pipeline |
| [SECURITY.md](SECURITY.md) | Threat model, IPC authentication, path/FFmpeg hardening, privacy guarantees, vulnerability reporting |
| [DECISIONS.md](DECISIONS.md) | Architecture Decision Records (ADRs) covering model licenses, runtime providers, vector DB, FFmpeg |
| [ROADMAP.md](ROADMAP.md) | Milestone M1–M10 implementation plan, acceptance gates, and risk register |
| [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) | Live feature verification matrix |
| [TESTING_STRATEGY.md](TESTING_STRATEGY.md) | Unit, integration, accuracy benchmark, reliability, and performance test design |
| [TEST_REPORT.md](TEST_REPORT.md) | Recorded verification results per milestone |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | Transparent list of structural and current-milestone limitations |
| [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) | Open-source, model weight, and binary redistribution compliance matrix |
| [PACKAGING.md](PACKAGING.md) | PyInstaller `--onedir` sidecar, LGPLv2.1+ FFmpeg/Chromaprint bundling, signing & notarization guide |
| [RELEASE.md](RELEASE.md) | Repeatable GitHub Actions release process, checksums, and clean-machine QA checklist |

---

## Contributing & License

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md) before opening a pull request.

Kakapo VG is open-source software licensed under the **[Apache License 2.0](LICENSE)** (see also [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)).
