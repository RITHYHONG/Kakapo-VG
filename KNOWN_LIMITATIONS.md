# Kakapo VG — Known Limitations

This document transparently lists both **structural product limitations** (inherent to any local copyright investigation tool) and **release boundaries** as of **v1.0.0 (M10)**.

---

## 1. Structural & Legal Limitations (Permanent)

1. **Not YouTube Content ID or Meta Rights Manager:** Kakapo VG has no access to proprietary platform copyright databases (YouTube Content ID, Meta Rights Manager, TikTok internal audio/video matching). Matches are detected strictly against the user's local reference library (and optional public sources in M9).
2. **No Legal Determination:** A `LOW` risk result means no significant match was found in the searched references — it **never** proves a video is copyright-free, licensed, or legally safe to publish. Conversely, a `HIGH` similarity match does not prove ownership or absence of fair use / licensing.
3. **Reference Coverage Dependency:** Local visual and audio similarity detection can only identify overlap with material indexed in the local reference library.

---

## 2. Release Scope & Technical Boundaries (`v1.0.0` / M10)

1. **Deterministic Risk Policy & Self-Reported Licensing Attestation:**
   - M8 uses fixed, transparent, conservative risk thresholds (`risk-policy-v1`); user-customizable threshold sliders in Settings are intentionally not exposed to avoid misconfigured classifications.
   - The optional `licensing_verified` attestation checkbox and note are strictly self-reported user annotations embedded into reports for record-keeping—Kakapo VG never independently validates legal ownership, licensing agreements, or fair-use claims, and marking licensing verified never suppresses a `HIGH` similarity match category.
   - Embedded PDF frame previews are capped at the top 6 matched keyframe pairs per report to keep PDF file size and RAM bounded on 8 GB systems (all aligned segments and evidence rows remain documented in full in the tables and Markdown export).
2. **Transformation Robustness Bounds (Benchmarked vs. Unclaimed):**
   - Verified offline benchmarks cover exact copies, resizing (`640×360 → 320×180`), up to 20% center and off-center crops, horizontal mirroring (`hflip`), symmetric dark/bright matte letterbox/pillarbox borders, brightness/contrast/hue/saturation grading, bottom subtitle bars + corner watermarks, speed changes (`0.8×–1.25×`, engine bounds `0.65×–1.55×`), frame-rate conversion (`24 → 12 fps`), and audio-only reuse.
   - **Not claimed as supported:** Extreme crops (`> 30%` area removed), arbitrary `90°`/`180°` rotations, heavily nested Picture-in-Picture (PiP) layouts, extreme speed changes outside `0.65×–1.55×`, or heavily blurred/abstracted edits are not yet benchmarked and may miss recall.
   - Visual temporal alignment requires at least `2` monotonically aligned supporting keyframes per segment (single isolated frame hits are rejected to control false positives; very short reused cuts `< 1.5 s` may require denser frame sampling or High Accuracy extraction).
3. **Local Audio Fingerprinting Scope & Speed-Change Bounds:**
   - Chromaprint (`chromaprint_fpcalc_v2`) and the pure-NumPy PCM fallback (`chroma_subfp_v1`) detect exact, re-encoded, gain-adjusted, and offset-embedded copies of the same recording; heavily pitch-shifted, time-stretched (`±15%+`), or heavily voice-over-masked music may reduce recall, and clips shorter than `~2.3 s` cannot form a 16-frame acoustic fingerprint patch.
   - Fingerprints generated under `chromaprint_fpcalc_v2` and `chroma_subfp_v1` are strictly isolated and never cross-matched. If `fpcalc` is installed later, previously indexed references should be re-analyzed to match under Chromaprint.
   - Optional AcoustID v2 cloud lookups are disabled by default and require both explicit opt-in and local Chromaprint `fpcalc` (when only `chroma_subfp_v1` is available, AcoustID lookup returns `FPCALC_REQUIRED_FOR_ACOUSTID` while offline audio matching stays unaffected).
4. **ONNX Model Weights & Vector Index Behavior:**
   - No AI model weights are bundled in the source repo or downloaded automatically. Without an installed ONNX model and active vector index, `Search Reference Library` transparently falls back to local exact & perceptual frame hashing and discloses this in the result limitations.
   - Switching the active ONNX model in **Settings → Models** preserves prior-model indexes in `index_versions` and marks references indexed only under a different model as `stale` until indexed/rebuilt under the newly selected model.
   - Hardware acceleration (`CoreMLExecutionProvider` on Apple Silicon, `DmlExecutionProvider` on Windows) may fall back to `CPUExecutionProvider` for specific quantized INT8 ops; Kakapo VG handles this automatically and reports the active provider.
5. **Non-Native Container Preview (MKV / AVI / Exotic Codecs):**
   - Embedded WKWebView (macOS) and WebView2 (Windows) cannot natively decode Matroska (`.mkv`), AVI (`.avi`), or certain non-standard codecs inside `<video>`. Kakapo VG detects these cleanly and provides an on-demand local preview proxy (fast remux when H.264/AAC, or 720p transcode) plus keyframe filmstrip browsing without touching original source files.
6. **Optional Online Source Discovery Bounds (M9):**
   - Strictly disabled by default (`privacy.online_discovery_enabled = false`); zero outbound requests occur without explicit user initiation.
   - Public oEmbed metadata lookup supports YouTube and Vimeo URLs only; arbitrary non-oEmbed websites are saved as manual reference links without scraping destination HTML.
   - YouTube Data API v3 searches public text metadata only under the user's own Google Cloud project quota (`100 units` per `search.list` out of `10,000 units/day` default) and never queries YouTube Content ID.
   - AcoustID public API v2 is free strictly for non-commercial use (commercial use requires a license from AcoustID OÜ), enforces a `3 req/s` limit, and transmits only a compact Chromaprint fingerprint + duration (never raw audio).
   - Manual reverse-image search helpers reveal local keyframe files and open verified search engines in the user's browser without ever uploading frames automatically.
   - External source candidates are documented separately in M8/M9 reports (`scan_scope = local_and_online`) and never automatically alter the deterministic local similarity risk category or prove legal ownership/licensing.
7. **Cross-Platform Installers, Architectures & Code-Signing (M10 / `v1.0.0`):**
   - Official M10 installers target **macOS Apple Silicon (`arm64` `.dmg`)** and **Windows (`x64` `.msi` / NSIS `.exe`)**. Intel macOS (`x86_64`) and Linux desktop installers are out of scope for `v1.0.0`.
   - Production macOS notarization and Windows Authenticode signing activate automatically in `.github/workflows/release.yml` when repository signing secrets are configured (see [PACKAGING.md](PACKAGING.md)); builds produced without signing secrets are ad-hoc / unsigned and will trigger standard OS Gatekeeper / SmartScreen prompts until signed with production certificates.
   - Local development checkouts continue to use system-installed `ffmpeg`/`ffprobe`/`fpcalc` (e.g., Homebrew GPL FFmpeg is surfaced transparently in Diagnostics as `Dev GPL build` and is strictly blocked from release packaging by `scripts/verify_lgpl_binaries.py`).
   - Built-in automatic self-updating (`tauri-plugin-updater`) is not enabled in `v1.0.0` to maintain zero background network calls on startup.
