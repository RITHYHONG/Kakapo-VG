# Kakapo VG — Known Limitations

This document transparently lists both **structural product limitations** (inherent to any local copyright investigation tool) and **current milestone limitations** (capabilities not yet implemented in M3).

---

## 1. Structural & Legal Limitations (Permanent)

1. **Not YouTube Content ID or Meta Rights Manager:** Kakapo VG has no access to proprietary platform copyright databases (YouTube Content ID, Meta Rights Manager, TikTok internal audio/video matching). Matches are detected strictly against the user's local reference library (and optional public sources in M9).
2. **No Legal Determination:** A `LOW` risk result means no significant match was found in the searched references — it **never** proves a video is copyright-free, licensed, or legally safe to publish. Conversely, a `HIGH` similarity match does not prove ownership or absence of fair use / licensing.
3. **Reference Coverage Dependency:** Local visual and audio similarity detection can only identify overlap with material indexed in the local reference library.

---

## 2. Current Milestone Limitations (M3 — Scene Detection)

1. **Analysis Pipeline Stages M4–M8 Not Yet Implemented:**
   - ONNX CLIP/SigLIP visual embeddings & perceptual hashes (`pHash`/`dHash`/color histograms, M4), USearch vector indexing & collections (M5), Chromaprint audio fingerprinting (M6), temporal sequence alignment (M7), and explainable risk reports / PDF export (M8) are not implemented yet.
   - UI sections for Analysis Results and Reference Library display real SQLite metadata, local video preview, PySceneDetect scene boundaries, and scene-linked keyframes with zero mocked similarity scores or fake matches.
2. **Non-Native Container Preview (MKV / AVI / Exotic Codecs):**
   - Embedded WKWebView (macOS) and WebView2 (Windows) cannot natively decode Matroska (`.mkv`), AVI (`.avi`), or certain non-standard codecs inside `<video>`. Kakapo VG detects these cleanly and provides an on-demand local preview proxy (fast remux when H.264/AAC, or 720p transcode) plus keyframe filmstrip browsing without touching original source files.
3. **Online Source Discovery (M9):** Not implemented; strictly disabled by default.
4. **Cross-Platform Installers & LGPL Binary Bundling (M10):**
   - Local development relies on system-installed `ffmpeg`/`ffprobe` (Homebrew FFmpeg on this host uses `--enable-gpl`, which is unsuitable for commercial redistribution and will be replaced by an LGPLv2.1+ build at M10).
   - GitHub Actions CI validates Frontend (Ubuntu) and Python + Rust/Tauri (`windows-latest` + `macos-latest`), though free-tier `macos-latest` runners may occasionally queue/cancel under external GitHub capacity pressure.
   - PyInstaller sidecar freezing, macOS Notarization, and Windows Authenticode signing are scheduled for M10.
5. **Local Audio Dependency (`fpcalc`):**
   - `fpcalc` (Chromaprint) is not installed on the current host yet (required starting at M6).
