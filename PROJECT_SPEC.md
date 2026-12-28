# Kakapo VG — Project Specification

**Version:** 1.0  
**Target Platforms:** macOS (Apple Silicon primary, Intel x64 secondary) & Windows (10/11 x64)  
**Primary Reference Hardware:** Apple MacBook Air M2, 8 GB Unified Memory  
**Architecture Paradigm:** Local-First / Offline-First Desktop Application

---

## 1. Product Vision & Mission

Kakapo VG enables video creators, editors, agencies, and publishers to audit local video files for potentially reused visual footage and matching audio prior to publishing on YouTube, Facebook, or other platforms.

### Questions Kakapo VG Helps Answer
1. Does this video contain footage identical or visually similar to indexed reference videos?
2. Which exact timestamp ranges align between the query video and a reference video?
3. Does similarity persist across common edits (resizing, cropping, mirroring, color grading, overlays, speed changes)?
4. Does the audio track match indexed reference recordings?
5. What percentage of the video timeline contains potential matches requiring human review?
6. What concrete visual, audio, and metadata evidence supports the risk classification?
7. When explicitly initiated by the user (M9), do public discovery tools suggest candidate external sources?

### Explicit Non-Goals & Legal Disclaimers
Kakapo VG is **NOT**:
- An official YouTube Content ID or Meta Rights Manager integration or substitute.
- A universal or authoritative database of all copyrighted works.
- A legal rights-clearance or copyright ownership determination engine.

Kakapo VG **MUST ALWAYS** distinguish between:
- Exact file/frame duplication vs. perceptual/semantic visual similarity.
- Exact audio fingerprint match vs. acoustically similar audio.
- Algorithm similarity score vs. copyright risk level.
- Verified ownership/licensing (only when explicitly supplied by the user) vs. unverified local match.

Kakapo VG **MUST NEVER** claim a video is "100% copyright-free" or "legally safe to publish."

---

## 2. Core Functional Requirements (24 Capabilities)

| # | Capability | Target Milestone |
|---|---|---|
| 1 | Local video importing (MP4, MOV, AVI, MKV, WebM verified via FFprobe) | M1 |
| 2 | Video metadata extraction & streaming SHA-256 checksum | M1 / M2 |
| 3 | Automatic scene detection (PySceneDetect) | M3 |
| 4 | Configurable keyframe extraction (fixed, scene-based, adaptive, high-accuracy) | M2 / M3 |
| 5 | Perceptual frame hashing (pHash, dHash, color histograms) | M4 |
| 6 | Local AI visual embeddings (CLIP / SigLIP ONNX with CoreML/DirectML + CPU fallback) | M4 |
| 7 | Visual similarity detection | M4 |
| 8 | Exact & near-duplicate detection | M1 / M4 |
| 9 | Temporal sequence alignment & segment grouping | M7 |
| 10 | Transformation robustness (crop, mirror, resize, color, subtitle, watermark, speed) | M7 |
| 11 | Local audio fingerprinting & segment alignment (Chromaprint) | M6 |
| 12 | Local reference video library with collections & incremental indexing | M5 |
| 13 | Batch video analysis | M8 |
| 14 | Optional user-initiated source discovery (disabled by default) | M9 |
| 15 | Transparent, explainable risk & evidence engine | M8 |
| 16 | Interactive comparison timeline | M8 |
| 17 | Side-by-side matching frame previews | M8 |
| 18 | Detailed investigation reports with explicit limitations | M8 |
| 19 | PDF report export | M8 |
| 20 | Persistent scan history & job logs | M1 / M8 |
| 21 | Local model management & SHA-256 verification | M4 / M10 |
| 22 | Hardware detection & resource profiles (Eco / Balanced / Performance) | M1 / M4 / M10 |
| 23 | Full offline operation without mandatory network access | M1–M10 |
| 24 | Native macOS (DMG) and Windows (MSI/NSIS) installers | M10 |

---

## 3. Non-Functional Requirements

### 3.1 Constrained Hardware Support (8 GB RAM Baseline)
- **Eco:** Low sampling interval, sequential execution, minimal RAM (< 1.2 GB peak total).
- **Balanced (Default):** Adaptive sampling, vision-only quantized/FP16 ONNX encoder, hardware EP with CPU fallback (< 2.5 GB peak total).
- **Performance:** Dense sampling, batch inference, multi-crop augmentation (< 4.0 GB peak total, guarded by runtime RAM checks).
- Never load multiple large neural networks concurrently.
- Stream large media files without loading full video files into memory.

### 3.2 Privacy-First Defaults
- Zero automatic uploads, zero cloud inference, zero default telemetry.
- Original user video files remain in-place unless the user explicitly enables managed copying.
- Online discovery modules are strictly opt-in per action and disabled by default.

### 3.3 Reliability & Recovery
- Every processing job uses the persisted 13-state lifecycle machine.
- A job is never marked `COMPLETED` until all artifacts and SQLite rows commit atomically.
- Interrupted jobs from crashes are identified on next startup and surfaced for safe retry.
- Sidecar crashes are detected by the Rust supervisor and recovered automatically or on user request.

---

## 4. Environment Audit Summary (Baseline Dev Machine)

Audited on **2026-12-28**:

| Component | Observed Environment | Compatibility Assessment |
|---|---|---|
| Host OS / Arch | macOS (Darwin 25.2.0), Apple M2 (`arm64`), 8 physical cores, 8 GB RAM | Exact primary constrained-hardware target |
| Node.js / pnpm | Node `v22.23.5`, npm `10.9.9`, pnpm `12.4.1` | Fully compatible with Vite 6, React 19, Tailwind CSS, Tauri CLI 2 |
| Python / uv | `uv 0.12.5`, CPython `3.11.14` & `3.12.14` available (system `/usr/bin/python3` is 3.9.6 — do NOT use) | Pin project to Python `>=3.11,<3.13` (`3.12.14` via `uv`) for ONNX/OpenCV/USearch wheel parity |
| FFmpeg / FFprobe | FFmpeg `9.0.1` + FFprobe `9.0.1` (`/opt/homebrew/bin`) | Compatible for dev subprocess invocation; Homebrew build has `--enable-gpl`, so M10 release MUST ship a clean LGPL build |
| SQLite | `3.51.0` | Compatible (WAL, JSON1, strict FK enforcement) |
| Xcode Toolchain | `/Applications/Xcode.app/Contents/Developer`, `clang`, `xcodebuild` | Ready for macOS native builds once Rust is installed |
| Rust (`rustc` / `cargo`) | **Not currently installed on PATH** | **Prerequisite for compiling/running Tauri 2 binary and `cargo test`** — documented in `KNOWN_LIMITATIONS.md` and `TEST_REPORT.md` |
| Chromaprint (`fpcalc`) | **Not currently installed** | Not needed until **M6**; install via Homebrew (`chromaprint`) in dev and LGPL build in M10 |
