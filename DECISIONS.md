# Kakapo VG — Architecture Decision Records (ADRs)

All major architectural, model, runtime, licensing, and storage decisions are recorded here with context, rationale, and tradeoffs.

---

## ADR-001: Tauri 2 + Rust Host Supervising a Local Python 3.12 Sidecar
- **Status:** Accepted
- **Context:** Kakapo VG requires native macOS/Windows desktop packaging, low idle memory (< 8 GB RAM baseline), strict local privacy, and rich Python CV/ML/audio tooling (PySceneDetect, OpenCV, ONNX Runtime, USearch, Chromaprint).
- **Decision:** Use **Tauri 2 (Rust)** for window lifecycle, native OS dialogs, security boundaries, and process supervision, communicating with a managed **Python 3.12** sidecar over loopback (`127.0.0.1`) with an ephemeral port and 256-bit CSPRNG token passed via stdin.
- **Consequences:** React never touches the filesystem or sidecar HTTP token directly; crashes in Python media decoding or ML inference do not take down the desktop shell and can be recovered cleanly. Requires platform-specific PyInstaller sidecar packaging and signing in M10.

---

## ADR-002: Reject Apple MobileCLIP Weights; Select OpenCLIP ViT-B/32 (MIT) + SigLIP Base (Apache 2.0) Vision-Only ONNX Towers
- **Status:** Accepted
- **Context:** Section 3.3 and Section 13 require fast, accurate local CLIP-family embeddings that run within an 8 GB RAM budget on Apple M2 and Windows x64 AND permit lawful commercial/desktop distribution.
- **Research Findings (2026-12-28):**
  - **Apple MobileCLIP official weights:** Code is MIT, **official pretrained weights are governed by the Apple Machine Learning Research Model Terms of Use (Research-Only / Non-Commercial)**. Rejected for Kakapo VG distribution.
  - **OpenCLIP `ViT-B-32` (`laion2b_s34b_b79k`):** Released under the **MIT License**. Exporting **only the vision encoder** to static `224×224` ONNX halves size and memory (~335 MB FP32 / ~170 MB FP16 / ~88 MB INT8; ~350–600 MB runtime RAM) because Kakapo VG performs image-to-image matching and does not need the text tower.
  - **Google `siglip-base-patch16-224`:** Released under **Apache 2.0** (commercially permissive with notices). Vision-only ONNX tower provides finer 16×16 patch resolution (768-dim) as an opt-in high-accuracy tier.
- **Decision:** Standardize on vision-only ONNX exports of OpenCLIP ViT-B/32 (`laion2b_s34b_b79k`, FP32 ~335 MB, MIT) and SigLIP-base-patch16-224 (`onnx_int8` ~90 MB recommended for 8 GB RAM + `onnx_fp16` ~178 MB, Apache-2.0), pinned by exact Hugging Face LFS SHA-256 checksums in `model_versions` with explicit user-triggered HTTPS download (host-allowlisted to `huggingface.co`/`hf.co`) or air-gapped local `.onnx` file import.

---

## ADR-009: ONNX Runtime Cross-Platform Packaging (`onnxruntime` + `onnxruntime-directml`) & Privacy Guard
- **Status:** Accepted (M4, 2026-12-28)
- **Context:** Windows x64 requires `onnxruntime-directml` to expose `DmlExecutionProvider`, while macOS arm64/Linux use standard `onnxruntime` (which bundles `CoreMLExecutionProvider` on macOS). Additionally, ONNX Runtime logs telemetry device-ID initialization warnings and exposes `AzureExecutionProvider` in `get_available_providers()` by default.
- **Decision:** Pin `"onnxruntime>=1.19.0,<2.0; sys_platform != 'win32'"` (`1.32.0`) and `"onnxruntime-directml>=1.19.0,<2.0; sys_platform == 'win32'"` (`1.24.4`) in `engine/pyproject.toml` (both verified compatible with Python 3.12 + NumPy 2.5.5 via `uv.lock`). Call `onnxruntime.disable_telemetry_events()`, filter non-local cloud providers (`AzureExecutionProvider`) out of hardware diagnostics, and always wrap hardware session initialization with mandatory `CPUExecutionProvider` fallback.

---

## ADR-003: ONNX Runtime Hardware Acceleration Policy (CoreML / DirectML + Mandatory CPU Fallback)
- **Status:** Accepted
- **Context:** Hardware acceleration varies across Apple Silicon (`CoreMLExecutionProvider`) and Windows DirectX 12 GPUs (`DmlExecutionProvider`).
- **Research Findings:**
  - CoreML EP silently falls back to CPU for unsupported quantized/dynamic ops and incurs slow first-run `.mlmodelc` compilation if input shapes fluctuate.
  - DirectML EP can incur `Memcpy` penalties and perform slower than multi-threaded CPU on low-end iGPUs.
- **Decision:** Always export **fixed static shapes** (`batch × 3 × 224 × 224`), cache CoreML compiled artifacts under `<data_dir>/models/cache/`, probe available EPs at runtime, never assume hardware acceleration succeeds, and provide deterministic `CPUExecutionProvider` fallback and user override in Settings.

---

## ADR-004: USearch (`usearch`) as Default Local Vector Index Behind a Swappable Interface
- **Status:** Accepted
- **Context:** M5 requires a fast, low-RAM, cross-platform local vector database for Python 3.12 on both macOS `arm64` and Windows `x64`.
- **Research Findings:**
  - `hnswlib` / `chroma-hnswlib` frequently lacks prebuilt wheels on minor Python releases and triggers C++/MSVC source build failures on Windows.
  - `faiss-cpu` pip wheels have uneven macOS `arm64` support and external BLAS/MKL DLL sensitivity on Windows.
  - `usearch` (Apache 2.0) ships reliable prebuilt Python 3.12 wheels for macOS `arm64` and Windows `x64`, supports ARM NEON / x86 AVX2 SIMD, memory-mapped zero-copy index loading (`view()`), and `f16` storage.
- **Decision:** Use **USearch** (`usearch==2.26.6`, Apache-2.0) behind an internal `VectorIndexBackend` protocol (`engine/kakapo_vg_engine/indexing/backend.py`, active in M5) so FAISS can be benchmarked or swapped without schema changes. Load snapshots with `view=False` and swap atomically via temp file + SHA-256 verification + `os.replace` so Windows file locking never blocks updates or rebuilds.

---

## ADR-005: Offline-First Dual-Engine Local Audio Fingerprinting (Chromaprint Primary + PCM Chromagram Fallback)
- **Status:** Accepted (Updated M6, 2026-12-29)
- **Context:** AcoustID's public web service API prohibits uncontracted commercial use and requires internet connectivity. Additionally, end-user machines (or fresh CI/dev environments) may not always have `fpcalc` installed on `PATH`.
- **Decision:** Build local audio fingerprinting around **Chromaprint (`fpcalc -algorithm 2 -raw -json -length 0`, `chromaprint_fpcalc_v2`) as primary** invoked as an external subprocess on engine-controlled ephemeral `11,025 Hz` mono PCM WAVs, paired with a **transparent pure-FFmpeg/NumPy PCM chromagram fallback (`chroma_subfp_v1`)** when `fpcalc` is absent. Store raw 32-bit sub-fingerprints in SQLite (`audio_fingerprints`) with strict per-algorithm isolation (`algorithm` column — cross-algorithm comparison is blocked and reported transparently), mask silent patches (`rms < 1.5e-3`) to zero to prevent Chromaprint silence bias-hash collisions, and match locally via a 3-band 16-bit inverted index + offset-delta histogramming + vectorized sliding-window Hamming BER verification. Keep AcoustID external lookup strictly optional, disabled by default (M9).

---

## ADR-006: Strict LGPL Subprocess Isolation for FFmpeg & Chromaprint Releases
- **Status:** Accepted
- **Context:** Local Homebrew `ffmpeg` (`9.0.1`) is compiled with `--enable-gpl --enable-version3` (`libx264`, `libx265`), which cannot be bundled inside a non-GPL desktop installer.
- **Decision:**
  1. Invoke `ffmpeg`, `ffprobe`, and `fpcalc` **exclusively as external CLI subprocesses** (`shell=False`, never linked into Rust or Python).
  2. During local development (M1–M9), allow system-installed `ffmpeg`/`ffprobe` with runtime version/license reporting in Diagnostics.
  3. For M10 installers, compile/package strictly **LGPLv2.1+** builds (compiled without `--enable-gpl` and without `--enable-nonfree`), ship LGPL notices, allow user binary substitution, and host exact FFmpeg/Chromaprint source tarballs.

---

## ADR-007: Normalized 22-Table SQLite Schema from M1 with External Binary Artifact Storage
- **Status:** Accepted
- **Context:** Deferring schema tables causes risky mid-project migrations and risks breaking user reference libraries during upgrades.
- **Decision:** Ship the full normalized 22-table schema in Alembic migration `0001_initial_schema.py` during M1 (with `PRAGMA foreign_keys = ON` and WAL mode). Store large artifacts (frames, float16/float32 embeddings, vector indexes, PDFs) as versioned files under `<data_dir>/artifacts/` referenced by relative path and SHA-256, never as JSON arrays inside SQLite.

---

## ADR-008: Python 3.12 (`>=3.11,<3.13`) Runtime Pin
- **Status:** Accepted
- **Context:** System macOS `/usr/bin/python3` is 3.9.6 (EOL/unsupported) while Homebrew's default `python3` is 3.14.2 (too new for ML/ONNX/OpenCV binary wheels). Both `3.11.14` and `3.12.14` are installed and managed via `uv`.
- **Decision:** Target `requires-python = ">=3.11,<3.13"` and lock development & packaging to **CPython 3.12** via `uv`.

---

## ADR-010: Profile-Aware Query-Time Transformation Robustness & RANSAC/DP Temporal Alignment (1× Reference Index)
- **Status:** Accepted (M7, 2026-12-29)
- **Context:** Supporting cropped, mirrored, letterboxed, color-graded, subtitled, and speed-changed clips on an 8 GB RAM baseline requires resisting false positives on same-palette unrelated footage without multiplying the on-disk and in-memory USearch vector index by `3×–6×`.
- **Decision:**
  1. **Keep the reference USearch index strictly at `1×` size** and perform transformation robustness at **query time**, bounded by the active processing profile (`Eco`: single-pass; `Balanced`: symmetric matte border trimming + horizontal mirror + `64×36` multi-scale `TM_CCOEFF_NORMED` ZNCC crop verification; `Performance`: adds an in-memory 75% center-crop ONNX query pass reusing the single resident session).
  2. **Require symmetric opposing matte bars with a sharp content-edge step** for border trimming (`detect_and_trim_borders`) so natural skies and smooth backdrops are never mistakenly clipped.
  3. **Align sparse multi-signal frame correspondences via iterative RANSAC diagonal line fitting (`0.65×–1.55×` speed) + monotonic DP chaining**, requiring `>= 2` supporting keyframes per segment and rejecting low-ZNCC hash collisions.
  4. **Persist visual, audio, and fused multimodal segments + separated `match_evidence` directly into existing SQLite tables** (`matches`, `match_segments`, `match_evidence`) with zero Alembic migration needed, exposing preliminary local match tiers while deferring formal configurable risk reports and PDF export to M8.

---

## ADR-011: Pure-Python ReportLab Offline PDF Export, Deterministic Risk Policy & Backend `batch_analyze`
- **Status:** Accepted (M8, 2026-12-29)
- **Context:** M8 requires deterministic, archivable offline PDF + Markdown investigation reports (embedding matched keyframe previews) across macOS `arm64` and Windows `x64`, transparent non-legal risk classification, and multi-video batch scanning within the 8 GB RAM baseline without adding heavy native rendering runtimes (Chromium/WeasyPrint/Cairo/Pango).
- **Decision:**
  1. **Use `reportlab` (`4.5.1`, BSD-3-Clause)** with PDF Base-14 typography (`Helvetica`/`Courier`) and Pillow JPEG thumbnails (capped at 6 evidence pairs), strictly XML-escaping all dynamic text, persisting PDFs inside `<data_dir>/artifacts/reports/{report_id}/report.pdf`, and exporting to user-selected paths via Rust's validated atomic Save-As command (`export_report_file` + `dialog:allow-save`) so Python never writes outside `<data_dir>`.
  2. **Implement deterministic `risk-policy-v1`** explicitly mapping `0` searched references or unextracted media to `REVIEW_REQUIRED` (never false `LOW`), recording manual `matches.review_notes` and self-reported `licensing_verified` flags transparently without overriding similarity signals.
  3. **Orchestrate multi-video batch scans in the backend (`POST /v1/scans/batch`, `job_type='batch_analyze'`)** running strictly sequentially (`1` clip at a time) through scenes/frames, visual embeddings, audio fingerprinting, temporal matching, and report generation with per-video error isolation, cooperative cancellation, and retry—requiring zero SQLite schema migrations.
