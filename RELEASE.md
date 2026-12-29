# Kakapo VG — Release Process & Clean-Machine QA Checklist

This guide defines the repeatable release engineering workflow for cutting verified **Kakapo VG** desktop releases (`v1.0.0` and onward).

---

## 1. Pre-Release Checklist

1. **Cross-Stack Verification Gate:**
   - Run `./scripts/verify_all.sh` locally (or confirm all 5/5 jobs in `.github/workflows/ci.yml` pass on `main`):
     - Python Engine: Ruff `0` errors, Mypy `--strict` `0` errors, full Pytest suite green on macOS + Windows.
     - Frontend: `tsc --noEmit`, Vitest UI suite, Vite production build green.
     - Rust & Tauri Host: `cargo clippy --all-targets -- -D warnings`, `cargo test` green on macOS + Windows.
2. **Version Consistency:**
   Confirm identical semantic version across all 5 manifests:
   - `package.json` & `package-lock.json`
   - `src-tauri/tauri.conf.json`
   - `src-tauri/Cargo.toml`
   - `engine/pyproject.toml`
   - `engine/kakapo_vg_engine/__init__.py`
3. **LGPL & License Compliance:**
   - Confirm `scripts/verify_lgpl_binaries.py` passes on both macOS `arm64` and Windows `x64` (`--enable-gpl` and `--enable-nonfree` absent; zero `/opt/homebrew` links on macOS).
   - Confirm `SBOM-cyclonedx.json` and `THIRD_PARTY_NOTICES.txt` are freshly generated and attached to the release.
   - Confirm Apple MobileCLIP weights remain excluded and AcoustID non-commercial disclaimers remain intact.

---

## 2. Cutting a Release

### Step A — Dry-Run Verification (Recommended First)
Trigger **Actions → Release → Run workflow** with `dry_run = true` on `main`.
Verify that both matrix legs (`macos-arm64` and `windows-x64`) succeed end-to-end:
- Frontend build & tests pass
- PyInstaller `--onedir` sidecar freezes cleanly
- LGPL FFmpeg/FFprobe + Chromaprint `1.6.2` stage and pass `verify_lgpl_binaries.py`
- `smoke_test_bundle.py` passes under stripped clean `PATH` (handshake, 401 guard, diagnostics, import → PDF report, `SIGKILL` crash recovery, graceful shutdown)
- Tauri 2 builds `.dmg` (macOS) and `.msi` + NSIS `.exe` (Windows)
- `SHA256SUMS-*.txt`, `SBOM-cyclonedx-*.json`, and `THIRD_PARTY_NOTICES.txt` upload cleanly

### Step B — Tag & Publish
Once dry-run artifacts pass clean-machine QA:
```bash
git checkout main
git pull --ff-only origin main
git tag -a v1.0.0 -m "Kakapo VG v1.0.0"
git push origin v1.0.0
```
GitHub Actions `.github/workflows/release.yml` automatically builds, tests, conditionally signs/notarizes, merges `SHA256SUMS.txt`, and creates a **Draft GitHub Release** (`--draft`) for final maintainer review attaching:
- `Kakapo_VG_1.0.0_aarch64.dmg` (macOS Apple Silicon)
- `Kakapo VG_1.0.0_x64_en-US.msi` & `Kakapo VG_1.0.0_x64-setup.exe` (Windows x64)
- `SBOM-cyclonedx-macos-arm64.json` & `SBOM-cyclonedx-windows-x64.json`
- `THIRD_PARTY_NOTICES.txt`
- `SHA256SUMS.txt`

---

## 3. Clean-Machine QA Checklist (macOS Apple Silicon & Windows x64)

Execute on a clean OS account/VM with **no Python, Homebrew, FFmpeg, or Chromaprint pre-installed**:

1. **Install & Launch:**
   - macOS: Mount `.dmg`, drag `Kakapo VG.app` to `/Applications`, launch cleanly (if unsigned/ad-hoc, verify expected Gatekeeper prompt; if Developer ID signed + notarized, verify zero Gatekeeper warning).
   - Windows: Install via `.msi` or `.exe`, launch from Start Menu cleanly (verify WebView2 runtime opens app).
2. **Offline-First & Diagnostics Verification:**
   - Disconnect network (Airplane Mode / Wi-Fi off).
   - Open **Settings → Engine & Backup**: verify `Engine Version: v1.0.0 (Bundled)`, `Media Toolchain: Ready · LGPLv2.1+ verified · Bundled`, `Audio Fingerprinter: Chromaprint (fpcalc · Bundled)`, and open **View Third-Party Notices**.
3. **End-to-End Local Investigation:**
   - Import 1 Reference clip and 1 Draft clip via native file picker.
   - Verify thumbnail, scene detection, frame extraction, visual comparison, audio matching, temporal segment matching, and ReportLab PDF + Markdown Save-As export work completely offline.
4. **Crash Recovery & Zero-Orphan Shutdown:**
   - Force-quit Kakapo VG (Activity Monitor / Task Manager) and confirm no `kakapo-vg-engine` process remains running.
   - Relaunch Kakapo VG and confirm library records, settings, and interrupted job recovery succeed cleanly with zero database corruption.
5. **Resource Budget Check (8 GB RAM Baseline):**
   - Run a Balanced-profile scan with SigLIP INT8 enabled and confirm memory stays comfortably within the 8 GB host budget.
