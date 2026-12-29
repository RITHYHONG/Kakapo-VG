# Kakapo VG — Known Limitations

This document transparently lists both **structural product limitations** (inherent to any local copyright investigation tool) and **current milestone limitations** (capabilities not yet implemented in M6).

---

## 1. Structural & Legal Limitations (Permanent)

1. **Not YouTube Content ID or Meta Rights Manager:** Kakapo VG has no access to proprietary platform copyright databases (YouTube Content ID, Meta Rights Manager, TikTok internal audio/video matching). Matches are detected strictly against the user's local reference library (and optional public sources in M9).
2. **No Legal Determination:** A `LOW` risk result means no significant match was found in the searched references — it **never** proves a video is copyright-free, licensed, or legally safe to publish. Conversely, a `HIGH` similarity match does not prove ownership or absence of fair use / licensing.
3. **Reference Coverage Dependency:** Local visual and audio similarity detection can only identify overlap with material indexed in the local reference library.

---

## 2. Current Milestone Limitations (M6 — Audio Intelligence)

1. **Analysis Pipeline Stages M7–M8 Not Yet Implemented:**
   - **No Visual Temporal Segment Alignment Yet:** M5/M6 perform frame-level visual vector search (USearch) and timestamp-aligned audio segment matching; continuous visual temporal sequence alignment (RANSAC / DTW), mirror/crop/speed-change benchmark verification, and combined multimodal segment grouping arrive in M7.
   - **No Risk Classification or PDF Reports Yet:** Explainable risk classification (`LOW`/`MEDIUM`/`HIGH`/`REVIEW_REQUIRED`), batch scanning queue, and PDF report export arrive in M8.
2. **Local Audio Fingerprinting Scope & Speed-Change Bounds:**
   - Chromaprint (`chromaprint_fpcalc_v2`) and the pure-NumPy PCM fallback (`chroma_subfp_v1`) detect exact, re-encoded, gain-adjusted, and offset-embedded copies of the same recording; heavily pitch-shifted, time-stretched (`±15%+`), or heavily voice-over-masked music may reduce recall, and clips shorter than `~2.3 s` cannot form a 16-frame acoustic fingerprint patch.
   - Fingerprints generated under `chromaprint_fpcalc_v2` and `chroma_subfp_v1` are strictly isolated and never cross-matched. If `fpcalc` is installed later, previously indexed references should be re-analyzed to match under Chromaprint.
   - No AcoustID cloud API queries occur by default (optional user-triggered external lookups arrive in M9).
3. **ONNX Model Weights & Vector Index Behavior:**
   - No AI model weights are bundled in the source repo or downloaded automatically. Without an installed ONNX model and active vector index, `Search Reference Library` transparently falls back to local exact & perceptual frame hashing and discloses this in the result limitations.
   - Switching the active ONNX model in **Settings → Models** preserves prior-model indexes in `index_versions` and marks references indexed only under a different model as `stale` until indexed/rebuilt under the newly selected model.
   - Hardware acceleration (`CoreMLExecutionProvider` on Apple Silicon, `DmlExecutionProvider` on Windows) may fall back to `CPUExecutionProvider` for specific quantized INT8 ops; Kakapo VG handles this automatically and reports the active provider.
4. **Non-Native Container Preview (MKV / AVI / Exotic Codecs):**
   - Embedded WKWebView (macOS) and WebView2 (Windows) cannot natively decode Matroska (`.mkv`), AVI (`.avi`), or certain non-standard codecs inside `<video>`. Kakapo VG detects these cleanly and provides an on-demand local preview proxy (fast remux when H.264/AAC, or 720p transcode) plus keyframe filmstrip browsing without touching original source files.
5. **Online Source Discovery (M9):** Not implemented; strictly disabled by default.
6. **Cross-Platform Installers & LGPL Binary Bundling (M10):**
   - Local development relies on system-installed `ffmpeg`/`ffprobe`/`fpcalc` (Homebrew FFmpeg on this host uses `--enable-gpl`, which is unsuitable for commercial redistribution and will be replaced by an LGPLv2.1+ build at M10).
   - GitHub Actions CI validates Frontend (Ubuntu) and Python + Rust/Tauri (`windows-latest` + `macos-latest`), though free-tier `macos-latest` runners may occasionally queue/cancel under external GitHub capacity pressure.
   - PyInstaller sidecar freezing, macOS Notarization, and Windows Authenticode signing are scheduled for M10.
