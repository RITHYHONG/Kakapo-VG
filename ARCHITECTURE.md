# Kakapo VG — System Architecture

## 1. Architectural Overview

Kakapo VG uses a **three-tier local desktop architecture** that strictly separates native OS/security boundaries, reactive presentation, and CPU/NPU-intensive media + ML workloads:

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        Tauri 2 Desktop Application                      │
│                                                                         │
│  ┌───────────────────────────────┐    ┌──────────────────────────────┐  │
│  │   React + TypeScript WebView  │    │       Rust Host Core         │  │
│  │  - Dashboard / Scanner / etc. │    │  - Window & Tray Lifecycle   │  │
│  │  - Zustand + TanStack Query   │───▶│  - Native File Dialogs       │  │
│  │  - Zod Contract Validation    │◀───│  - Path Allowlist Guard      │  │
│  │  - Zero direct FS/HTTP access │IPC │  - Sidecar Process Supervisor│  │
│  └───────────────────────────────┘    │  - CSPRNG Token Generator    │  │
│                                       │  - Authenticated HTTP Client │  │
│                                       └──────────────┬───────────────┘  │
└──────────────────────────────────────────────────────┼──────────────────┘
                                                       │
                             127.0.0.1:<ephemeral_port>│
                             X-KakapoVG-Token (256-bit)│
                             X-Request-ID / Corr-ID    │
                                                       ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                   Managed Python 3.12 Sidecar Engine                    │
│  ┌──────────────────┐  ┌──────────────────┐  ┌───────────────────────┐  │
│  │ FastAPI Local IPC│  │ Job Orchestrator │  │ Media / AI / Audio    │  │
│  │ - Loopback Guard │  │ - 13-State FSM   │  │ - FFprobe / FFmpeg    │  │
│  │ - Constant-Time  │  │ - Cooperative    │  │ - PySceneDetect (M3)  │  │
│  │   Token Verify   │  │   Cancellation   │  │ - ONNX CLIP/SigLIP(M4)│  │
│  │ - Strict Allow-  │  │ - Crash Recovery │  │ - USearch Index (M5)  │  │
│  │   listed Routes  │  │   on Startup     │  │ - Chromaprint (M6)    │  │
│  └────────┬─────────┘  └────────┬─────────┘  └───────────┬───────────┘  │
│           └─────────────────────┼────────────────────────┘              │
│                                 ▼                                       │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │        SQLite (WAL, FK=ON) + Versioned Local Artifact Store       │   │
│  │  - kakapo_vg.db (22 normalized tables via SQLAlchemy 2 + Alembic) │   │
│  │  - artifacts/frames/ | artifacts/embeddings/ | artifacts/indexes/│   │
│  └──────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────┘
```

### Why This Separation Exists
1. **Privilege Minimization:** The React WebView never receives direct arbitrary filesystem permissions or the sidecar HTTP bearer secret. Every privileged action crosses an explicit, audited Rust `#[tauri::command]`.
2. **Process Isolation & Memory Reclamation:** Heavy video decoding, NumPy buffers, and ONNX Runtime sessions live inside the Python sidecar. On crashes or memory pressure, Rust cleanly terminates and restarts the sidecar without crashing the UI or corrupting SQLite.
3. **Cross-Platform Consistency:** Rust handles platform-specific process supervision (macOS POSIX signals vs. Windows Job Objects), app data directories, and native dialogs, while Python provides a unified media/AI runtime across macOS `arm64` and Windows `x64`.

---

## 2. Component Ownership Boundaries

### 2.1 Rust / Tauri Host (`src-tauri/`)
- **Lifecycle:** Starts sidecar lazily or on boot, performs authenticated readiness handshake, registers graceful shutdown on `RunEvent::ExitRequested` / `Exit`.
- **Process Supervision (`sidecar.rs`):**
  - Generates a 32-byte (256-bit) cryptographically secure random hex token (`OsRng` / `getrandom`) per sidecar instance.
  - Launches Python sidecar (dev: workspace `.venv` Python; prod: PyInstaller-bundled Tauri `externalBin` sidecar).
  - Delivers bootstrap configuration (`auth_token`, `data_dir`, `db_path`, `parent_pid`) over **stdin JSON** and immediately closes stdin so secrets never appear in `argv`, environment dumps, or process tables.
  - Reads the single-line JSON readiness handshake from stdout: `{"event":"ready","host":"127.0.0.1","port":54321,"pid":1234,"version":"0.1.0"}`.
  - Monitors child exit status and provides automatic/explicit crash recovery with bounded backoff.
  - On shutdown, sends authenticated `POST /v1/system/shutdown`, waits up to 3 seconds for clean exit, then forcefully kills the process if hung.
- **Custom Local Media Protocol (`media_protocol.rs`):**
  - Registers Tauri 2 asynchronous URI scheme `kakapomedia` (`kakapomedia://localhost/...` on macOS/Linux; `http://kakapomedia.localhost/...` on Windows WebView2) strictly locked to ID-only routes (`/videos/{id}/thumbnail`, `/videos/{id}/stream`, `/frames/{id}`).
  - Resolves canonical local file descriptors via the authenticated sidecar (`GET /v1/media/resolve/{kind}/{id}`) — never accepts filesystem paths from the renderer and never exposes `X-KakapoVG-Token` in media URLs.
  - Serves RFC 9110 `206 Partial Content` byte ranges directly from disk (`File::seek` + `take`) with a `2 MiB` chunk cap per response so scrubbing multi-GB videos stays memory-safe on 8 GB RAM hardware.
- **OS Keychain & Validated External Opening (`credentials.rs` & `security.rs`, M9):**
  - Stores optional user-supplied third-party API keys (`youtube_data_api_v3`, `acoustid_api_v2`) strictly inside macOS Keychain / Windows Credential Manager (`keyring` v3 under service `com.kakapovg.desktop`). The WebView receives only boolean configured status (`DiscoveryCredentialsStatus`), never raw secrets.
  - Injects keys transiently via dedicated loopback headers (`X-KakapoVG-YouTube-Key`, `X-KakapoVG-AcoustID-Key`) only on explicit user-triggered discovery commands; keys are never persisted to SQLite, `ScanJob` configs, or logs.
  - Wraps `tauri-plugin-opener` strictly inside validated Rust commands (`open_external_url` enforcing public `https://` port-443 non-private URLs; `reveal_frame_in_folder` resolving only verified DB frame IDs via `/v1/media/resolve?kind=frame&id=...`) without granting raw JS opener permissions in `capabilities/default.json`.
- **IPC Bridge (`ipc.rs` & `commands.rs`):**
  - Attaches `X-KakapoVG-Token`, `X-Request-ID`, and `X-Correlation-ID` to every request (plus transient OS Keychain headers strictly on explicit M9 discovery commands).
  - Enforces per-operation timeouts (e.g., 5 s health, 120 s large-file import/hash, 30 s DB query).
  - Maintains a canonicalized user-approved file allowlist populated from native file dialogs and drag-and-drop drop events.

### 2.2 React / TypeScript UI (`src/`)
- **Routing & Views:** Single-window desktop workspace with 6 top-level views:
  1. **Dashboard** — live metrics from SQLite, engine health, index status, recent imports/scans.
  2. **Video Scanner** — local video picker + drag-and-drop, FFprobe metadata display, profile selection (`Eco` / `Balanced` / `Performance`), job status & cancellation.
  3. **Analysis Results** — explainable match & evidence workspace (M1 inspects imported video metadata & job audit trail; M4–M8 populate visual/audio/temporal comparison timeline).
  4. **Reference Library** — searchable grid/list view of imported reference videos & collections (M1 shows imported videos; M5 adds vector indexing & collections).
  5. **Scan History** — chronological ledger of all scan jobs, states, durations, errors, and state-transition event logs.
  6. **Settings** — persisted application settings, resource limits, hardware diagnostics, privacy guardrails, storage management, and sidecar lifecycle controls.
- **State Management:**
  - `TanStack Query` for all backend read/write state, cache invalidation, and polling/subscriptions.
  - `Zustand` for local UI state (active view, theme, selected video/job IDs).
  - `React Hook Form` + `Zod` for all validated configuration forms.

### 2.3 Python Local Engine (`engine/kakapo_vg_engine/`)
- **Strict Loopback Server:** Uvicorn + FastAPI bound solely to `127.0.0.1` on port `0` (ephemeral OS-assigned port). Never binds `0.0.0.0` or `::`.
- **Auth & Anti-DNS-Rebinding Middleware (`security/auth.py`):**
  - Verifies remote client IP is `127.0.0.1`.
  - Verifies HTTP `Host` header matches `127.0.0.1:<bound_port>`.
  - Verifies `X-KakapoVG-Token` on **every** route (including `/v1/health`) via `hmac.compare_digest`.
- **Database Layer (`db/`):**
  - SQLAlchemy 2.0 ORM over SQLite in `WAL` mode with `PRAGMA foreign_keys = ON`, `PRAGMA synchronous = NORMAL`, and `PRAGMA busy_timeout = 5000`.
  - Alembic migrations executed automatically on engine startup before serving requests.
- **Media Validation (`media/`):**
  - Safe `subprocess.run([...], shell=False)` invocation of `ffprobe` / `ffmpeg` with explicit `--` or `file:` URI guarding, strict timeouts, and no shell interpolation.
  - Validates actual container/video streams (never trusts filename extension alone).
  - Computes streaming SHA-256 checksums in 1 MiB chunks so 10 GB+ video files consume constant O(1) RAM.

---

## 3. Typed IPC Contract Specification

Every IPC exchange uses a uniform envelope verified by Pydantic v2 (Python), Serde (Rust), and Zod (TypeScript):

### Response Envelope
```json
{
  "ok": true,
  "request_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "correlation_id": "550e8400-e29b-41d4-a716-446655440000",
  "operation": "video.import",
  "timestamp_utc": "2026-12-28T07:00:00Z",
  "data": { "...": "..." },
  "error": null
}
```

### Error Envelope
```json
{
  "ok": false,
  "request_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "correlation_id": "550e8400-e29b-41d4-a716-446655440000",
  "operation": "video.import",
  "timestamp_utc": "2026-12-28T07:00:00Z",
  "data": null,
  "error": {
    "code": "INVALID_MEDIA_FILE",
    "message": "The selected file does not contain a valid decodable video stream.",
    "retryable": false,
    "details": { "reason": "no_video_stream" }
  }
}
```

### Allowlisted M1–M9 Operations
| Operation | HTTP Method & Path | Timeout | Description |
|---|---|---|---|
| `system.health` | `GET /v1/health` | 5 s | Authenticated liveness, engine version, DB schema version, hardware summary |
| `system.diagnostics` | `GET /v1/diagnostics` | 10 s | OS/CPU/RAM/EP probe, FFmpeg/FFprobe availability, DB path & size, active jobs |
| `system.shutdown` | `POST /v1/system/shutdown` | 5 s | Graceful cancellation of active jobs and clean server stop |
| `dashboard.stats` | `GET /v1/dashboard/stats` | 10 s | Real SQLite counts (videos, references, jobs, matches, review queue, index health) |
| `video.import` | `POST /v1/videos/import` | 120 s | Validates media via FFprobe, streams SHA-256, generates poster thumbnail, persists video + metadata + job events |
| `video.list` | `GET /v1/videos` | 10 s | Lists imported videos with role, `collection_id`, `duplicates_only`, and search filtering, metadata, collection tags, indexing status, and frame/scene counts |
| `video.get` | `GET /v1/videos/{video_id}` | 10 s | Fetches full video record, technical metadata, playability flags, scene count, and extracted frame count |
| `video.delete` | `DELETE /v1/videos/{video_id}` | 15 s | Removes database record, cascaded scenes/frames, and managed artifacts while preserving the original source file |
| `video.detect_scenes` | `POST /v1/videos/{video_id}/detect-scenes` | 15 s | Enqueues offline PySceneDetect (`AdaptiveDetector` / `ContentDetector`) shot detection + optional scene-linked keyframes |
| `video.scenes.list` | `GET /v1/videos/{video_id}/scenes` | 10 s | Returns ordered `scenes` timeline enriched with per-scene frame counts and representative frame IDs |
| `video.extract_frames` | `POST /v1/videos/{video_id}/extract-frames` | 15 s | Enqueues background keyframe extraction (`scene`, `adaptive`, `fixed`, `high_accuracy`) on bounded `BackgroundJobWorker` |
| `video.frames.list` | `GET /v1/videos/{video_id}/frames` | 10 s | Returns paginated persisted `extracted_frames` ordered by `frame_index` with optional `scene_id` filter |
| `video.preview_proxy` | `POST /v1/videos/{video_id}/preview-proxy` | 15 s | Enqueues on-demand local 720p MP4/WebM preview proxy (or fast lossless remux) for non-native containers (MKV/AVI) |
| `video.embed` | `POST /v1/videos/{video_id}/embed` | 15 s | Enqueues offline `perceptual-v1` fingerprinting + `GENERATING_EMBEDDINGS` ONNX inference into binary `.bin` storage |
| `video.compare` | `POST /v1/videos/compare` | 60 s | Runs multi-layer pairwise visual comparison (exact file/frame SHA-256, pHash, dHash, HSV histogram, ONNX CLIP/SigLIP cosine) between two local videos |
| `models.list` | `GET /v1/models` | 10 s | Lists pinned ONNX vision models, install status, active selection, live download progress, and available local ONNX execution providers |
| `models.download` | `POST /v1/models/{model_version_id}/download` | 15 s | Starts user-triggered streaming HTTPS download from pinned Hugging Face allowlist with live progress and mandatory SHA-256 check |
| `models.cancel` | `POST /v1/models/{model_version_id}/cancel` | 10 s | Cancels an in-flight model download and removes temporary `.part` files |
| `models.import` | `POST /v1/models/{model_version_id}/import` | 120 s | Validates and imports a local `.onnx` file offline after strict SHA-256 verification against `expected_sha256` |
| `models.activate` | `POST /v1/models/{model_version_id}/activate` | 10 s | Sets an installed model version as `processing.active_visual_model` |
| `models.delete` | `DELETE /v1/models/{model_version_id}` | 15 s | Removes local `.onnx` weights and compiled CoreML cache while keeping DB catalog row intact for `frame_embeddings` FK integrity |
| `collections.list` / `create` / `update` / `delete` | `GET/POST /v1/collections`, `PATCH/DELETE /v1/collections/{id}` | 10 s | Manages Reference Collections (`reference_collections`) non-destructively (deleting a collection preserves videos) |
| `collections.add_video` / `remove_video` | `POST /v1/collections/{id}/videos`, `DELETE /v1/collections/{id}/videos/{video_id}` | 10 s | Assigns or removes videos from Reference Collections (`collection_videos`) |
| `index.status` | `GET /v1/index/status` | 10 s | Reports live `index_versions` health (`healthy`/`stale`/`corrupted`/`uninitialized`), indexed vs. unindexed reference counts, and vector counts |
| `index.verify` | `POST /v1/index/verify` | 30 s | Verifies on-disk `.usearch` SHA-256 checksum, USearch loadability, and SQLite-to-index vector key parity |
| `index.backup` | `POST /v1/index/backup` | 30 s | Creates a SHA-256 verified snapshot + JSON manifest of the active `.usearch` index under `<data_dir>/db/backups/indexes/` |
| `index.rebuild` | `POST /v1/index/rebuild` | 15 s | Enqueues a background `reindex_library` job rebuilding a fresh `active` USearch index from persisted `.bin` embeddings |
| `video.index` | `POST /v1/videos/{video_id}/index` | 15 s | Enqueues incremental `index_reference` indexing (skipping unchanged vectors unless `force=true`) |
| `library.search` | `POST /v1/library/search` | 60 s | Runs sub-linear USearch multi-reference visual search (optionally scoped to `collection_id`) with separated perceptual + AI evidence pairs |
| `media.resolve` | `GET /v1/media/resolve/{kind}/{item_id}` | 10 s | Internal authenticated descriptor lookup (`thumbnail`, `stream`, `frame`) used exclusively by Rust's `kakapomedia` protocol |
| `storage.summary` | `GET /v1/storage/summary` | 15 s | Computes real local disk usage breakdown across DB/backups, thumbnails, frames, preview proxies, and temp scratch |
| `storage.cleanup` | `POST /v1/storage/cleanup` | 30 s | Safely cleans inactive temp scratch, cached preview proxies, and orphaned artifacts without touching user source videos |
| `job.list` | `GET /v1/jobs` | 10 s | Lists scan/import/processing jobs with pagination and status filtering |
| `job.get` | `GET /v1/jobs/{job_id}` | 10 s | Returns job record plus ordered `scan_job_events` timeline |
| `job.cancel` | `POST /v1/jobs/{job_id}/cancel` | 10 s | Requests cooperative cancellation (terminating active FFmpeg subprocess) and transitions job to `CANCELLED` |
| `job.retry` | `POST /v1/jobs/{job_id}/retry` | 120 s | Creates a fresh retry attempt for a `FAILED` or `CANCELLED` import, extraction, or proxy job |
| `settings.get` | `GET /v1/settings` | 10 s | Reads persisted `application_settings` key-value configuration |
| `settings.update` | `PUT /v1/settings` | 10 s | Validates and atomically updates persisted settings |
| `database.backup` | `POST /v1/database/backup` | 30 s | Uses SQLite online backup API (`sqlite3.Connection.backup`) to snapshot DB |
| `discovery.candidates.list` / `save` / `update` / `delete` | `GET/POST /v1/videos/{id}/source-candidates`, `PATCH/DELETE /v1/source-candidates/{id}` | 10 s | Manages persisted `source_candidates` verification statuses (`unverified` / `user_confirmed` / `dismissed`) and manual provenance notes |
| `discovery.url.inspect` | `POST /v1/videos/{id}/source-candidates/url` | 20 s | Validates public `https://` URLs; fetches keyless YouTube/Vimeo oEmbed metadata when opt-in enabled (optional 1-unit YouTube `videos.list` enrichment) or attaches offline with zero scraping |
| `discovery.youtube.search` | `POST /v1/discovery/youtube/search` | 20 s | Explicit user-initiated YouTube Data API v3 `search.list` (`X-goog-api-key` header, ~100 units); gated on `privacy.online_discovery_enabled` + `discovery.youtube_api_enabled` |
| `discovery.acoustid.lookup` | `POST /v1/discovery/acoustid/lookup` | 60 s | Explicit user-initiated AcoustID v2 lookup using on-demand cached compressed Chromaprint (`fpcalc`, rate-limited `<= 3 req/s`); gated on `privacy.online_discovery_enabled` + `discovery.acoustid_enabled` |

---

## 4. Storage Layout (Outside Workspace / User App Data Dir)

At runtime, Kakapo VG stores state in the OS-standard application data directory (configurable in Settings and overridable via `KAKAPO_VG_DATA_DIR` for isolated tests):
- **macOS:** `~/Library/Application Support/com.kakapovg.desktop/`
- **Windows:** `%LOCALAPPDATA%\Kakapo VG\`

```
<data_dir>/
├── db/
│   ├── kakapo_vg.db           # Primary SQLite database (WAL)
│   └── backups/              # Timestamped consistent SQLite backups
├── artifacts/
│   ├── thumbnails/           # Generated poster JPEG thumbnails (M2)
│   ├── frames/               # Extracted keyframes organized by video_id (M2/M3)
│   ├── previews/             # Optional on-demand local 720p preview proxies for MKV/AVI (M2)
│   ├── embeddings/           # Memory-mapped float16/float32 .npy / .bin tensors (M4)
│   ├── indexes/              # Versioned USearch vector index files (M5)
│   └── reports/              # Exported PDF reports (M8)
├── models/                   # Verified ONNX model weights with SHA-256 manifests (M4)
├── temp/                     # Ephemeral per-job scratch directories cleaned on finish
└── logs/                     # Structured JSONL rotating logs with correlation IDs
```

User-imported videos are referenced by canonical path (`videos.source_path`) and **never moved or modified** unless the user explicitly opts into managed storage copy.

---

## 5. Cross-Platform Limitations & Mitigations

| Area | macOS (Apple Silicon / Intel) | Windows 10/11 (x64) | Architectural Mitigation |
|---|---|---|---|
| WebView Engine | WKWebView (macOS 12+) | Microsoft Edge WebView2 (Chromium) | Restrict CSS/JS to Baseline Widely Available features or graceful fallbacks; verify visual parity on both engines |
| Child Process Termination | POSIX `SIGTERM` → `SIGKILL`; orphan prevention via parent PID monitor | No POSIX `SIGTERM`; requires Windows Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) + HTTP shutdown | Authenticated `/v1/system/shutdown` + Rust process kill + Python parent-PID watchdog thread |
| Path Semantics | Case-insensitive APFS by default, `/` separators, symlink `/var` → `/private/var` | Backslash separators, drive letters, UNC paths, 260-char legacy path limit, file locking on open handles | Always use `pathlib.Path` / `std::path::PathBuf`, canonicalize paths, close SQLite/file handles before delete/backup |
| AI Acceleration | ONNX Runtime `CoreMLExecutionProvider` (ANE/GPU; silent CPU fallbacks on unsupported ops; slow first-run `.mlmodelc` compile) | ONNX Runtime `DmlExecutionProvider` via `onnxruntime-directml` (DirectX 12; `Memcpy` overhead; iGPU dispatch latency) | Static `224x224` vision-only ONNX graphs; probe EPs at startup; allow explicit CPU override; benchmark before claiming acceleration |
| Vector Search Wheels | `faiss-cpu` pip wheels historically inconsistent on macOS `arm64`; `hnswlib` often triggers source builds | `hnswlib` frequently fails without MSVC Build Tools | Standardize on **USearch** (`usearch`, Apache 2.0) which publishes native macOS `arm64` and Windows `x64` wheels for Python 3.12 behind a `VectorIndex` interface |
| Sidecar Packaging & Signing | PyInstaller binary in `src-tauri/binaries/` requires Hardened Runtime entitlements + recursive `codesign` + Apple Notarization | Authenticode `.pfx` signing via `signtool.exe` for both installer and sidecar `.exe` | Separate macOS/Windows CI workflows in M10; test clean-machine installs on both OSes |
| FFmpeg / Chromaprint Licensing | Homebrew `ffmpeg` includes `--enable-gpl` (fine for local dev, **illegal** to bundle in proprietary commercial release) | Prebuilt "full" Windows FFmpeg builds are GPL | Compile/bundle strictly **LGPLv2.1+** FFmpeg and Chromaprint binaries without `--enable-gpl`/`--enable-nonfree` in M10; invoke strictly as external subprocesses |
