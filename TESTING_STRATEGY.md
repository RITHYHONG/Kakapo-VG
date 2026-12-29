# Kakapo VG — Testing & Quality Assurance Strategy

Testing is mandatory across every milestone. No feature is promoted to `TESTED` or `VERIFIED` based on code inspection alone.

---

## 1. Test Pyramid

### 1.1 Python Engine Unit & Integration Tests (`engine/tests/`, `pytest`)
- **Security & Auth Boundary (`test_security_auth.py`):**
  - Reject requests with missing, empty, malformed, or wrong `X-KakapoVG-Token` (`401`) on **every** endpoint including `/v1/health`.
  - Reject invalid `Host` headers (DNS rebinding guard).
  - Reject non-existent paths, directories, path traversal attempts, null-byte strings, and spoofed media extensions (e.g., plaintext file renamed to `.mp4`).
- **Database Integrity & Migrations (`test_database.py`):**
  - Run Alembic `upgrade head` on a fresh SQLite DB and verify all 22 tables, unique constraints, CHECK constraints, and indexes exist.
  - Verify `PRAGMA foreign_keys = ON` rejects orphaned foreign keys and cascades deletions properly.
  - Verify SQLite online backup produces an integrity-checked copy (`PRAGMA integrity_check == ok`).
- **Media Import & Metadata (`test_media_import.py`):**
  - Generate real synthetic test videos (`MP4`, `MKV`, `WebM`) using local `ffmpeg` fixtures in isolated temp directories.
  - Verify accurate duration, dimensions, FPS, video/audio codecs, stream counts, audio availability, and deterministic SHA-256 checksums.
  - Verify duplicate import detection via SHA-256 without modifying or deleting source files.
  - Verify corrupted/truncated video files fail gracefully with sanitized `INVALID_MEDIA_FILE` errors and persisted `FAILED` job records.
- **Job Lifecycle & Crash Recovery (`test_job_lifecycle.py`):**
  - Verify valid transitions across the 13-state FSM and rejection of illegal state jumps.
  - Verify cancellation marks jobs `CANCELLED` and appends audit events.
  - Simulate an unclean shutdown leaving an active job in `EXTRACTING_METADATA` / `GENERATING_EMBEDDINGS`, restart recovery logic, and verify it marks the job `FAILED` (`SIDECAR_INTERRUPTED`, `recoverable=True`) and allows safe retry.
- **Sidecar Subprocess E2E (`test_sidecar_e2e.py`):**
  - Spawn `python -m kakapo_vg_engine` as a real child process with token passed over stdin.
  - Parse the `ready` JSON handshake on stdout, execute real authenticated HTTP requests over `127.0.0.1:<ephemeral_port>`, verify unauthenticated calls fail with `401`, trigger graceful `POST /v1/system/shutdown`, and assert clean exit code `0`.

### 1.2 Rust / Tauri Host Tests (`src-tauri/src/`, `cargo test`)
- Security module tests: path canonicalization, traversal rejection, extension validation, token generation entropy & redaction in `Debug` output.
- IPC envelope serialization/deserialization tests matching Python Pydantic contracts.
- Sidecar lifecycle state transitions & crash backoff policy tests.

### 1.3 Frontend Unit & Component Tests (`src/`, `vitest` + `@testing-library/react`)
- Zod schema validation matching Python IPC envelopes.
- Navigation across all 6 desktop views without runtime errors.
- Dashboard & Library rendering strictly from live IPC responses (verifying zero fake/hardcoded metrics).
- Settings form validation and persistence flows.
- Production bundle verification (`tsc --noEmit` + `vite build`).

---

## 2. Accuracy Benchmark Protocol (M4 – M7 Active)

Starting at M4 and implemented as an automated offline CI benchmark suite in M7 (`engine/tests/test_matching_benchmarks.py` + `engine/tests/test_advanced_matching.py`), Kakapo VG synthesizes an asymmetric, multi-scene 18-second reference video + harmonic soundtrack locally via FFmpeg/OpenCV and evaluates all 14 ground-truth scenarios deterministically:

| Category | Ground-Truth Expectation |
|---|---|
| Identical copy | Positive match (exact file + exact frames + audio) |
| Resized (1080p → 480p) | Positive visual + temporal match |
| Cropped (15% / 25% center & off-center crop) | Positive visual + temporal match |
| Horizontally mirrored | Positive visual + temporal match (`mirrored` indicator) |
| Color-graded / brightness / contrast shifted | Positive visual + temporal match |
| Hardcoded subtitles / corner watermark overlay | Positive visual + temporal match |
| Speed-modified (0.8× and 1.25×) | Positive temporal match via DTW (`speed_change` indicator) |
| Different footage of same subject/scene type | **Negative control** (must NOT trigger HIGH risk) |
| Audio-only reuse (different visuals, same track) | Positive audio match, negative visual match |
| Completely unrelated video | **Negative control** (`LOW` risk) |

### Tracked Accuracy Metrics (Per Transformation Type)
- Precision, Recall, F1, False Positive Rate (FPR), False Negative Rate (FNR).
- Temporal IoU (Intersection over Union) of predicted vs. ground-truth matching segments.
- Audio timestamp alignment offset error (seconds).

---

## 3. Performance & Constrained-Hardware Benchmarks (M2 – M10)

Measured on primary target hardware (**Apple MacBook Air M2, 8 GB RAM**) and Windows 10/11 x64 CI/test hardware:
- Peak RSS memory (MB) across Eco / Balanced / Performance profiles.
- Video decode & frame extraction throughput (frames/sec).
- ONNX embedding latency (ms/frame) across CoreML / DirectML / CPU.
- USearch vector search p50 / p95 latency across 10k / 100k / 500k indexed frames.
- Local disk footprint per minute of indexed reference video.
