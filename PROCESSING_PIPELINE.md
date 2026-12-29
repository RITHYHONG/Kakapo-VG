# Kakapo VG — Multi-Layer Processing Pipeline

Kakapo VG deliberately avoids relying on a single neural model or opaque score. Every video investigation flows through a staged, deterministic, resource-bounded pipeline orchestrated by the persisted 13-state job engine.

---

## 1. Processing Job State Machine

```
QUEUED
  └─▶ INITIALIZING
        └─▶ EXTRACTING_METADATA      [M1 — Active]
              └─▶ EXTRACTING_FRAMES  [M2 — Active]
                    └─▶ DETECTING_SCENES        [M3 — Active]
                          └─▶ GENERATING_EMBEDDINGS   [M4 — Active]
                                └─▶ ANALYZING_AUDIO         [M6]
                                      └─▶ SEARCHING_REFERENCES    [M5 — Active]
                                            └─▶ MATCHING_SEGMENTS       [M7]
                                                  └─▶ GENERATING_REPORT       [M8]
                                                        └─▶ COMPLETED
Any active state ──▶ CANCELLED (cooperative user cancel)
Any active state ──▶ FAILED    (persisted error_code, error_message, recoverable flag)
```

- Every state transition is persisted atomically in `scan_jobs` and appended to `scan_job_events`.
- Jobs only enter `COMPLETED` after all artifacts are flushed to disk and all database rows commit cleanly.

---

## 2. Stage-by-Stage Architecture

### Stage 1 — Media Validation & Metadata Extraction (M1/M2)
- Reject non-regular files, broken paths, and unsupported/corrupted streams via `ffprobe -v error -print_format json -show_format -show_streams` (invoked with argv array only, never shell strings).
- Stream SHA-256 checksum in 1 MiB chunks (`O(1)` memory) to catch exact file duplicates immediately.
- Persist container, resolution, FPS, video/audio codecs, bitrate, stream counts, audio availability, and creation timestamps.

### Stage 2 — Poster Thumbnails, Preview Proxies & Frame Extraction (M2 / M3)
- **Poster Thumbnails (M2):** Automatically extracts a `640×360` max JPEG poster (`artifacts/thumbnails/{video_id}/poster.jpg`, persisted in `video_assets`) during video import using safe argv-only FFmpeg.
- **Local Video Preview (M2):** Streams WebView-native MP4/MOV/WebM directly over Rust's ID-only `kakapomedia` byte-range protocol (`2 MiB` chunk cap), and provides on-demand local 720p preview proxies (fast lossless remux for H.264/AAC MKV, or web-safe H.264/VP9 transcode) for MKV/AVI/unsupported codecs.
- **Scene Detection & Representative Keyframes (M3):** Default `scene` mode runs **PySceneDetect** (`AdaptiveDetector` default, `ContentDetector` option, `Low` / `Default` / `High` sensitivity presets, `0.6 s` minimum scene length, `auto_downscale=True`, `start_in_scene=True`) inside `DETECTING_SCENES`, persists `scenes` boundaries, and extracts inset representative keyframes per shot (1 midpoint for short shots `<= 3 s`, 3 inset frames for medium shots, periodic anchors for long continuous shots) with intra-scene Pillow near-duplicate pruning and `extracted_frames.scene_id` linkage.
- **Additional Sampling Modes (M2):**
  - **Adaptive (`adaptive`):** Finer interval pass with Pillow 8×8 grayscale mean-absolute-difference pruning of consecutive static duplicate frames while enforcing a maximum timestamp gap.
  - **Fixed (`fixed`):** Uniform interval sampling (`Eco` 5.0 s / `Balanced` 2.5 s / `Performance` 1.0 s, or custom 0.5–30.0 s).
  - **High Accuracy (`high_accuracy`):** Dense `<= 1.0 s` sampling up to `1280px` long edge for detailed inspection.
- Store frame dimensions, exact timestamp, `scene_id`, SHA-256, and disk pointer (`extracted_frames`).

### Stage 3 — Multi-Layer Visual Similarity & Reference Library Indexing (M4–M5 Active)
1. **Exact File & Frame Match (M1/M4):** File SHA-256 and per-frame SHA-256 equality checks against `videos` and `extracted_frames`.
2. **Perceptual Filtering (`perceptual-v1`, M4):** Computed automatically after keyframe extraction (and lazily backfilled for pre-M4 frames during comparison): 64-bit 2D-DCT `pHash`, 64-bit horizontal `dHash` (vectorized Hamming distance), and L2-normalized 128-bin (`8×4×4`) 3D HSV color histogram stored as compact `<f4` bytes (`512` bytes/frame) in `frame_fingerprints`.
3. **AI Visual Embeddings (ONNX Runtime, M4):**
   - **Pinned Open-Source Vision Catalog (User-Triggered Download or Air-Gapped `.onnx` Import):**
     - **Google `siglip-base-patch16-224` (`onnx_int8`, ~90 MB, Apache-2.0, 768-dim):** Recommended default for 8 GB RAM systems.
     - **Google `siglip-base-patch16-224` (`onnx_fp16`, ~178 MB, Apache-2.0, 768-dim):** Higher-precision half-precision option.
     - **OpenCLIP `ViT-B-32` (`laion2b_s34b_b79k`, `onnx_fp32`, ~335 MB, MIT, 512-dim):** Classic visual baseline.
   - **Single-Model Residency & Hardware Providers:** Loads at most one `InferenceSession` at a time (evicting + `gc.collect()` on switch or uninstall); selects `CoreMLExecutionProvider` (macOS Apple Silicon, `.mlmodelc` cache in `<data_dir>/models/cache/`) or `DmlExecutionProvider` (Windows DX12) with automatic `CPUExecutionProvider` fallback and `ort.disable_telemetry_events()`.
   - **Batching & External Binary Storage:** Profile-bounded micro-batches (`Eco: 4`, `Balanced: 8`, `Performance: 16`); unit-normalized `<f4` vectors written atomically to `artifacts/embeddings/{video_id}/{model_version_id}.bin` and indexed via offsets + deterministic 63-bit `vector_key` in `frame_embeddings`.
   - **Pairwise Multi-Layer Comparison (M4):** `POST /v1/videos/compare` evaluates separated exact, perceptual, HSV, and ONNX cosine signals across two local videos and surfaces side-by-side frame previews with timestamps and explicit non-legal limitation notices.
4. **Vector Candidate Retrieval & Reference Library Indexing (M5 — Active):**
   - **USearch Cosine HNSW Index (`usearch==2.26.6`, Apache-2.0):** Managed behind `VectorIndexBackend` in `engine/kakapo_vg_engine/indexing/`, persisted atomically to `artifacts/indexes/visual_{index_version_id}.usearch` with SHA-256 verification and `view=False` memory-safe loading (avoiding Windows file-lock hazards on atomic swaps).
   - **Incremental Auto-Indexing:** Reference videos automatically index into the active `index_versions` snapshot after embedding generation (`videos.indexing_status = 'indexed'`); subsequent index requests skip unchanged embeddings/vectors unless `force=true`, and index rebuilds reuse persisted `.bin` embeddings without re-running ONNX inference.
   - **Multi-Reference & Collection-Scoped Search (`POST /v1/library/search`):** Executes sub-linear batch vector search (`top-K` per query frame), filters to optional `reference_collections` membership, verifies each candidate reference across separated exact, perceptual, HSV, and AI cosine metrics, and falls back transparently to perceptual frame hashing when no ONNX model or vector index is installed yet.
   - **Integrity, Backups & Recovery:** Supports on-demand SHA-256 + key-parity verification (`POST /v1/index/verify`), verified backups + manifests (`db/backups/indexes/`), startup corruption reconciliation, and one-click full index rebuilds (`POST /v1/index/rebuild`).

### Stage 4 — Transformation Robustness Strategy (M7)
To detect transformed reused footage without blowing up false positives:
- **Mirroring:** Optional horizontal-flip query embedding pass (or dual-orientation query in Balanced/Performance profiles).
- **Cropping / Aspect Ratio / Borders:** Automatic letterbox/pillarbox border trimming prior to embedding + optional multi-crop (center + 4-quadrant) query in Performance/High-Accuracy mode.
- **Color Grading / Brightness / Contrast / Subtitles / Watermarks:** Handled natively by CLIP/SigLIP semantic invariance combined with temporal sequence verification.
- **Speed Changes (0.75×–1.5×):** Handled during temporal alignment via diagonal slope tolerance / dynamic time warping (DTW).
- No transformation will be claimed as supported until it passes ground-truth benchmark tests in `TEST_REPORT.md`.

### Stage 5 — Independent Audio Fingerprinting (M6)
- Extract mono 11,025 Hz PCM audio via FFmpeg into temporary scratch space (deleted immediately after fingerprinting).
- Generate raw 32-bit Chromaprint sub-fingerprints (`fpcalc -raw` / `libchromaprint`).
- Index sub-fingerprints in a local inverted index keyed by masked bit-segments for rapid offline lookup.
- Align candidate audio matches using **offset-delta histogramming** (finding coherent `t_ref - t_query` peaks) and compute bit-error rate (BER) over the aligned window to separate exact recording reuse from merely similar-sounding audio.

### Stage 6 — Temporal Sequence Alignment & Segment Grouping (M7)
Single matching frames are **never** sufficient to classify reused footage.
- Build a sparse `(query_time, ref_time, similarity)` match graph for each candidate reference video.
- Detect consistent diagonal chains (`Δt_ref ≈ speed_factor × Δt_query`) via RANSAC / Hough offset voting + bounded Dynamic Time Warping (DTW) to tolerate speed changes and dropped frames.
- Merge contiguous supporting matches within a configurable gap tolerance into `match_segments` recording:
  - `query_start_sec`–`query_end_sec`
  - `ref_start_sec`–`ref_end_sec`
  - `matched_duration_sec`, `supporting_frame_count`, `confidence_score`, and `transformation_indicators`.

### Stage 7 — Explainable Risk & Evidence Aggregation (M8)
Separate detection signals cleanly — never output an arbitrary ungrounded percentage:
- **LOW:** No statistically significant temporal visual or audio matches found across the searched local references.
- **MEDIUM:** Moderate visual similarity or short/ambiguous segments detected; requires manual review.
- **HIGH:** Strong evidence across sustained temporal visual alignment, exact duplication, and/or high-confidence audio fingerprint match.
- **REVIEW_REQUIRED:** Conflicting signals, partial/corrupted media, degraded transforms, or insufficient reference coverage.

Every report explicitly lists: searched reference count, online discovery status (`local_only` vs. `local_and_online`), audio check status, licensing verification status (default `false`), algorithm/model versions, and formal limitations.

---

## 3. Hardware & Resource Profiles (8 GB RAM Baseline)

| Setting | Eco | Balanced (Default) | Performance |
|---|---|---|---|
| Target Peak RAM | ≤ 1.2 GB | ≤ 2.5 GB | ≤ 4.0 GB |
| Max Concurrent Jobs | 1 | 1 | 2 (if system RAM ≥ 16 GB; clamped to 1 on 8 GB) |
| Frame Sampling | Fixed 5.0 s + scenes | Adaptive 2.5 s + scenes | Dense 1.0 s + scenes |
| Embedding Batch Size | 4 | 8 | 16 |
| Mirror / Multi-Crop Pass | Disabled | Mirror check only | Mirror + border trim + multi-crop |
| Execution Provider | CPU (predictable RAM) | CoreML / DirectML → CPU fallback | CoreML / DirectML → CPU fallback |
