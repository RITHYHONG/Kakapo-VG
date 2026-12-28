# Kakapo VG — Known Limitations

This document transparently lists both **structural product limitations** (inherent to any local copyright investigation tool) and **current milestone limitations** (capabilities not yet implemented in M1).

---

## 1. Structural & Legal Limitations (Permanent)

1. **Not YouTube Content ID or Meta Rights Manager:** Kakapo VG has no access to proprietary platform copyright databases (YouTube Content ID, Meta Rights Manager, TikTok internal audio/video matching). Matches are detected strictly against the user's local reference library (and optional public sources in M9).
2. **No Legal Determination:** A `LOW` risk result means no significant match was found in the searched references — it **never** proves a video is copyright-free, licensed, or legally safe to publish. Conversely, a `HIGH` similarity match does not prove ownership or absence of fair use / licensing.
3. **Reference Coverage Dependency:** Local visual and audio similarity detection can only identify overlap with material indexed in the local reference library.

---

## 2. Current Milestone Limitations (M1 — Desktop Foundation)

1. **Analysis Pipeline Stages M2–M8 Not Yet Implemented:**
   - Frame extraction & thumbnails (M2), PySceneDetect scene boundaries (M3), ONNX CLIP/SigLIP embeddings & perceptual hashes (M4), USearch vector indexing & collections (M5), Chromaprint audio fingerprinting (M6), temporal sequence alignment (M7), and explainable risk reports / PDF export (M8) are not implemented yet.
   - UI sections for Analysis Results and Reference Library clearly disclose their M1 scope and display only real SQLite records (zero mocked matches or synthetic scores).
2. **Online Source Discovery (M9):** Not implemented; strictly disabled by default.
3. **Cross-Platform Installers & LGPL Binary Bundling (M10):**
   - Local development relies on system-installed `ffmpeg`/`ffprobe` (Homebrew FFmpeg on this host uses `--enable-gpl`, which is unsuitable for commercial redistribution and will be replaced by an LGPLv2.1+ build at M10).
   - Windows x64 compilation and DirectML validation have not yet been executed on Windows hardware (scheduled via Windows CI in M10 and tested as each cross-platform layer lands).
   - PyInstaller sidecar freezing, macOS Notarization, and Windows Authenticode signing are scheduled for M10.
4. **Local Audio Dependency (`fpcalc`):**
   - `fpcalc` (Chromaprint) is not installed on the current host yet (required starting at M6).
