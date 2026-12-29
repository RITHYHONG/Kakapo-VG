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
                                └─▶ ANALYZING_AUDIO         [M6 — Active]
                                      └─▶ SEARCHING_REFERENCES    [M5/M7 — Active]
                                            └─▶ MATCHING_SEGMENTS       [M7 — Active]
                                                  └─▶ GENERATING_REPORT       [M8 — Active]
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

### Stage 4 — Transformation Robustness Strategy (M7 — Active)
Profile-aware **query-time augmentation** keeps the local USearch reference index strictly at `1×` storage size (`engine/kakapo_vg_engine/matching/transforms.py`):
- **Symmetric Matte Border Trimming (`detect_and_trim_borders`):** Detects opposing dark/bright matte letterbox or pillarbox bars (`std <= 5.0` with a sharp content-edge step `>= 8.0` and balanced opposing bar thickness) without falsely clipping natural skies or studio gradients, re-computing `pHash`/`dHash` and spatial patches on the active content rectangle.
- **Mirroring (`hflip`):** Computes horizontally flipped perceptual hashes, flipped `64×36` spatial patches, and (when an active ONNX vision model is installed) an in-memory horizontally flipped query embedding pass via `OnnxVisualEmbedder.embed_in_memory_images(...)` (reusing the single resident session) queried against the existing `1×` USearch index.
- **Cropping, Subtitles, Watermarks & Color Grading:** Evaluates `64×36` grayscale structural zero-mean normalized cross-correlation (`ZNCC`) across full-frame, subtitle-resilient middle band (`[10%..78%]` height), horizontal mirror, and bidirectional multi-scale `cv2.matchTemplate(..., TM_CCOEFF_NORMED)` (`0.70–0.86` scales in both query-in-ref and ref-in-query directions). `ZNCC` is naturally invariant to linear brightness/contrast shifts and rejects unrelated same-palette scenes and low-texture frames (`std < 6.0`). In `Performance` mode, an additional in-memory 75% center-crop ONNX query pass boosts cropped candidate recall.
- **Speed Changes (`0.65×–1.55×`) & Frame Rate Changes:** Handled natively during Stage 6 temporal alignment via RANSAC slope estimation and least-squares speed refitting.
- All 14 ground-truth transformation and negative-control benchmarks are verified in `TEST_REPORT.md`.

### Stage 5 — Independent Audio Fingerprinting (M6 — Active)
- Extract ephemeral mono `11,025 Hz` 16-bit PCM WAV via FFmpeg (`-vn -sn -dn -ac 1 -ar 11025 -c:a pcm_s16le`) into the isolated job temp directory and delete it immediately after fingerprinting (`normalized_relative_path = NULL`).
- Dual-engine local sub-fingerprint generation (`engine/kakapo_vg_engine/audio/`):
  - **Primary (`chromaprint_fpcalc_v2`):** Runs external Chromaprint `fpcalc -algorithm 2 -raw -json -length 0` on the engine-controlled temp WAV, packing raw 32-bit sub-fingerprints (`~0.1238 s` step) into `<u4` BLOBs in `audio_fingerprints` and zero-masking silent patches (`rms < 1.5e-3`) so silent sections never collide on Chromaprint's constant silence bias hash.
  - **Fallback (`chroma_subfp_v1`):** Pure-NumPy STFT (`4096` Hann window, `1365` hop) 12-bin semitone chromagram with 16 deterministic 2D time-frequency contrast filters quantized into 2-bit Gray codes (32-bit sub-fingerprints at the exact same `~0.1238 s` cadence), strictly isolated from `chromaprint_fpcalc_v2` by `algorithm`.
- **Offline Multi-Band Inverted Index & Aligned Segment Matching (`matcher.py`):**
  - Indexes active sub-fingerprints via three 16-bit projections (`hi16`, `lo16`, `even16`) across standalone reference audio tracks and video-derived reference soundtracks (optionally scoped by Reference Collection).
  - Performs offset-delta histogram voting (`±1` step tolerance, up to 6 peaks per reference for repeated cues), followed by vectorized sliding-window Hamming BER verification (`np.bitwise_count`) with acoustic entropy guard (`>= 3` distinct non-zero hashes).
  - Separates matches transparently into `exact_recording_match` (`>= 88%` bit sim / `BER <= 0.12`), `probable_audio_reuse` (`78–88%`), and `partial_acoustic_overlap` (`72–78%`), surfacing aligned `query_start..end ↔ ref_start..end` timestamps with click-to-seek preview and non-legal disclosures.

### Stage 6 — Temporal Sequence Alignment & Multimodal Aggregation (M7 — Active)
Single matching frames are **never** sufficient to classify reused footage (`engine/kakapo_vg_engine/matching/temporal.py` & `aggregator.py`).
- **Sparse Multi-Signal Correspondence Graph:** Combines exact SHA-256 frame matches, ONNX CLIP/SigLIP cosine similarity (original + mirrored), perceptual `pHash`/`dHash` similarity (original + border-trimmed + mirrored), HSV color histograms, and `64×36` spatial `ZNCC` (full, middle-band, mirrored, and multi-scale cropped), bounded to top-K matches per query frame with a low-ZNCC rejection guard against coincidental hash collisions.
- **Iterative RANSAC + Monotonic DP Alignment:** Evaluates constant-offset (`1.0×` prior) and pairwise-slope (`0.65×–1.55×`) diagonal hypotheses, extracts optimal strictly monotonic chains via dynamic programming with gap splitting, enforces `>= 2` supporting keyframes per visual segment, refits least-squares speed factor and alignment residual, and emits separated `transformation_indicators` (`exact_file`, `exact_frame`, `mirrored`, `cropped`, `border_trimmed`, `resized`, `color_modified`, `speed_change`).
- **Multimodal Fusion & Persistence:** Runs as a cancellable background `Match Segments` job (`QUEUED → INITIALIZING → SEARCHING_REFERENCES → MATCHING_SEGMENTS → COMPLETED`), fuses overlapping visual temporal segments with M6 aligned audio segments into `visual`, `audio`, or `multimodal` `match_segments`, attaches per-signal `match_evidence` rows (`exact_file`, `exact_frame`, `perceptual_frame`, `ai_visual`, `temporal_sequence`, `audio_fingerprint`) with linked frame IDs and algorithm versions, and commits atomically into SQLite (`matches`, `match_segments`, `match_evidence`).

### Stage 7 — Explainable Risk, Batch Orchestration & Offline PDF/Markdown Reporting (M8 — Active)
Separate detection signals cleanly (`engine/kakapo_vg_engine/reporting/risk.py`, `markdown_report.py`, `pdf_exporter.py`) — never output an arbitrary ungrounded percentage:
- **HIGH:** Exact binary file match (`exact_file`), OR any `multimodal` segment (independent visual + audio convergence), OR sustained strong visual alignment (`>= 4.0s`, `>= 3` supporting frames, `>= 85%` confidence), OR sustained strong audio alignment (`>= 4.0s`, `>= 88%` bit similarity).
- **MEDIUM:** Moderate visual/audio overlap (`>= 72%` confidence or `>= 2.0s` duration below `HIGH` thresholds); manual side-by-side review recommended.
- **REVIEW_REQUIRED:** Short/lower-confidence ambiguous segments, OR **zero** local references searched (`references_searched == 0`), OR incomplete media analysis (neither keyframes nor audio fingerprints present) — preventing false `LOW` reassurance.
- **LOW:** At least `1` local reference searched, analysis inputs present, and zero significant temporal visual or audio matches detected.
- **Offline Export & Review Provenance:** Persists structured Markdown in `reports.summary_markdown`, renders deterministic pure-Python **ReportLab** PDFs (`artifacts/reports/{report_id}/report.pdf`) with XML-escaped text and bounded side-by-side matched keyframe JPEG previews (up to 6 top pairs), incorporates saved `matches.review_notes` and self-reported `licensing_verified` attestation (default `false`), and exports safely via Rust's validated atomic Save-As command (`export_report_file`).
- **Sequential Batch Pipeline (`POST /v1/scans/batch`):** Runs `batch_analyze` strictly one video at a time (8 GB RAM safe) through scenes/frames → perceptual hashes & optional ONNX embeddings → audio fingerprinting → temporal multimodal matching → report & PDF generation with per-video error isolation, cooperative cancellation, and retry.

### Stage 8 — Optional Online Source Discovery (M9 — Active, Disabled by Default)
Strictly opt-in (`privacy.online_discovery_enabled = false` by default) and completely decoupled from core offline matching (`engine/kakapo_vg_engine/discovery/`):
- **SSRF-Hardened Outbound Client (`http_client.py`):** Locks all external HTTPS calls to a hardcoded host allowlist (`www.googleapis.com`, `www.youtube.com`, `vimeo.com`, `api.acoustid.org`) with TLS verification, `follow_redirects=False`, 5–10 s timeouts, and a `512 KiB` response size cap.
- **Reference URL Inspection & Manual Attachment:** Resolves YouTube and Vimeo URLs via public oEmbed JSON endpoints (discarding raw iframe HTML, optional 1-unit `videos.list` `publishedAt` enrichment if a YouTube key is stored) and saves arbitrary public HTTPS URLs cleanly as `manual_url` without ever scraping destination pages.
- **YouTube Data API v3 Search & AcoustID v2 Audio Lookup:** Both require explicit Settings sub-toggles, OS Keychain keys injected transiently by Rust per user click, and log non-retryable audit `ScanJob` rows (containing zero secret material). AcoustID generates and caches compressed Chromaprint strings on demand via local `fpcalc`, enforcing `<= 3 req/s` spacing and surfacing non-commercial license disclosures.
- **Manual Reverse-Image Search Helpers (Zero Auto-Upload):** Reveals verified local keyframe `.jpg` files in Finder/Explorer via Rust (`reveal_frame_in_folder`) alongside validated HTTPS browser links (`Google Lens`, `TinEye`, `Bing Visual Search`) — Kakapo VG never uploads frames automatically.
- **Report & Risk Separation:** Persisted `source_candidates` (`unverified`, `user_confirmed`, `dismissed` + notes) appear in Section 4 of regenerated M8 Markdown and PDF reports (`scan_scope = local_and_online`) while leaving `overall_risk` strictly governed by local visual/audio similarity evidence.

---

## 3. Hardware & Resource Profiles (8 GB RAM Baseline)

| Setting | Eco | Balanced (Default) | Performance |
|---|---|---|---|
| Target Peak RAM | ≤ 1.2 GB | ≤ 2.5 GB | ≤ 4.0 GB |
| Max Concurrent Jobs | 1 | 1 | 2 (if system RAM ≥ 16 GB; clamped to 1 on 8 GB) |
| Frame Sampling | Fixed 5.0 s + scenes | Adaptive 2.5 s + scenes | Dense 1.0 s + scenes |
| Embedding Batch Size | 4 | 8 | 16 |
| Mirror / Border Trim / Crop Pass | Disabled (single-pass) | Border trim + mirror + ZNCC crop | Border trim + mirror + ZNCC crop + center-crop ONNX pass |
| Execution Provider | CPU (predictable RAM) | CoreML / DirectML → CPU fallback | CoreML / DirectML → CPU fallback |
