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
| ONNX Runtime / `onnxruntime-directml` (M4) | Python / C++ | MIT | Permitted | Include license notices |
| USearch (`usearch`, M5) | Python / C++ | Apache-2.0 | Permitted | Retain Apache 2.0 notice |

---

## 2. Pretrained AI Model Weights (Audited 2026-12-28)

| Model | Role | License | Commercial Use | Kakapo VG Decision |
|---|---|---|---|---|
| **OpenCLIP `ViT-B-32` (`laion2b_s34b_b79k`)** | Primary vision-only ONNX encoder (512-dim) | **MIT** | **Permitted** | **APPROVED** (Default Eco/Balanced) |
| **Google `siglip-base-patch16-224`** | Optional high-accuracy vision-only ONNX encoder (768-dim) | **Apache-2.0** | **Permitted** (with Apache 2.0 notices) | **APPROVED** (Optional Performance) |
| **Apple MobileCLIP official weights** | Evaluated candidate | **Apple ML Research Model TOU (Research-Only)** | **PROHIBITED** | **REJECTED** — do NOT download or bundle |

---

## 3. External Media & Audio Binaries (Special Copyleft Compliance)

| Binary / Service | License / Terms | Distribution Obligation |
|---|---|---|
| **FFmpeg & FFprobe** | **LGPL v2.1+** (ONLY when built without `--enable-gpl` and `--enable-nonfree`) | **CRITICAL:** Dev host Homebrew FFmpeg `9.0.1` includes `--enable-gpl` (`libx264`/`libx265`) and MUST NEVER be bundled into releases. M10 installers MUST ship strictly LGPLv2.1+ binaries invoked as external subprocesses, include the LGPLv2.1 license text, allow user binary substitution, and host exact FFmpeg source archives + build flags. |
| **Chromaprint (`libchromaprint` / `fpcalc`, M6)** | **LGPL v2.1+** (portions MIT) | Bundle only LGPL-compiled `fpcalc` (linked against LGPL FFmpeg or fed raw PCM via FFmpeg), ship LGPL notices, and preserve user replaceability. |
| **AcoustID Public Web Service (M9, Optional)** | Free for non-commercial; **commercial use requires AcoustID OÜ agreement** | Never required for core offline matching. Disabled by default; if enabled in a commercial build, require valid commercial API arrangement or user-provided personal key with terms notice. |

---

## 4. SBOM & Release Notices Plan (M10)

Prior to M10 release builds, automated scripts will generate:
- CycloneDX / SPDX Software Bill of Materials (SBOM) covering npm, Cargo, and Python wheels.
- Consolidated `THIRD_PARTY_NOTICES.txt` embedded in the macOS `.app` / Windows installer and viewable inside the Settings → About dialog.
