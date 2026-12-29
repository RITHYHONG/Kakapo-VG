# Kakapo VG — Verification & Test Report

This document records **actual observed test executions only**.

---

## Environment Audit (2026-12-28)

- **Machine:** macOS (Darwin 25.2.0), Apple M2 (`arm64`), 8 cores, 8 GB RAM
- **Node / npm:** Node `v22.23.5`, npm `10.9.9`
- **Python / uv:** `uv 0.12.5`, CPython `3.12.14` (locked in `engine/.venv`)
- **Rust / Cargo:** `rustc 1.101.0 (4fe83d837 2026-12-22) (Homebrew)`, `cargo 1.101.0 (6b5fa4792 2026-12-16) (Homebrew)`
- **FFmpeg / FFprobe:** `9.1_1` (`/opt/homebrew/bin`, compiled with `--enable-gpl` — dev subprocess only)
- **SQLite:** `3.51.0`
- **Xcode CLT:** `/Applications/Xcode.app/Contents/Developer` (`clang`, `xcodebuild`)
- **Chromaprint (`fpcalc`):** `1.6.2` (`/opt/homebrew/bin/fpcalc`, installed for M6 verification; transparent pure-NumPy fallback `chroma_subfp_v1` also tested when absent)

---

## Milestone M1 — Desktop Foundation Test Results (2026-12-28)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `27s`)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across all engine & test modules |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 20 source files |
| Database & Migrations | `uv run pytest -v tests/test_database.py` | **PASS (4/4)** | All 22 tables via Alembic `0001_initial_schema`, WAL mode, `PRAGMA foreign_keys = ON`, FK violation rejection, settings persistence, online SQLite backup (`PRAGMA integrity_check == ok`) |
| Security & Auth Boundaries | `uv run pytest -v tests/test_security_auth.py` | **PASS (6/6)** | `401` on all unauthenticated endpoints (including `/v1/health`), `403` DNS rebinding Host rejection, constant-time token compare, unsafe path rejection, temp job dir containment/cleanup |
| Media Import & FFprobe | `uv run pytest -v tests/test_media_import.py` | **PASS (3/3)** | Real FFprobe inspection on generated MP4, silent MKV, WebM, and leading-dash filename (`-injected-flag.mp4`); exact SHA-256 duplicate detection; spoofed plaintext/corrupted/empty rejection with persisted `FAILED` jobs; original file preserved on DB delete |
| 13-State Job Lifecycle & Crash Recovery | `uv run pytest -v tests/test_job_lifecycle.py` | **PASS (2/2)** | All 13 states, illegal transition rejection, cooperative cancellation, startup recovery of interrupted jobs (`SIDECAR_INTERRUPTED`, `recoverable=True`), and working retry job |
| Real Sidecar Subprocess E2E | `uv run pytest -v tests/test_sidecar_e2e.py` | **PASS (1/1)** | Subprocess spawn with stdin 256-bit token, `ready` handshake on `127.0.0.1:<ephemeral>`, `401` unauth rejection, authenticated video import, clean `POST /v1/system/shutdown` exit code `0`, SQLite persistence across restart with token rotation, and recovery after abrupt `SIGKILL` |

**Python Engine Total:** **16 / 16 tests PASSED** (`0` failures).

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 type errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (5/5)** | Formatters, Zod absolute-path validation, Studio Monochrome 6-view navigation + Cmd+4 shortcut + multi-file batch queueing, zero milestone jargon check, label-associated Settings inputs + inline Zod errors, and real ErrorBanner rendering on IPC failure |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production build into `dist/` (~290 kB smaller after removing misleading Dashboard chart) |
| Live Visual & WCAG 2.1 AA Re-Audit | Isolated browser audit on `http://127.0.0.1:5173` (Dark & Light) | **PASS** | All text/muted/active-nav/CTA/status token pairs verified **5.50:1 – 18.85:1** (≥ 4.5:1 AA) in both themes; light-mode unchecked switch raised to ≥ 3.2:1 (SC 1.4.11); 0 console errors; 0 horizontal overflow; 0 internal jargon; Settings borders reduced from 18 → 4–6; Video Scanner collapsed borders reduced from 9 → 3 |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings, 0 errors across lib, bin, and test targets |
| Rust Unit & Sidecar Integration Tests | `cd src-tauri && cargo test` | **PASS (3/3)** | Verified 64-char hex CSPRNG token redaction (`AuthToken([REDACTED])`), unsafe path rejection, and live Rust `SidecarManager` spawning `engine/.venv` Python sidecar, parsing `ready` handshake on `127.0.0.1`, authenticating `/v1/health` (`ok=true`, `offline_mode=true`, `schema=0001_initial_schema`), and shutting down cleanly |
| Native Binary Build | `cd src-tauri && cargo build --offline` | **PASS** | Compiled native macOS `target/debug/kakapo-vg` cleanly |
| Live Native Desktop Launch | `npm run tauri dev` | **PASS** | Vite ready on `http://127.0.0.1:5173` (255 ms); native `kakapo-vg` launched and logged `Kakapo VG local engine ready on 127.0.0.1:61315 (pid 25851, schema 0001_initial_schema)` |

---

## M1 Acceptance Gate Summary

- **Status:** **VERIFIED** (24 / 24 automated tests passing across Python, TypeScript, and Rust; 0 lint/clippy/mypy/tsc warnings; live native macOS Tauri 2 window running and authenticated against the local Python sidecar).

---

## Milestone M2 — Video Processing Test Results (2026-12-28)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `21s`, 34 / 34 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 23 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 23 source files |
| Full M1 + M2 Suite | `uv run pytest -v` | **PASS (21/21)** | All 16 M1 tests + 5 new M2 tests in `tests/test_video_processing.py` (`9.65s`) |
| M2 Multi-Format Thumbnails & Playability | `test_multiformat_import_generates_thumbnails_and_playability_flags` | **PASS** | Verified offline FFprobe + FFmpeg JPEG poster generation & Pillow dimension check on MP4, MOV, WebM (`native_preview_supported=True`) and MKV, AVI (`native_preview_supported=False`), plus authenticated `/v1/media/resolve/*` checks |
| M2 Frame Extraction Modes | `test_frame_extraction_modes_fixed_adaptive_and_high_accuracy` | **PASS** | Verified `fixed`, `adaptive` (confirmed static-clip near-duplicate pruning `pruned_duplicate_count > 0`), `high_accuracy` atomic frame replacement, ordered timestamps, and clean `400 MODE_NOT_AVAILABLE` gate on M3 `scene` mode |
| M2 Cancellation & Retry | `test_background_extraction_cancellation_and_retry` | **PASS** | Verified cooperative cancellation, temp scratch cleanup, and linked `retry_of_job_id` background re-execution to `COMPLETED` |
| M2 Preview Proxy, Storage & Non-Destructive Delete | `test_preview_proxy_storage_cleanup_and_non_destructive_delete` | **PASS** | Verified on-demand AVI preview proxy generation & stream resolver switch, `GET /v1/storage/summary`, `POST /v1/storage/cleanup` freeing temp & proxy caches, and `DELETE /v1/videos/{id}` cleaning derived artifacts while preserving original source video |
| M2 Media Resolver Auth Guard | `test_media_resolve_rejects_invalid_kind_unknown_id_and_unauth` | **PASS** | Verified `401` unauthenticated rejection, `400 INVALID_MEDIA_KIND`, and `404` unknown ID handling |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (7/7)** | Timecode & ID-only `kakapomedia` URL helpers, Scanner multi-file import + auto frame extraction, Results `VideoPreviewPlayer` + `FrameFilmstrip` + lightbox + Re-extract, MKV/AVI `Create Local Preview` fallback, Library frame counts, History `Open Video`, Settings `Local Storage & Cache` cleanup (`678 ms`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`1.40s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings, 0 errors across all targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (6/6)** | Existing `security` (2/2) + live `sidecar` handshake (1/1) + new `media_protocol::tests` (3/3: allowlisted ID-only route parser & traversal rejection, RFC 9110 `bytes=0-1`/open-ended/suffix/`416` range parser with chunk capping, real temp-file byte slicing) |
| Native Binary Build | `cd src-tauri && cargo build` | **PASS** | Native macOS `arm64` desktop binary compiled cleanly (`3.39s`) |

---

## M2 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`c662dfa`, PR #1; 34 / 34 automated local tests + green Frontend & Windows CI).

---

## Milestone M3 — Scene Detection Test Results (2026-12-28)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `34s`, 36 / 36 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 24 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 24 source files |
| Full M1–M3 Suite | `uv run pytest -v` | **PASS (23/23)** | All 21 M1+M2 tests + 2 new M3 tests in `tests/test_scene_detection.py` (`13.98s`) |
| M3 Multi-Scene Cuts & Linked Keyframes | `test_multiscene_detection_adaptive_and_content_with_scene_linked_frames` | **PASS** | Verified deterministic 3-scene 7.5 s video (2.5 s / 5.0 s sharp cuts) detects exactly 3 scenes within `±0.45 s` under both `AdaptiveDetector` and `ContentDetector`, persists `scene_count=3`, links every keyframe to a real `scene_id`, and supports `/frames?scene_id=` filtering |
| M3 Single Shot, Retry & Delete | `test_single_continuous_shot_scene_mode_and_retry` | **PASS** | Verified continuous 5 s single-shot clip yields 1 full-duration scene (`start_in_scene=True`), links scene-mode keyframes, supports cancelled `detect_scenes` retry (`retry_of_job_id`), and cascades scenes on non-destructive delete |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (7/7)** | Added M3 verification for proportional `SceneTimeline`, clicking Scene #2 to filter `FrameFilmstrip`, `All Scenes` filter reset, collapsible `Scene List (2)`, `Re-detect` mutation (`detectVideoScenes`), and Settings detector/sensitivity hydration (`980 ms`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`1.54s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across `detect_video_scenes`, `list_video_scenes`, and all existing targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (6/6)** | `security` (2/2), `media_protocol` (3/3), live `sidecar` handshake (1/1) (`1.51s`) |
| Native Binary Build | `cd src-tauri && cargo build` | **PASS** | Clean macOS `arm64` binary build |

---

## M3 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`e0a7f8b`, PR #2; 36 / 36 local tests + 5 / 5 cross-platform GitHub Actions CI checks green).

---

## Milestone M4 — Visual AI Test Results (2026-12-28)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `34s`, 41 / 41 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 29 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 29 source files |
| Full M1–M4 Suite | `uv run pytest -v` | **PASS (26/26)** | All 23 M1–M3 tests + 3 new offline deterministic M4 suites in `tests/test_visual_ai.py` (`17.34s` total; `test_visual_ai.py` runs in `4.48s` completely offline) |
| M4 Perceptual Hashing & HSV | `test_perceptual_hashes_and_hsv_detect_similarity_and_separate_distinct_frames` | **PASS** | Verified 64-bit DCT `pHash`, 64-bit `dHash`, and 128-bin HSV color histogram exact identity (`1.0`), invariance under resize + brightness + JPEG re-encode (`>= 0.85`), and clear separation from visually distinct frames |
| M4 Download Security & Recovery | `test_model_download_https_allowlist_and_startup_recovery` | **PASS** | Verified HTTPS-only redirect allowlist (`huggingface.co`, `*.hf.co`), rejection of HTTP downgrades and arbitrary hosts, startup cleanup of stray `.part` downloads, and reset of crashed `'downloading'` status |
| M4 End-to-End Visual AI Pipeline | `test_end_to_end_visual_ai_models_embeddings_and_pairwise_comparison` | **PASS** | Synthesized deterministic valid ONNX vision graph offline (`224×224 → 32-dim`), verified tampered `.onnx` SHA-256 rejection (`422 MODEL_CHECKSUM_MISMATCH`) and non-`.onnx` rejection (`400`), verified air-gapped `.onnx` import & auto-activation, verified automatic perceptual fingerprinting + `GENERATING_EMBEDDINGS` via ONNX Runtime `1.32.0` (`CoreMLExecutionProvider`/`CPUExecutionProvider`), verified binary `.bin` embedding files outside SQLite, verified `POST /v1/videos/compare` scores resized/re-encoded copy (`max_clip_cosine >= 0.90`, `max_phash_similarity >= 0.80`) markedly above unrelated footage, verified FK-safe weight deletion & video embedding artifact cleanup |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (8/8)** | Added M4 verification for **Settings → Models** (`SigLIP Base`, Execution Providers, Download, air-gapped `Import .onnx`) and **Analysis Results** (`Refresh Visual AI`, `Compare Against Local Video`, side-by-side frame pairs with separated `AI Cosine`, `pHash`, `dHash`, timestamps, and limitations) (`1.14s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`1.64s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across 8 new M4 IPC commands (`list_models`, `download_model`, `cancel_model_download`, `import_model_file`, `activate_model`, `delete_model`, `embed_video_frames`, `compare_videos`) and existing targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (7/7)** | Added `security::tests::validates_local_onnx_model_paths` verifying `.onnx` extension enforcement, path validation, and rejection of non-`.onnx`/relative/null-byte paths alongside existing `media_protocol` (3/3) and live `sidecar` handshake (1/1) (`1.35s`) |

---

## M4 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`ec26811`, PR #3; 41 / 41 local tests + green Ubuntu Frontend, macOS/Windows Python, and Windows Rust CI).

---

## Milestone M5 — Reference Library Test Results (2026-12-29)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `1m 3s`, 45 / 45 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 32 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 32 source files |
| Full M1–M5 Suite | `uv run pytest -v` | **PASS (29/29)** | All 26 M1–M4 tests + 3 new offline deterministic M5 suites in `tests/test_reference_library.py` (`23.65s` total; `test_reference_library.py` runs in `4.76s` offline) |
| M5 USearch Backend | `test_usearch_backend_upsert_remove_search_and_save_load` | **PASS** | Verified `USearchBackend` cosine top-K retrieval, duplicate-key upsert replacement, key deletion, empty-index safety, and save/close/restore roundtrip |
| M5 Collections & Duplicates | `test_reference_collections_crud_membership_and_duplicate_filtering` | **PASS** | Verified collection create/rename/delete, case-insensitive duplicate name rejection (`409`), video assignment, `GET /v1/videos?collection_id=...` & `duplicates_only=true`, and non-destructive collection deletion preserving all video records |
| M5 Incremental Indexing, Multi-Ref Search & Corruption Recovery | `test_incremental_indexing_multi_reference_search_corruption_and_rebuild` | **PASS** | Verified auto-indexing 3 reference clips into USearch during `extract-frames`, live `/v1/index/status` + `/v1/dashboard/stats` + `/v1/storage/summary`, incremental skip (`skipped_unchanged=True`), multi-reference & collection-scoped `POST /v1/library/search` ranking matching resized copy #1 (`max_clip_cosine >= 0.90`), SHA-256 `verify` & verified `.usearch` + `.manifest.json` backup, 1-byte corruption detection (`status="corrupted"`, `409 INDEX_CORRUPTED` backup block), full `POST /v1/index/rebuild` recovery from `.bin` embeddings, and deleted-video vector cleanup (`orphan_key_count == 0`) |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (9/9)** | Added M5 verification covering Dashboard live indexed reference/vector subtext, Reference Library `IndexHealthBar` (`Verify`, `Backup`, `Rebuild Index`), per-clip `Reindex`, `CollectionsDialog` creation, and Analysis Results two-mode `Search Reference Library` (`2.25s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`4.50s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across 12 new M5 IPC commands (Collections CRUD, Index status/verify/backup/rebuild/index, Library search) and existing targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (7/7)** | All security, media protocol, and live sidecar handshake tests passing (`2.41s`) |

---

## M5 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`3bf9e24`, PR #4; 45 / 45 local tests + green Ubuntu Frontend & Windows Python/Rust CI).

---

## Milestone M6 — Audio Intelligence Test Results (2026-12-29)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `58s`, 52 / 52 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 36 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 36 source files |
| Full M1–M6 Suite | `uv run pytest -v` | **PASS (35/35)** | All 29 M1–M5 tests + 6 new offline deterministic M6 tests in `tests/test_audio_intelligence.py` (`33.07s` total; `test_audio_intelligence.py` runs in `5.86s` completely offline) |
| M6 Migration Preservation | `test_alembic_upgrade_from_0001_to_0002_preserves_existing_data` | **PASS** | Created a real `0001_initial_schema` SQLite DB with pre-existing video & collection rows, upgraded to `0002_collection_audio_assets`, confirmed `collection_audio_assets` created and all prior rows intact |
| M6 Standalone Audio Import & Cleanup | `test_standalone_audio_import_collections_ephemeral_cleanup_and_delete` | **PASS** | Rejected spoofed `.mp3` text file (`422`), imported `.wav` directly into a collection, verified `audio_subfingerprint` `index_versions` row, verified zero leftover temp `.wav` files, verified collection audio membership CRUD (`audio_count == 1`), and verified delete preserves original file on disk |
| M6 Pure-NumPy PCM Fallback Accuracy | `test_chroma_subfp_v1_exact_embedded_reencoded_and_negative_controls` | **PASS** | Verified `chroma_subfp_v1` exact copy (`exact_recording_match`, sim `>= 0.95`), lossy AAC 96k copy (`>= 0.80`), embedded 8s clip at `[6.0..14.0]` inside 18s composite track, and zero false matches on unrelated melody or pure silence |
| M6 Real Chromaprint (`fpcalc 1.6.2`) Accuracy | `test_fpcalc_chromaprint_v2_exact_embedded_reencoded_and_negative_controls` | **PASS** | Verified `chromaprint_fpcalc_v2` via real `fpcalc 1.6.2` on exact copy, lossy AAC 96k copy, embedded 8s clip at `[6.0..14.0]`, and zero false matches on unrelated melody or pure silence (validating silence-patch masking + acoustic entropy guard) |
| M6 Algorithm Isolation | `test_algorithm_isolation_blocks_cross_algorithm_matching` | **PASS** | Verified `chromaprint_fpcalc_v2` query never cross-matches `chroma_subfp_v1` reference even with identical raw bytes and increments `skipped_incompatible_algorithm_count == 1` |
| M6 E2E Video Auto-Audio & Search | `test_end_to_end_video_auto_audio_analysis_and_library_search` | **PASS** | Verified automatic `ANALYZING_AUDIO` during video analysis on audio clips, graceful skip on silent video (`audio_fingerprint_count == 0`), `409 AUDIO_LINKED_TO_VIDEO` guard, manual `analyze-audio` refresh, and `POST /v1/videos/{id}/search-audio` locating embedded standalone Track A at `[~6.0..~14.0]` across mixed standalone + video references |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (10/10)** | Added M6 verification covering Reference Library `Audio Tracks` tab (`Chromaprint (fpcalc)` status, `Import Audio Track`, safe non-destructive delete modal), Analysis Results live `Audio fingerprinting` signal (`Chromaprint (142)`), `Refresh Audio`, `Audio Fingerprint Matches` search (`Exact recording match`, `94.6% sim (BER 0.054)`), Dashboard audio ref subtext, and Settings `Audio Fingerprinter` diagnostics (`3.47s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`1.75s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across 7 new M6 IPC commands (`import_audio_reference`, `list_audio_assets`, `delete_audio_asset`, `add_audio_to_collection`, `remove_audio_from_collection`, `analyze_video_audio`, `search_video_audio`) and existing targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (7/7)** | Added `validate_local_audio_path` unit assertions alongside media protocol and live Rust↔Python sidecar handshake verified on schema `0002_collection_audio_assets` (`2.15s`) |

---

## M6 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`8dab29f`, PR #5; 52 / 52 local tests + 5 / 5 cross-platform GitHub Actions CI checks green with `fpcalc 1.6.2` on macOS & Windows).

---

## Milestone M7 — Advanced Matching Test Results (2026-12-29)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `1m 49s`, 59 / 59 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 40 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 40 source files |
| Full M1–M7 Suite | `uv run pytest -v` | **PASS (41/41)** | All 35 M1–M6 tests + 6 new offline deterministic M7 tests (`test_matching_benchmarks.py` 2/2, `test_advanced_matching.py` 4/4) (`67.23s` total) |
| M7 Ground-Truth 14-Case Transformation Benchmark | `test_ground_truth_transformation_benchmarks` | **PASS** | Verified **Precision = `1.000`**, **Recall = `1.000`**, **FPR = `0.000`**, **FNR = `0.000`** across 11 visual transformations, 1 audio-only reuse case, and 2 negative controls (details below) |
| M7 Resource Profile Augmentation Matrix | `test_eco_profile_disables_heavy_query_augmentations_by_default` | **PASS** | Verified `Eco` disables mirror/border-trim/crop by default, `Balanced` enables border-trim + mirror + ZNCC crop, and `Performance` adds center-crop ONNX pass |
| M7 Multimodal Persistence, Dashboard & Clear Cascade | `test_match_segments_multimodal_persistence_dashboard_and_clear` | **PASS** | Verified mirrored + letterboxed query with shared soundtrack traverses `QUEUED → INITIALIZING → SEARCHING_REFERENCES → MATCHING_SEGMENTS → COMPLETED`, fuses visual + audio into a persisted `multimodal` segment with `mirrored`, `border_trimmed`, and `audio_match` tags + `temporal_sequence`/`perceptual_frame`/`audio_fingerprint` evidence, updates live Dashboard `potential_matches`/`videos_requiring_review` and `matched_segment_count`, and clears cleanly via `DELETE /v1/videos/{id}/matches` |
| M7 Collection Scoping & Standalone Audio | `test_match_segments_collection_scoping_and_standalone_audio` | **PASS** | Verified `collection_id` scoping isolates reference videos and standalone audio tracks (`reference_video_id=None`, `reference_audio_id` populated, `modality="audio"`), and returns clean `404` on unknown IDs |
| M7 Mirrored ONNX Query Pass on 1× USearch Index | `test_mirrored_onnx_query_retrieval_keeps_1x_vector_index` | **PASS** | Verified `Performance`-profile `Match Segments` executes in-memory mirrored + center-crop ONNX passes via `embed_in_memory_images`, retrieves reference via `retrieve_candidate_video_ids`, records `ai_visual` + `temporal_sequence` evidence + `mirrored` indicator, and keeps USearch `total_indexed_vectors` strictly unchanged (`1×`) |
| M7 Cancelled Job Retry | `test_match_segments_retry_after_cancelled` | **PASS** | Verified `POST /v1/jobs/{id}/retry` on a `CANCELLED` `match_segments` job enqueues and completes a new scan job cleanly |

#### Ground-Truth Per-Transformation Benchmark Results (`tests/test_matching_benchmarks.py`)
Reference clip: 18.0 s synthetic asymmetric multi-scene 640×360 @ 24 fps video + harmonic soundtrack; transformed excerpts embedded at offset `query[2.0..14.0] ↔ ref[3.0..15.0]` (`0.8×` speed: `query[2.0..14.5] ↔ ref[3.0..13.0]`; `1.25×` speed: `query[2.0..11.6] ↔ ref[3.0..15.0]`; audio-only: `query[2.0..12.0] ↔ ref[3.0..13.0]`).

| Transformation Case | Expected Match | Detected | Query IoU | Ref IoU | Est. Speed | Emitted Indicators |
|---|---|---|---|---|---|---|
| `identical` (exact copy) | Positive (Visual) | Yes | `0.979` | `0.979` | `1.000×` | `exact_file`, `exact_frame` |
| `resized` (`640×360 → 320×180`) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | `resized` |
| `crop_center` (20% center crop) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | `cropped` |
| `crop_offcenter` (20% off-center crop) | Positive (Visual) | Yes | `0.917` | `0.939` | `1.054×` | `cropped` |
| `mirrored` (`hflip`) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | `mirrored` |
| `letterbox` (black letterbox + pillarbox) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | `border_trimmed` |
| `color_graded` (brightness/contrast/hue/sat) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | `color_modified` |
| `subtitles_watermark` (caption bar + corner box) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | *(clean match)* |
| `speed_08x` (`0.8×` slower) | Positive (Visual) | Yes | `0.941` | `0.904` | `0.792×` | `speed_change` |
| `speed_125x` (`1.25×` faster) | Positive (Visual) | Yes | `0.986` | `0.937` | `1.195×` | `speed_change` |
| `fps_12` (`24 fps → 12 fps`) | Positive (Visual) | Yes | `0.980` | `0.939` | `1.000×` | *(clean match)* |
| `audio_only` (unrelated visuals + reused audio) | Negative (Visual) / Positive (Audio) | Visual: No / Audio: Yes | Audio `0.873` | Audio `0.871` | `—` | `audio_match` |
| `neg_same_palette` (same colors, diff footage) | Negative | No (0 visual, 0 audio) | `—` | `—` | `—` | *(none — TN)* |
| `neg_unrelated` (unrelated video & audio) | Negative | No (0 visual, 0 audio) | `—` | `—` | `—` | *(none — TN)* |

- **Aggregate Visual Confusion Matrix:** `TP = 11`, `FP = 0`, `TN = 3`, `FN = 0` → **Precision = `1.000`**, **Recall = `1.000`**, **FPR = `0.000`**, **FNR = `0.000`**.
- **Aggregate Audio Benchmark:** `audio_only` detected (`q_iou = 0.873`, `r_iou = 0.871`); both negative controls produced `0` audio false positives.

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (11/11)** | Added M7 verification for `TemporalMatchesPanel` (persisted multimodal match summary, preliminary status dot, transformation chips `Mirrored`/`Border-Trimmed`/`Audio Match`, expandable `match_evidence` metrics, augmentation toggles, `Match Segments` trigger, `Clear` action, and live `Matched segments` signal in `ResultsView`) (`3.49s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`3.23s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across 3 new M7 IPC commands (`start_segment_matching`, `list_video_matches`, `clear_video_matches`) and existing targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (7/7)** | All security, media protocol, and live Rust↔Python sidecar handshake tests passing (`3.37s`) |

---

## M7 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`dcdd18e`, PR #6; 59 / 59 local tests + 5 / 5 cross-platform GitHub Actions CI checks green across macOS & Windows).

---

## Milestone M8 — Reporting Test Results (2026-12-29)

### Unified Gate (`./scripts/verify_m1.sh`)
- **Result:** **PASS (exit code `0`, total duration `1m 45s`, 65 / 65 automated tests)**

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 44 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 44 source files |
| Full M1–M8 Suite | `uv run pytest -v` | **PASS (44/44)** | All 41 M1–M7 tests + 3 new offline deterministic M8 suites in `tests/test_reporting_and_batch.py` (`76.38s` total; M8 suite runs in `10.77s` offline) |
| M8 Risk Policy Matrix & Zero-Ref Guard | `test_risk_policy_matrix_covers_all_tiers_and_zero_reference_guard` | **PASS** | Verified deterministic `HIGH` (exact file, multimodal, sustained visual/audio), `MEDIUM`, `REVIEW_REQUIRED` (`0` searched refs, unextracted media, short ambiguous match), and `LOW` (`>= 1` ref, 0 matches), self-reported licensing attestation without suppressing `HIGH`, and zero `"100% copyright-free"` claims |
| M8 Review Notes, ReportLab PDF, Markdown & Cleanup | `test_review_notes_report_generation_pdf_markdown_and_delete` | **PASS** | Verified `PATCH /v1/matches/{id}/review-notes` with XML special chars (`< & >`), `POST /v1/videos/{id}/reports` traversing `GENERATING_REPORT → COMPLETED`, real ReportLab PDF (`%PDF-` + `%%EOF`, `> 2000` bytes with embedded matched JPEG frame previews), confined `artifacts/reports/{id}/report.pdf` resolution, live `report_count`/`latest_report_risk`/`storage/summary` updates, and `DELETE /v1/reports/{id}` artifact cleanup preserving video & matches |
| M8 Sequential Batch Scan (`batch_analyze`) & Retry | `test_batch_scan_end_to_end_sequential_reports_and_retry` | **PASS** | Verified `POST /v1/scans/batch` sequentially extracting frames, analyzing audio, matching segments, and generating `HIGH` + `LOW` PDF reports across matching and clean draft clips, `GET /v1/reports?risk=...` filtering, and `POST /v1/jobs/{id}/retry` on a cancelled `batch_analyze` job |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (13/13)** | Added 2 M8 test suites verifying `ComparisonTimeline` click-to-focus, inline `Manual Review Notes` save, `ReportExportPanel` licensing attestation + `Regenerate Report` + `Export PDF`/`Export Markdown` Save-As flow, `ScannerView` `Full Investigation Batch Scan` (`startBatchScan`), and `HistoryView` `Generated Reports` tab listing & safe delete modal (`4.57s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`1.66s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across 7 new M8 IPC commands (`update_match_review_notes`, `generate_video_report`, `list_reports`, `get_report`, `delete_report`, `export_report_file`, `start_batch_scan`) and existing targets |
| Rust Unit & Sidecar Tests | `cd src-tauri && cargo test` | **PASS (8/8)** | Added `security::tests::validates_local_report_export_paths` verifying `.pdf`/`.md` extension enforcement, parent directory validation, and rejection of wrong extensions/relative/null-byte paths alongside existing media protocol & live Rust↔Python sidecar handshake (`2.45s`) |

---

## M8 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`99c737c`, PR #7; 65 / 65 local tests + 5 / 5 cross-platform GitHub Actions CI checks green across macOS & Windows).

---

## Milestone M9 — Online Discovery Test Results (2026-12-29)

### Cross-Stack Verification Summary
- **Result:** **PASS — 78 / 78 automated tests passing** (`0` Ruff, strict Mypy, TypeScript, or Clippy errors/warnings; 100% offline mocked external HTTP via `httpx.MockTransport` — zero live internet calls).
- **Note on Host Disk Space:** Initial full `./scripts/verify_m1.sh` completed all Python (`50/50`), Frontend (`15/15` + Vite build), and `cargo clippy` checks before hitting local host `ENOSPC` (`346 MiB` free on `/System/Volumes/Data` due to accumulated `6.2 GB` `src-tauri/target` incremental cache). Running `CARGO_INCREMENTAL=0 cargo test --manifest-path src-tauri/Cargo.toml -- --nocapture` immediately compiled and passed all **13 / 13 Rust tests** (`2.94s`).

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `uv run ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 47 engine modules and test suites |
| Static Typing | `uv run mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 47 source files |
| Full M1–M9 Suite | `uv run pytest -v` | **PASS (50/50)** | All 44 M1–M8 tests + 6 new offline mocked M9 suites in `tests/test_online_discovery.py` (`99.46s` total; M9 suite runs in `3.86s` completely offline) |
| M9 URL Validation & SSRF Allowlist | `test_url_validation_and_ssrf_allowlist` | **PASS** | Verified rejection of `http://`, `file://`, `javascript:`, `localhost`, `127.0.0.1`, `169.254.169.254`, RFC1918, `[::1]`, credentials-in-URL, non-443 ports, non-allowlisted outbound hosts (`DISCOVERY_HOST_NOT_ALLOWED`), HTTP `302` redirects (`PROVIDER_REDIRECT_BLOCKED`), and `> 512 KiB` responses (`PROVIDER_RESPONSE_TOO_LARGE`) |
| M9 Offline-by-Default Privacy Guard | `test_offline_by_default_blocks_all_external_discovery_calls` | **PASS** | Verified URL oEmbed, YouTube search, and AcoustID lookup all return `403 ONLINE_DISCOVERY_DISABLED` with **0** outbound HTTP calls when `privacy.online_discovery_enabled == False`, while offline manual URL attachment succeeds with **0** network traffic |
| M9 oEmbed, Enrichment, Dedup & Zero Scraping | `test_reference_url_oembed_enrichment_dedup_and_no_scraping` | **PASS** | Verified YouTube oEmbed + raw `<iframe>` stripping + optional 1-unit `videos.list` `publishedAt` enrichment (`X-goog-api-key` header), Vimeo oEmbed, canonical URL deduplication, and **0** outbound scraping calls on arbitrary public HTTPS URLs |
| M9 YouTube Data API v3 Search & Audit Safety | `test_youtube_search_header_auth_errors_and_audit_safety` | **PASS** | Verified `X-goog-api-key` header (never query string), `100`-unit estimate, quota (`429`), invalid key (`401`), and offline (`503`) error mapping, zero secret leakage in SQLite `scan_jobs` / responses, and `409 JOB_NOT_RETRYABLE` blocking auto-retry of external discovery jobs |
| M9 AcoustID v2 & Compressed Chromaprint Caching | `test_acoustid_lookup_chromaprint_caching_and_errors` | **PASS** | Generated real compressed Chromaprint via local `fpcalc 1.6.2` on a synthetic 4.5 s FFmpeg video, verified caching into `audio_fingerprints.encoded_fingerprint`, verified MusicBrainz URL normalization, `429` / code `4` error handling, and `422 FPCALC_REQUIRED_FOR_ACOUSTID` when `fpcalc` is absent |
| M9 Candidate Verification & M8 Report Integration | `test_source_candidate_verification_and_m8_report_integration` | **PASS** | Verified `unverified → user_confirmed` status & reviewer notes, `video.source_candidate_count == 1`, regenerated M8 report recording `scan_scope == "local_and_online"`, `overall_risk == "REVIEW_REQUIRED"` (local risk kept separate from external metadata), Section 4 External Source Candidates in Markdown and valid `%PDF-` file, and explicit non-Content-ID / non-Meta-Rights-Manager disclosures |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (15/15)** | Added 2 M9 Vitest suites verifying **Settings → Storage & Privacy** (master off-by-default switch hiding YouTube/AcoustID sub-toggles until enabled, OS Keychain key save without UI echo, AcoustID non-commercial notice) and **Analysis Results → Optional Online Source Discovery** (saved candidate `Confirmed` toggle, oEmbed URL attach, YouTube search + `Save Candidate`, and manual reverse-image `Reveal Frame File` + `Open Google Lens`) (`19.30s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle into `dist/` (`14.05s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --all-targets -- -D warnings` | **PASS** | 0 warnings across `credentials.rs`, `security.rs`, `ipc.rs`, and 12 new M9 Tauri commands using `keyring 3.6.3`, `tauri-plugin-opener 2.7.3`, and `url 2` |
| Rust Unit & Sidecar Tests | `CARGO_INCREMENTAL=0 cargo test --manifest-path src-tauri/Cargo.toml -- --nocapture` | **PASS (13/13)** | Added 5 M9 Rust tests (`credentials::tests` 3/3: `SecretKey([REDACTED])` debug formatting, strict provider/key rules, `InMemoryCredentialStore` status/CRUD; `security::tests` 2/2: strict public HTTPS URL validation rejecting `http`/`file`/`javascript`/loopback/private/link-local/userinfo/non-443 ports, and local `.jpg`/`.png` keyframe reveal path validation) alongside media protocol & live Rust↔Python sidecar handshake (`2.94s`) |

---

## M9 Acceptance Gate Summary

- **Status:** **VERIFIED & MERGED** (`c405cb1`, PR #8; followed by UI polish `c7de9e3`, PR #9; 78 / 78 automated tests + 5 / 5 cross-platform GitHub Actions CI checks + full live browser UI audit green).

---

## Milestone M10 — Production Release (`v1.0.0`) Test Results (2026-12-29)

### Cross-Stack Verification Summary
- **Result:** **PASS — 87 / 87 automated tests passing + 5 / 5 frozen PyInstaller `--onedir` sidecar E2E & crash-recovery smoke checks passing** (`0` Ruff, strict Mypy, TypeScript, or Clippy errors/warnings).

### 1. Python 3.12 Local Engine (`engine/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Linter | `cd engine && uv run --offline ruff check kakapo_vg_engine tests` | **PASS** | 0 errors across 47 engine modules and test suites |
| Static Typing | `cd engine && uv run --offline mypy kakapo_vg_engine` | **PASS** | `mypy --strict`: 0 issues across 47 source files |
| Full M1–M10 Suite | `uv run --offline pytest -v` | **PASS (55/55)** | All 50 M1–M9 tests + 5 new M10 suites in `tests/test_release_readiness.py` (`test_resolve_alembic_dir_handles_dev_and_frozen_meipass`, `test_resolve_tool_binary_precedence_and_user_override`, `test_detect_hardware_exposes_lgpl_and_bundled_fields`, `test_lgpl_compliance_gate_accepts_lgpl_and_rejects_gpl_and_homebrew`, `test_sbom_and_third_party_notices_generation`) + live loopback `test_sidecar_e2e.py` (`3.48s`) |

### 2. Frontend React / TypeScript Desktop UI (`src/`)

| Check | Command | Result | Details |
|---|---|---|---|
| TypeScript Check | `npm run typecheck` (`tsc --noEmit`) | **PASS** | 0 errors under `strict: true` |
| Unit & Component Tests | `npm test` (`CI=true vitest run`) | **PASS (16/16)** | Added M10 test verifying `v1.0.0 (Bundled)`, `Ready · LGPLv2.1+ verified · Bundled`, `About & Third-Party Notices`, and opening the scrollable `THIRD_PARTY_NOTICES.txt` + CycloneDX SBOM dialog in **Settings → Engine & Backup** (`6.16s`) |
| Production Bundle | `npm run build` (`vite build`) | **PASS** | Clean production bundle (`dist/`, `7.34s`) |

### 3. Tauri 2 Rust Host (`src-tauri/`)

| Check | Command | Result | Details |
|---|---|---|---|
| Rust Linter | `cd src-tauri && cargo clippy --offline --all-targets -- -D warnings` | **PASS** | 0 warnings across `sidecar.rs` (bundled `--onedir` resolution, `KAKAPO_VG_*_BIN` tool discovery, Win32 `WindowsJobGuard`), `commands.rs` (`get_release_notices`), and `lib.rs` |
| Rust Unit & Sidecar Tests | `cd src-tauri && CARGO_INCREMENTAL=0 cargo test --offline -- --nocapture` | **PASS (16/16)** | Added 3 M10 tests (`sidecar::tests::resolves_bundled_onedir_sidecar_before_workspace_venv`, `sidecar::tests::resolves_bundled_lgpl_tools_from_resource_dir`, `commands::tests::loads_bundled_release_notices_and_sbom_flag`; plus `#[cfg(windows)] windows_job_object_initializes_cleanly` verified on Windows CI) alongside live Rust↔Python sidecar handshake (`2.59s`) |

### 4. SBOM, Notices, Frozen PyInstaller `--onedir` Sidecar & Crash-Recovery Smoke Test

| Check | Command | Result | Details |
|---|---|---|---|
| CycloneDX 1.5 SBOM & Notices | `engine/.venv/bin/python scripts/generate_sbom_and_notices.py --output-dir src-tauri/resources/licenses` | **PASS** | Generated `SBOM-cyclonedx.json` (**653 components** across npm, Cargo, PyPI, LGPL CLI tools, AI models) + consolidated `THIRD_PARTY_NOTICES.txt` + `LICENSE-APACHE-2.0.txt` + `LGPL-2.1-COMPLIANCE.md` |
| PyInstaller `--onedir` Freeze (macOS arm64) | `engine/.venv/bin/python scripts/build_sidecar.py --skip-sync` | **PASS** | Built self-contained `kakapo-vg-engine` (`270.4 MiB`, `41s`) using `PYINSTALLER_CONFIG_DIR` inside `engine/build/pyinstaller/config` with bundled `alembic/` migrations |
| Frozen Sidecar E2E & Crash-Recovery Smoke Test | `engine/.venv/bin/python scripts/smoke_test_bundle.py --sidecar src-tauri/resources/sidecar/kakapo-vg-engine/kakapo-vg-engine` | **PASS (5/5)** | `[1/5]` Frozen v1.0.0 handshake (`127.0.0.1:52298`, Alembic `0002_collection_audio_assets` from `sys._MEIPASS`), `[2/5]` unauthenticated `401` guard + `bundled_mode=True` diagnostics, `[3/5]` synthetic MP4 import + ReportLab `5,047`-byte `%PDF-` report, `[4/5]` `SIGKILL` crash recovery (`recovered_jobs=1`, `PRAGMA integrity_check == ok`), `[5/5]` graceful `/v1/system/shutdown` exit `0` with zero orphans |

---

## M10 Acceptance Gate Summary

- **Status:** **VERIFIED (`v1.0.0`)** — 87 / 87 cross-stack automated tests + 5 / 5 frozen PyInstaller sidecar smoke checks passing locally; dual-platform macOS `.dmg` (source-built LGPL FFmpeg `7.1.1`) and Windows `.msi`/`.exe` (BtbN LGPL-shared FFmpeg) installers + conditional signing wired in `.github/workflows/release.yml`.
- **Next Gate:** Cross-platform GitHub Actions CI (`ci.yml`) on PR #10 for `feat/m10-production-release`, followed by optional `release.yml` (`workflow_dispatch`, `dry_run=true`) installer build verification and tagging `v1.0.0`.
