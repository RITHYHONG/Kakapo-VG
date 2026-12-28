# Kakapo VG — Verification & Test Report

This document records **actual observed test executions only**.

---

## Environment Audit (2026-12-28)

- **Machine:** macOS (Darwin 25.2.0), Apple M2 (`arm64`), 8 cores, 8 GB RAM
- **Node / npm:** Node `v22.23.5`, npm `10.9.9`
- **Python / uv:** `uv 0.12.5`, CPython `3.12.14` (locked in `engine/.venv`)
- **Rust / Cargo:** `rustc 1.101.0 (4fe83d837 2026-12-22) (Homebrew)`, `cargo 1.101.0 (6b5fa4792 2026-12-16) (Homebrew)`
- **FFmpeg / FFprobe:** `9.0.1` (`/opt/homebrew/bin`, compiled with `--enable-gpl` — dev subprocess only)
- **SQLite:** `3.51.0`
- **Xcode CLT:** `/Applications/Xcode.app/Contents/Developer` (`clang`, `xcodebuild`)
- **Chromaprint (`fpcalc`):** Not installed yet (required starting at M6)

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

- **Status:** **VERIFIED** (22 / 22 automated tests passing across Python, TypeScript, and Rust; 0 lint/clippy/mypy/tsc warnings; live native macOS Tauri 2 window running and authenticated against the local Python sidecar).
- **Synthetic Smoke Fixture Ready:** 5-second 1280×720 H.264/AAC MP4 generated for hands-on UI check inside the running macOS window.
- **Next Gate:** Confirm hands-on UI smoke check in the open window (import, inspect, backup, quit/relaunch), then begin planning **M2 — Video Processing**.
