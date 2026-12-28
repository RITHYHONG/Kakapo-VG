# Kakapo VG — Known Limitations

This document transparently lists both **structural product limitations** (inherent to any local copyright investigation tool) and **current milestone limitations** (capabilities not yet implemented in M4).

---

## 1. Structural & Legal Limitations (Permanent)

1. **Not YouTube Content ID or Meta Rights Manager:** Kakapo VG has no access to proprietary platform copyright databases (YouTube Content ID, Meta Rights Manager, TikTok internal audio/video matching). Matches are detected strictly against the user's local reference library (and optional public sources in M9).
2. **No Legal Determination:** A `LOW` risk result means no significant match was found in the searched references — it **never** proves a video is copyright-free, licensed, or legally safe to publish. Conversely, a `HIGH` similarity match does not prove ownership or absence of fair use / licensing.
3. **Reference Coverage Dependency:** Local visual and audio similarity detection can only identify overlap with material indexed in the local reference library.

---

## 2. Current Milestone Limitations (M4 — Visual AI)

1. **Analysis Pipeline Stages M5–M8 Not Yet Implemented:**
   - **Pairwise Only (No Library-Wide Index Yet):** M4 compares two user-selected local videos at a time across exact SHA-256, perceptual hashes (`pHash`/`dHash`/HSV), and ONNX CLIP/SigLIP embeddings. Library-wide sub-linear USearch vector indexing & reference collections arrive in M5.
   - **No Temporal Segment Alignment Yet:** M4 ranks individual frame pairs side-by-side; continuous temporal sequence alignment (RANSAC / DTW), mirror/crop/speed-change benchmark verification, and segment grouping arrive in M7.
   - **No Audio Fingerprinting or PDF Risk Reports Yet:** Chromaprint local audio fingerprinting arrives in M6, and explainable risk classification + PDF report export arrive in M8.
2. **ONNX Model Weights Are Opt-In:**
   - No AI model weights are bundled in the source repo or downloaded automatically. Users explicitly download a pinned SHA-256 model or import a local `.onnx` file in **Settings → Models**; without an installed model, visual comparison operates offline using exact frame hashes, `pHash`, `dHash`, and HSV histograms and clearly discloses that AI embeddings were not used.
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
