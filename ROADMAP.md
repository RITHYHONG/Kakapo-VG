# Kakapo VG — Milestone Roadmap & Risk Register

Implementation strictly follows sequential milestone verification. **No milestone begins until the previous milestone passes all acceptance criteria.**

---

## Milestone Plan (M1 – M10)

### M1 — Desktop Foundation *(Verified)*
- **Scope:** Repository architecture & docs, Tauri 2 + Rust host, React + TypeScript + Vite + Tailwind + shadcn/ui shell with 6-section navigation, managed Python 3.12 sidecar with authenticated loopback IPC, complete 22-table SQLite schema via SQLAlchemy 2 + Alembic, 13-state job lifecycle + crash recovery, local video import via FFprobe + streaming SHA-256, persisted settings, diagnostics, and full M1 automated test suite.
- **Acceptance Criteria:**
  1. Desktop app architecture compiles cleanly and launches locally (Rust/Tauri verified once Rust toolchain is present; React + Python sidecar verified end-to-end).
  2. Videos (MP4/MOV/AVI/MKV/WebM) are imported locally via real FFprobe inspection (spoofed/corrupted files rejected).
  3. Metadata, checksums, settings, and job state transitions persist across restarts in SQLite with FK integrity.
  4. Sidecar rejects all unauthenticated requests (`401`), handles graceful shutdown, and recovers interrupted jobs after unexpected termination.

### M2 — Video Processing *(Verified)*
- **Scope:** FFmpeg thumbnail generation, video preview serving via safe Tauri asset protocol, configurable fixed/adaptive frame extraction (`extracted_frames`), background job execution queue with live progress streaming and cooperative cancellation, disk cleanup & storage quotas.
- **Acceptance:** End-to-end offline thumbnail + keyframe extraction on multi-format videos with persisted frames and working job cancellation.

### M3 — Scene Detection *(Verified)*
- **Scope:** PySceneDetect integration (`AdaptiveDetector`/`ContentDetector`), shot boundary persistence (`scenes`), scene-representative keyframe selection with near-duplicate pruning, scene timeline UI preview.
- **Acceptance:** Accurate scene boundaries and representative keyframes persisted and visualized offline.

### M4 — Visual AI *(Verified)*
- **Scope:** ONNX Runtime model manager with SHA-256 verification (`model_registry`/`model_versions`), SigLIP Base (`INT8`/`FP16`, Apache-2.0) and OpenCLIP ViT-B/32 (`FP32`, MIT) vision-only ONNX inference (CoreML/DirectML + CPU fallback), air-gapped `.onnx` import, perceptual hashing (`pHash`/`dHash`/128-bin HSV histograms), disk-backed binary `.bin` embedding storage (`frame_embeddings`), and side-by-side pairwise visual comparison UI.
- **Acceptance:** Detects known visual matches between two local videos with separated metrics and verified offline tests across Python, React, and Rust.

### M5 — Reference Library *(Verified)*
- **Scope:** Versioned USearch vector index (`index_versions`, swappable `VectorIndexBackend`), reference collections (`reference_collections`/`collection_videos`), incremental indexing (skip unchanged vectors without regenerating embeddings), duplicate import filtering, index SHA-256 integrity verification, backup, corruption recovery rebuild, and multi-reference visual library search.
- **Acceptance:** Query video searches cleanly against a multi-video local reference library (all references or scoped collection) with verified corruption recovery and zero data loss across Python, React, and Rust.

### M6 — Audio Intelligence *(Verified)*
- **Scope:** Reversible Alembic migration `0002_collection_audio_assets`, FFmpeg ephemeral `11,025 Hz` mono PCM extraction, dual-engine offline audio fingerprinting (`chromaprint_fpcalc_v2` via `fpcalc` primary + transparent pure-NumPy `chroma_subfp_v1` fallback with silence masking and strict algorithm isolation), 3-band 16-bit inverted sub-fingerprint index with offset-delta histogramming & vectorized Hamming BER segment alignment, Local Audio Reference Library (`Videos | Audio Tracks` tabs with Reference Collections), automatic `ANALYZING_AUDIO` stage, and interactive `AudioMatchesPanel` with click-to-seek.
- **Acceptance:** Accurately identifies exact, re-encoded, and offset-embedded audio segments against indexed standalone and video audio references while rejecting unrelated audio and silence completely offline across Python, React, and Rust.

### M7 — Advanced Matching *(Verified)*
- **Scope:** Profile-aware query-time transformation robustness (`Eco` single-pass; `Balanced` symmetric matte border trim + horizontal mirror + multi-scale `64×36` ZNCC crop verification; `Performance` + center-crop ONNX pass) keeping the reference vector index at 1× size, iterative RANSAC + monotonic DP temporal sequence alignment (`0.65×–1.55×` speed), multimodal visual + M6 audio segment fusion persisted into existing `matches`/`match_segments`/`match_evidence` tables, cancellable `SEARCHING_REFERENCES → MATCHING_SEGMENTS → COMPLETED` background job + retry, `TemporalMatchesPanel` with click-to-seek & explainable evidence inspector, and 14-case offline ground-truth transformation benchmark suite.
- **Acceptance:** Measurable precision (`1.000`), recall (`1.000`), FPR (`0.000`), and temporal IoU (`0.871–0.986`) documented per transformation type in `TEST_REPORT.md` across Python, React, and Rust.

### M8 — Reporting *(Verified)*
- **Scope:** Transparent deterministic risk classification engine (`LOW`/`MEDIUM`/`HIGH`/`REVIEW_REQUIRED`, `0`-reference guard), interactive dual-track `ComparisonTimeline` wired to video seek & evidence focus, persisted per-match `review_notes`, user licensing attestation (default `false`), backend sequential `batch_analyze` pipeline (`POST /v1/scans/batch`), structured Markdown + offline **ReportLab (BSD-3-Clause)** PDF export with embedded matched keyframe previews (`reports`), atomic Rust Save-As export (`dialog:allow-save`), and `Scan Jobs | Generated Reports` tabs in Scan History.
- **Acceptance:** User completes a full local investigation (single or batch) from import to archived and exported PDF/Markdown report with zero fabricated scores and 65/65 cross-stack tests verified.

### M9 — Online Discovery *(Verified — Strictly Optional, Disabled by Default)*
- **Scope:** Explicit user-triggered external discovery behind off-by-default `privacy.online_discovery_enabled`: SSRF-hardened allowlisted HTTPS client (`www.googleapis.com`, `www.youtube.com`, `vimeo.com`, `api.acoustid.org`), keyless YouTube/Vimeo oEmbed + offline manual HTTPS reference URL attachment (zero arbitrary-page scraping), quota-aware YouTube Data API v3 metadata search (`X-goog-api-key` header), on-demand Chromaprint AcoustID v2 lookup with non-commercial license notice, manual keyframe reverse-image search helpers (`Reveal Frame File` + validated HTTPS browser links, zero automatic frame uploads), Rust OS Keychain (`keyring 3.6.3`) secret storage, persisted `source_candidates` verification (`unverified` / `user_confirmed` / `dismissed` + notes), and M8 PDF/Markdown report integration (`scan_scope = local_and_online`) keeping local similarity risk strictly separate.
- **Acceptance:** Zero outbound network calls occur by default; all 4 optional discovery workflows, OS Keychain isolation, URL/SSRF protections, and M8 `local_and_online` report integration pass 78/78 cross-stack tests offline.

### M10 — Production Release *(Verified — v1.0.0)*
- **Scope:** Version bump to `v1.0.0` across all 5 manifests, PyInstaller `--onedir` frozen Python 3.12 sidecar with `sys._MEIPASS` Alembic support, strictly LGPLv2.1+-only FFmpeg/FFprobe (source-built VideoToolbox/AudioToolbox on macOS `arm64`, BtbN LGPL-shared on Windows `x64`) + SHA-256-pinned Chromaprint `1.6.2` staging and automated `--enable-gpl`/`--enable-nonfree`/Homebrew rejection gate, ADR-006 user binary substitution (`KAKAPO_VG_*_BIN`), Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) orphan-process guard, CycloneDX 1.5 SBOM (653 components) + embedded `THIRD_PARTY_NOTICES.txt` viewable in **Settings → Engine & Backup**, conditional macOS recursive Hardened Runtime `codesign` + Apple Notarization and Windows Authenticode signing in `.github/workflows/release.yml`, and frozen-sidecar clean-machine + `SIGKILL` crash-recovery smoke tests.
- **Acceptance:** Passes 87/87 cross-stack automated tests, generates valid CycloneDX 1.5 SBOM + notices, freezes PyInstaller `--onedir` sidecar (`270.4 MiB`) passing all 5/5 E2E + `SIGKILL` crash-recovery smoke checks locally, and ships reproducible dual-platform macOS `.dmg` & Windows `.msi`/`.exe` release automation.

---

## Major Technical Risk Register

| ID | Risk | Severity | Impacted Milestones | Mitigation |
|---|---|---|---|---|
| R1 | **8 GB RAM OOM on Apple M2** when decoding HD/4K video alongside ONNX inference & vector index | High | M2, M4, M5, M7 | Vision-only ONNX towers (FP16/INT8), strict single-model residency, micro-batching, streaming FFmpeg decode, memory-mapped USearch indexes, Eco/Balanced profiles |
| R2 | **FFmpeg / Chromaprint GPL license contamination** from system/Homebrew builds | Critical | M6, M10 | Never bundle Homebrew FFmpeg; build/package verified LGPLv2.1+ binaries without `--enable-gpl`/`--enable-nonfree`; external subprocess invocation only |
| R3 | **CoreML / DirectML silent operator fallback or slow startup** | High | M4, M10 | Static `224×224` vision graphs, startup EP self-test benchmark, `.mlmodelc` cache persistence, explicit CPU fallback toggle |
| R4 | **PyInstaller + Tauri 2 macOS Gatekeeper / Notarization rejection** of nested `.dylib`s inside sidecar | High | M10 | Dedicated Hardened Runtime `entitlements.plist`, recursive pre-bundle `codesign` script, early macOS notarization dry-run on CI |
| R5 | **High false-positive rate on semantically similar but unrelated footage** (e.g., two different videos of the same city/person) | High | M4, M7, M8 | Multi-layer verification (pHash + CLIP + mandatory temporal sequence alignment), explicit benchmark dataset with "different footage, same subject" negative controls, conservative `REVIEW_REQUIRED` / `MEDIUM` risk separation |
| R6 | **Orphaned Python sidecar processes** surviving desktop app force-quit | Medium | M1, M10 | Rust `Exit` hook + authenticated `/v1/system/shutdown` + Windows Job Objects + Python parent-PID watchdog thread |
| R7 | **Cross-platform path / file-locking discrepancies** (Windows open file handles blocking SQLite backup or temp cleanup) | Medium | M1–M10 | Use SQLite online backup API, explicit session/file handle context managers, Windows CI runner testing from M1 onward |
| R8 | **Missing local Rust toolchain during initial dev setup** | Medium | M1 | Clearly surface Rust prerequisite (`rustup`), keep `src-tauri` code cleanly structured and ready for `cargo test` / `tauri dev` as soon as Rust is installed |
