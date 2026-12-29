# Kakapo VG — Implementation Status

**Last Updated:** 2026-12-29  
**Active Milestone:** **M7 — Advanced Matching (`VERIFIED`)** → Ready to plan **M8 — Reporting**

### Status Legend
- `NOT STARTED` — Planned in roadmap, no code authored.
- `PLANNED` — Architecture, schema, and acceptance criteria defined.
- `IN PROGRESS` — Implementation actively underway.
- `IMPLEMENTED` — Code written, pending verification.
- `TESTED` — Automated tests executed and passing locally.
- `VERIFIED` — Full milestone acceptance criteria met and recorded in `TEST_REPORT.md`.
- `BLOCKED` — Blocked by external prerequisite (details noted).

---

## Milestone Overview

| Milestone | Name | Status | Notes |
|---|---|---|---|
| **M1** | Desktop Foundation | `VERIFIED` | `./scripts/verify_m1.sh` exited `0` across Python, Frontend, and Rust; live `npm run tauri dev` macOS desktop launch verified with authenticated sidecar handshake |
| **M2** | Video Processing | `VERIFIED` | Merged to `main` (`c662dfa`, PR #1); passed Frontend + Windows CI and local macOS verification |
| **M3** | Scene Detection | `VERIFIED` | Merged to `main` (`e0a7f8b`, PR #2); passed all 5/5 cross-platform GitHub Actions CI checks |
| **M4** | Visual AI | `VERIFIED` | Merged to `main` (`ec26811`, PR #3); 41/41 local tests + green Ubuntu Frontend, macOS/Windows Python, and Windows Rust CI |
| **M5** | Reference Library | `VERIFIED` | Merged to `main` (`3bf9e24`, PR #4); 45/45 local tests + green Ubuntu Frontend & Windows Python/Rust CI |
| **M6** | Audio Intelligence | `VERIFIED` | Merged to `main` (`8dab29f`, PR #5); passed all 5/5 cross-platform GitHub Actions CI checks (macOS + Windows Python with Chromaprint `1.6.2`, macOS + Windows Rust, Ubuntu Frontend) |
| **M7** | Advanced Matching | `VERIFIED` | `./scripts/verify_m1.sh` exited `0` (**59/59 tests**: 41 Python, 11 Frontend, 7 Rust): profile-aware query-time transformation robustness (symmetric matte letterbox/pillarbox border trim, horizontal mirror + mirrored ONNX/USearch retrieval keeping 1× reference index, `64×36` multi-scale ZNCC crop verification), iterative RANSAC + monotonic DP temporal sequence alignment (`0.65×–1.55×` speed), multimodal visual+audio fusion persisted into `matches`/`match_segments`/`match_evidence` (zero schema migration), `TemporalMatchesPanel` with explainable evidence & click-to-seek, and 14-case ground-truth benchmark suite (`Precision=1.000`, `Recall=1.000`, `FPR=0.000`, `IoU 0.871–0.986`) |
| M8 | Reporting | `PLANNED` | Unlocked now that M7 passed full 3-stack automated verification; formal risk policy, comparison timeline, batch queue & PDF export defined |
| M9 | Online Discovery | `PLANNED` | Strictly optional, disabled by default |
| M10 | Production Release | `PLANNED` | LGPL FFmpeg/Chromaprint, PyInstaller sidecar, macOS/Windows installers & CI defined |

---

## Feature Verification Matrix

| Feature | Milestone | Status | Verification Evidence |
|---|---|---|---|
| Repository documentation & ADRs (13 root docs) | M1 | `VERIFIED` | All 13 required root markdown docs authored and updated with observed results |
| Normalized 22-table SQLite schema + Alembic migrations | M1 | `VERIFIED` | `test_database.py` (4/4): all 22 tables, WAL mode, `PRAGMA foreign_keys = ON`, FK rejection, online backup + `PRAGMA integrity_check == ok` |
| Authenticated loopback Python 3.12 sidecar + stdin token | M1 | `VERIFIED` | `test_security_auth.py` (6/6) + `test_sidecar_e2e.py` (1/1) + Rust `sidecar::tests` (1/1): `127.0.0.1` ephemeral port, stdin 256-bit token, `401` unauth rejection, `403` DNS rebinding Host guard, graceful shutdown & `SIGKILL` recovery |
| 13-state job lifecycle + cancellation + crash recovery | M1 | `VERIFIED` | `test_job_lifecycle.py` (2/2): all 13 statuses, illegal jump rejection, cancel, interrupted-job recovery (`SIDECAR_INTERRUPTED`), and retry |
| Local video import + FFprobe validation + streaming SHA-256 | M1 | `VERIFIED` | `test_media_import.py` (3/3): MP4/MKV/WebM + leading-dash filename import, duplicate SHA-256 detection, spoofed/corrupted/empty rejection, non-destructive record delete |
| React + TS + Tailwind + shadcn/ui 6-view desktop UI + native drag-and-drop | M1 | `VERIFIED` | `tsc --noEmit` (0 errors), Vitest (3/3 passed), `vite build` clean bundle, Tauri `onDragDropEvent` wired behind `KakapoVgBridge` |
| Tauri 2 Rust host + sidecar supervisor + IPC commands | M1 | `VERIFIED` | `cargo clippy --all-targets -- -D warnings` (0 warnings), `cargo test` (3/3 passed), `cargo build` succeeded, live `npm run tauri dev` launched native macOS app connected to `127.0.0.1` sidecar |
| FFmpeg thumbnails, preview & keyframe extraction | M2 | `VERIFIED` | `test_video_processing.py` (5/5): MP4/MOV/AVI/MKV/WebM poster thumbnails, `fixed`/`adaptive`/`high_accuracy` extraction with static-frame pruning, background cancellation & retry, on-demand MKV/AVI preview proxy, storage summary/cleanup & non-destructive delete; Rust `media_protocol::tests` (3/3): ID-only routes & RFC 9110 `206` range slicing; Vitest `app.test.tsx` (7/7) |
| PySceneDetect scene segmentation | M3 | `VERIFIED` | `test_scene_detection.py` (2/2): deterministic 3-scene cut accuracy under `AdaptiveDetector` & `ContentDetector`, single continuous shot handling (`start_in_scene=True`), `scene_id`-linked representative keyframes & server-side `/frames?scene_id=` filter, cancellation/retry & non-destructive delete; Vitest `app.test.tsx` (7/7) verifying `SceneTimeline` filter, `All Scenes` reset, `Scene List`, and `Re-detect` |
| Perceptual hashes (pHash/dHash/histogram) & ONNX CLIP embeddings | M4 | `VERIFIED` | `test_visual_ai.py` (3/3): `perceptual-v1` invariance & separation, HTTPS host allowlist & startup `.part` recovery, air-gapped `.onnx` SHA-256 verification & tamper rejection, ONNX Runtime CoreML/CPU inference, disk-backed `.bin` embeddings, pairwise multi-layer comparison (`matching >> unrelated`), FK-safe model removal & video artifact cleanup; Rust `validates_local_onnx_model_paths` (7/7); Vitest `app.test.tsx` (8/8) covering Settings → Models & Results side-by-side comparison |
| USearch reference library, collections & incremental indexing | M5 | `VERIFIED` | `test_reference_library.py` (3/3): `USearchBackend` cosine search/upsert/remove/save/load, Collections CRUD & non-destructive delete, duplicate filter, auto-indexing + incremental unchanged skip (`skipped_unchanged=True`), multi-reference & collection-scoped USearch search, SHA-256 verify/backup, 1-byte corruption detection + full Rebuild recovery, and deleted-video vector cleanup; Vitest `app.test.tsx` (9/9) covering Dashboard live index count, Library `IndexHealthBar`, `CollectionsDialog`, `Reindex`, and Results `Search Reference Library`; Rust `cargo clippy` (0) & `cargo test` (7/7) |
| Chromaprint local audio fingerprinting & segment alignment | M6 | `VERIFIED` | `test_audio_intelligence.py` (6/6): `0001→0002` migration preservation, standalone audio import/FFprobe validation/collections/ephemeral WAV cleanup/non-destructive delete, exact + lossy AAC 96k + embedded 6–14s offset alignment + silence rejection verified on BOTH `chromaprint_fpcalc_v2` (`fpcalc 1.6.2`) AND `chroma_subfp_v1`, strict algorithm isolation, and E2E video auto-audio analysis + library search; Vitest `app.test.tsx` (10/10) covering `AudioLibraryTab`, `AudioMatchesPanel`, live Verification Signals, and Settings diagnostics; Rust `cargo clippy` (0) & `cargo test` (7/7) |
| Temporal sequence alignment & transformation robustness | M7 | `VERIFIED` | `test_matching_benchmarks.py` (2/2, 14 ground-truth cases: identical, resized, 20% center & off-center crop, mirror, letterbox, color grading, subtitles+watermark, 0.8×/1.25× speed, 12 fps, audio-only reuse, 2 negative controls — Precision `1.000`, Recall `1.000`, FPR `0.000`, temporal IoU `0.871–0.986`) + `test_advanced_matching.py` (4/4: multimodal persistence, Dashboard live counts, clear cascade, collection scoping, standalone audio persistence, 1× USearch mirrored ONNX retrieval, cancelled job retry); Vitest `app.test.tsx` (11/11); Rust `cargo clippy` (0) & `cargo test` (7/7) |
| Explainable risk engine, comparison timeline, PDF export & batch scans | M8 | `PLANNED` | — |
| Optional user-triggered online discovery | M9 | `PLANNED` | — |
| Signed macOS DMG & Windows MSI/NSIS installers | M10 | `PLANNED` | — |
