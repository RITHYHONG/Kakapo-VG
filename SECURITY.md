# Kakapo VG — Security & Privacy Architecture

Kakapo VG is engineered as a **local-first, zero-trust-IPC desktop application** that handles untrusted media files without exposing user data to external networks or local privilege escalation.

---

## 1. Threat Model & Trust Boundaries

| Boundary | Threat | Mitigation |
|---|---|---|
| Localhost IPC (`127.0.0.1`) | Other local processes or browser tabs (via DNS rebinding / CSRF) calling the Python engine | Ephemeral OS-assigned port; bind strictly to `127.0.0.1`; require 256-bit CSPRNG `X-KakapoVG-Token` on **every** endpoint (including `/v1/health`) verified with `hmac.compare_digest`; strict `Host` header & loopback IP enforcement; auth token delivered via stdin pipe (never `argv`) |
| WebView ↔ Host | Compromised renderer attempting arbitrary file read/write or shell execution | Tauri 2 least-privilege capabilities; React never accesses filesystem or sidecar HTTP directly; all file selections come from native OS dialogs or drop events validated by Rust |
| Local Media Streaming (`kakapomedia://`) | Arbitrary local file reads, path traversal, token leakage in DOM URLs, or RAM exhaustion from large videos | Strictly ID-only custom Tauri URI scheme (`/videos/{id}/thumbnail`, `/videos/{id}/stream`, `/frames/{id}`); Rust validates IDs and resolves canonical paths via authenticated sidecar (`artifacts_dir` confinement + verified DB rows); zero bearer tokens in URLs; strict CSP (`img-src`/`media-src` locked to `kakapomedia:` / `http://kakapomedia.localhost`); `2 MiB` max `206` chunk cap |
| Untrusted Video Files | Malicious filenames (`; rm -rf`, `../`, leading `-`), spoofed extensions, malformed FFmpeg containers | `subprocess.run(argv, shell=False)` exclusively; explicit `file:` prefix / `--` option termination; strict path canonicalization; reject directories/symlinks-to-devices/null bytes; verify actual media streams via `ffprobe`; strict subprocess timeouts |
| SQLite Database | SQL injection, database corruption on crash | 100% parameterized SQLAlchemy 2.0 queries (zero string-formatted SQL); WAL mode + `PRAGMA foreign_keys = ON`; transactional commits; online backup API |
| Model Downloads (M4) | Tampered or MITM model weights / pickle deserialization RCE | **ONNX format only** (never `torch.load` / pickle on untrusted files); HTTPS with TLS verification; mandatory SHA-256 verification against pinned manifest before loading |
| Optional Online Discovery (M9) | SSRF against localhost/metadata IPs, open redirects, arbitrary web scraping, XSS via oEmbed HTML, or API key leakage | Off by default (`privacy.online_discovery_enabled = false`, server-enforced `403`); hardcoded outbound HTTPS allowlist (`www.googleapis.com`, `www.youtube.com`, `vimeo.com`, `api.acoustid.org`); `follow_redirects=False`; `512 KiB` response cap; private/loopback IP & non-443 port rejection in both Rust & Python; oEmbed `html` payloads discarded; zero arbitrary-page scraping; YouTube key transmitted only via `X-goog-api-key` header (never query strings); Rust `open_external_url` / `reveal_frame_in_folder` validated without exposing raw JS opener permissions |
| Error Handling & Logs | Leaking auth tokens, credentials, or internal stack traces to UI or logs | Redact auth headers/tokens and `SecretKey` debug wrappers from all logs; never persist API keys in SQLite `scan_jobs` or events; return sanitized error envelopes (`code`, `message`, `retryable`) to UI; store structured diagnostics locally only |

---

## 2. Privacy Guarantees

1. **Offline by Default:** Zero outbound network calls during startup, video import, scanning, library indexing, audio analysis, or report generation.
2. **No Automatic Uploads:** User videos, frames, hashes, embeddings, and audio fingerprints never leave the local machine unless the user explicitly invokes an opt-in M9 online discovery action (and even then, videos themselves are never uploaded).
3. **Zero Telemetry:** No analytics, crash reporters, or phone-home beacons by default.
4. **Non-Destructive File Handling:** Imported videos stay in their original location on disk. Deleting a video from Kakapo VG removes only Kakapo VG's database record and derived artifacts — **never** the user's original source file.
5. **Safe Temporary Storage & Cleanup:** Temporary audio/frame extraction directories are created under `<data_dir>/temp/<job_id>` with restrictive permissions (`0700` on POSIX) and cleaned immediately upon job completion, cancellation, or startup sweep.

---

## 3. Secret & Credential Rules

- Ephemeral sidecar tokens are generated in memory per launch and never written to disk or logged.
- Optional user-provided API keys (M9 YouTube Data API v3 / AcoustID v2, when enabled by the user) are stored exclusively in native OS credential storage via Rust (`keyring` v3 → macOS Keychain / Windows Credential Manager under `com.kakapovg.desktop`), never in SQLite, `.env`, logs, or WebView readback. Keys are injected transiently per user-triggered loopback request via dedicated headers (`X-KakapoVG-YouTube-Key` / `X-KakapoVG-AcoustID-Key`).
- `.env*` files are excluded in `.gitignore` and never required for core offline operation.

---

## 4. Dependency & Supply Chain Security

- Pin frontend (`package-lock.json`), Rust (`Cargo.lock`), and Python (`uv.lock`) dependency lockfiles.
- Generate a deterministic **CycloneDX 1.5 SBOM** (`SBOM-cyclonedx.json`) and consolidated **`THIRD_PARTY_NOTICES.txt`** on every release via `scripts/generate_sbom_and_notices.py`, embedding notices inside the desktop package (`Settings → Engine & Backup → About & Third-Party Notices`).
- Enforce SHA-256 verification on all downloaded release binaries (`ffmpeg-7.1.1.tar.xz`, BtbN `checksums.sha256`, Chromaprint `1.6.2`) and run the automated LGPL/non-GPL gate (`scripts/verify_lgpl_binaries.py`) before building installers.
- Use minimal least-privilege GitHub Actions permissions (`contents: read` on build jobs; `contents: write` restricted to the final tag-triggered release publisher) and conditional signing secrets (see [PACKAGING.md](PACKAGING.md)).
- Protect against orphaned sidecar processes on Windows via Win32 Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) and on macOS/Windows via `RunEvent::Exit` shutdown + Python parent-PID watchdog.
- Inspect every binary redistribution license (see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)).

---

## 5. Reporting a Vulnerability

If you discover a security or privacy vulnerability in Kakapo VG, please **do not** open a public GitHub issue.

Report it privately through [GitHub Security Advisories](https://github.com/RITHYHONG/Kakapo-VG/security/advisories/new) with:
- A clear description of the issue and affected component (`src/`, `src-tauri/`, or `engine/`)
- Steps to reproduce or a minimal proof of concept
- Any suggested mitigation

We will acknowledge reports promptly and coordinate a fix before public disclosure.
