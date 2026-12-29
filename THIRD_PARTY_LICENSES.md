# Kakapo VG — Third-Party Licenses & Redistribution Compliance

This document tracks licenses and redistribution obligations for all approved runtime dependencies, bundled binaries, and pretrained AI models across macOS and Windows.

---

## 1. Core Application Frameworks & Libraries

| Component | Ecosystem | License | Commercial Redistribution | Notes |
|---|---|---|---|---|
| Tauri 2 | Rust / JS | MIT OR Apache-2.0 | Permitted | Include license notices |
| React, React DOM | JS | MIT | Permitted | Include license notices |
| TypeScript, Vite | JS | Apache-2.0 / MIT | Permitted | Build/dev tooling + runtime |
| Tailwind CSS, Lucide Icons, Zustand, TanStack Query, React Hook Form, Zod, Recharts, shadcn/ui (Radix UI) | JS | MIT / ISC | Permitted | Include copyright & license notices |
| FastAPI, Starlette, Pydantic, Uvicorn | Python | MIT / BSD-3-Clause | Permitted | Include license notices |
| SQLAlchemy, Alembic | Python | MIT | Permitted | Include license notices |
| SQLite | C / Native | Public Domain | Permitted | No restrictions |
| Pillow (`pillow==12.3.0`, active M2) | Python | HPND / MIT-CMU | Permitted | Installed in `engine/uv.lock`; include notices |
| NumPy (`numpy==2.5.5`, active M3) | Python | BSD-3-Clause | Permitted | Installed in `engine/uv.lock`; include notices |
| OpenCV (`opencv-python-headless==4.14.0.94`, active M3) | Python | Apache-2.0 | Permitted | Non-free contrib modules excluded; GUI `opencv-python` excluded via `tool.uv.exclude-dependencies` |
| PySceneDetect (`scenedetect==0.7.4`, active M3) | Python | BSD-3-Clause | Permitted | Installed in `engine/uv.lock`; retain copyright notice & disclaimer |
| ONNX Runtime (`onnxruntime==1.32.0` / `onnxruntime-directml==1.24.4`, active M4) | Python / C++ | MIT | Permitted | Installed in `engine/uv.lock` with platform markers; telemetry disabled via `disable_telemetry_events()` |
| HTTPX (`httpx`, active M4/M9) | Python | BSD-3-Clause | Permitted | Runtime streaming HTTPS model downloads & strictly opt-in M9 allowlisted discovery requests only |
| `tauri-plugin-opener` (`2.7.3`, active M9) | Rust | MIT OR Apache-2.0 | Permitted | Validated HTTPS external browser launch and local keyframe folder reveal inside Rust commands only |
| `keyring` (`3.6.3`, active M9) | Rust | MIT OR Apache-2.0 | Permitted | Native macOS Keychain (`apple-native`) and Windows Credential Manager (`windows-native`) secret storage for optional M9 API keys |
| `url` (`2.x`, active M9) | Rust | MIT OR Apache-2.0 | Permitted | RFC 3986 external HTTPS URL parsing and private/loopback host rejection in `security.rs` |
| `windows-sys` (`0.59`, Windows target only, active M10) | Rust | MIT OR Apache-2.0 | Permitted | Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) orphan-process protection on Windows |
| PyInstaller (`6.22.3`, packaging extra only, active M10) | Python | GPL-2.0 with PyInstaller Bootloader Exception | Permitted | Build-time `--onedir` freezer; official bootloader exception permits commercial & Apache-2.0 distribution of bundled applications |
| USearch (`usearch==2.26.6`, `numkong==7.8.7`, active M5) | Python / C++ | Apache-2.0 | Permitted | Installed in `engine/uv.lock`; retain Apache 2.0 notice |
| ReportLab (`reportlab==4.5.1`, active M8) | Python | BSD-3-Clause | Permitted | Installed in `engine/uv.lock`; pure-Python + Pillow offline PDF generator; zero native Chromium/Cairo/Pango dependencies; retain BSD-3-Clause notice |

---

## 2. Pretrained AI Model Weights (Audited 2026-12-28)

| Model | Role | License | Commercial Use | Kakapo VG Decision |
|---|---|---|---|---|
| **Google `siglip-base-patch16-224` (`onnx_int8` ~90 MB & `onnx_fp16` ~178 MB)** | Recommended Eco/Balanced vision-only ONNX encoder (768-dim) | **Apache-2.0** | **Permitted** (with Apache 2.0 notices) | **ACTIVE (M4)** — SHA-256 pinned in `model_manager.py`, opt-in download or local `.onnx` import |
| **OpenCLIP `ViT-B-32` (`laion2b_s34b_b79k`, `onnx_fp32` ~335 MB)** | Full-precision vision-only ONNX baseline (512-dim) | **MIT** | **Permitted** | **ACTIVE (M4)** — SHA-256 pinned in `model_manager.py`, opt-in download or local `.onnx` import |
| **Apple MobileCLIP official weights** | Evaluated candidate | **Apple ML Research Model TOU (Research-Only)** | **PROHIBITED** | **REJECTED** — do NOT download or bundle |

---

## 3. External Media & Audio Binaries (Special Copyleft Compliance)

| Binary / Service | License / Terms | Distribution Obligation |
|---|---|---|
| **FFmpeg & FFprobe** | **LGPL v2.1+** (ONLY when built without `--enable-gpl` and `--enable-nonfree`) | **CRITICAL:** Dev host Homebrew FFmpeg `9.1_1` includes `--enable-gpl` (`libx264`/`libx265`) and MUST NEVER be bundled into releases. M10 installers MUST ship strictly LGPLv2.1+ binaries invoked as external subprocesses, include the LGPLv2.1 license text, allow user binary substitution, and host exact FFmpeg source archives + build flags. |
| **Chromaprint (`libchromaprint` / `fpcalc`, active M6)** | **LGPL v2.1+** (portions MIT) | Verified locally with Homebrew `fpcalc 1.6.2` invoked strictly as an external subprocess on ephemeral PCM WAVs (zero direct linking; transparent pure-NumPy fallback `chroma_subfp_v1` when absent). For M10 releases, bundle only LGPL-compiled `fpcalc`, ship LGPL notices, and preserve user replaceability. |
| **YouTube Data API v3 (M9, Optional)** | Google APIs Terms of Service; user-supplied Google Cloud project key | Disabled by default. Default quota: `10,000 units/day` (`search.list` = `100 units` with separate Google daily cap; `videos.list` = `1 unit`). Searches public metadata only — never accesses Content ID. |
| **YouTube & Vimeo Public oEmbed (M9, Optional)** | Public oEmbed JSON endpoints (no API key required) | Disabled by default. Parses text metadata (`title`, `author_name`, `upload_date`) only and discards raw iframe `html`. Arbitrary pages are never scraped. |
| **AcoustID Public Web Service v2 (M9, Optional)** | Free strictly for **non-commercial use**; **commercial use requires AcoustID OÜ license**; rate limit `<= 3 req/s` | Never required for core offline matching. Disabled by default; user supplies own key stored in OS Keychain with prominent non-commercial license notice displayed in Settings and Analysis Results. |

---

## 4. SBOM & Release Notices (Active in M10 / `v1.0.0`)

`scripts/generate_sbom_and_notices.py` deterministically generates and embeds into every release package (`src-tauri/resources/licenses/`):
- **CycloneDX 1.5 SBOM** (`SBOM-cyclonedx.json`, covering npm, Cargo, Python wheels, bundled LGPL CLI tools, and optional AI models — **653 components** verified for `v1.0.0`).
- Consolidated **`THIRD_PARTY_NOTICES.txt`** embedded inside the macOS `.app` and Windows installers and viewable offline in **Settings → Engine & Backup → About & Third-Party Notices**.
- **`LICENSE-APACHE-2.0.txt`**, **`LICENSE-LGPL-2.1.txt`** (copied from upstream staged FFmpeg), **`LGPL-2.1-COMPLIANCE.md`**, and build-time **`LGPL_SOURCE_PROVENANCE.txt`** with exact upstream archive URLs and SHA-256 checksums.
