# Kakapo VG — Known Limitations

This document transparently lists both **structural product limitations** (inherent to any local copyright investigation tool) and **current milestone limitations** (capabilities not yet implemented in M5).

---

## 1. Structural & Legal Limitations (Permanent)

1. **Not YouTube Content ID or Meta Rights Manager:** Kakapo VG has no access to proprietary platform copyright databases (YouTube Content ID, Meta Rights Manager, TikTok internal audio/video matching). Matches are detected strictly against the user's local reference library (and optional public sources in M9).
2. **No Legal Determination:** A `LOW` risk result means no significant match was found in the searched references — it **never** proves a video is copyright-free, licensed, or legally safe to publish. Conversely, a `HIGH` similarity match does not prove ownership or absence of fair use / licensing.
3. **Reference Coverage Dependency:** Local visual and audio similarity detection can only identify overlap with material indexed in the local reference library.

---

## 2. Current Milestone Limitations (M5 — Reference Library)

1. **Analysis Pipeline Stages M6–M8 Not Yet Implemented:**
   - **No Audio Fingerprinting Yet:** Local Chromaprint audio fingerprinting and audio library matching arrive in M6 (`fpcalc` required starting at M6).
   - **No Temporal Segment Alignment Yet:** M5 retrieves and ranks matching reference videos via USearch and separated frame-level metrics; continuous temporal sequence alignment (RANSAC / DTW), mirror/crop/speed-change benchmark verification, and segment grouping arrive in M7.
   - **No Risk Classification or PDF Reports Yet:** Explainable risk classification (`LOW`/`MEDIUM`/`HIGH`/`REVIEW_REQUIRED`), batch scanning queue, and PDF report export arrive in M8.
2. **ONNX Model Weights & Vector Index Behavior:**
   - No AI model weights are bundled in the source repo or downloaded automatically. Without an installed ONNX model and active vector index, `Search Reference Library` transparently falls back to local exact & perceptual frame hashing and discloses this in the result limitations.
   - Switching the active ONNX model in **Settings → Models** preserves prior-model indexes in `index_versions` and marks references indexed only under a different model as `stale` until indexed/rebuilt under the newly selected model.
   - Hardware acceleration (`CoreMLExecutionProvider` on Apple Silicon, `DmlExecutionProvider` on Windows) may fall back to `CPUExecutionProvider` for specific quantized INT8 ops; Kakapo VG handles this automatically and reports the active provider.
3. **Non-Native Container Preview (MKV / AVI / Exotic Codecs):**
   - Embedded WKWebView (macOS) and WebView2 (Windows) cannot natively decode Matroska (`.mkv`), AVI (`.avi`), or certain non-standard codecs inside `<video>`. Kakapo VG detects these cleanly and provides an on-demand local preview proxy (fast remux when H.264/AAC, or 720p transcode) plus keyframe filmstrip browsing without touching original source files.
4. **Online Source Discovery (M9):** Not implemented; strictly disabled by default.
5. **Cross-Platform Installers & LGPL Binary Bundling (M10):**
   - Local development relies on system-installed `ffmpeg`/`ffprobe` (Homebrew FFmpeg on this host uses `--enable-gpl`, which is unsuitable for commercial redistribution and will be replaced by an LGPLv2.1+ build at M10).
   - GitHub Actions CI validates Frontend (Ubuntu) and Python + Rust/Tauri (`windows-latest` + `macos-latest`), though free-tier `macos-latest` runners may occasionally queue/cancel under external GitHub capacity pressure.
   - PyInstaller sidecar freezing, macOS Notarization, and Windows Authenticode signing are scheduled for M10.
6. **Local Audio Dependency (`fpcalc`):**
   - `fpcalc` (Chromaprint) is not installed on the current host yet (required starting at M6).
