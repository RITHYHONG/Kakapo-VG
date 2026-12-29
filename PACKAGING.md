# Kakapo VG — Packaging, LGPL Compliance & Code-Signing Guide

This document describes how **Kakapo VG `v1.0.0`** packages its Tauri 2 Rust desktop host, React 19 UI, PyInstaller `--onedir` Python 3.12 sidecar, and strictly **LGPLv2.1+-only** external media/audio CLI tools for **macOS Apple Silicon (`arm64`)** and **Windows (`x64`)**.

---

## 1. Packaged Resource Layout

Production builds merge [tauri.release.conf.json](src-tauri/tauri.release.conf.json) over [tauri.conf.json](src-tauri/tauri.conf.json), bundling staged assets under the Tauri application resource directory:

```text
<App Resources>/
├── sidecar/
│   └── kakapo-vg-engine/
│       ├── kakapo-vg-engine(.exe)     # PyInstaller --onedir entrypoint
│       └── _internal/
│           ├── alembic/               # Bundled Alembic migrations (resolved via sys._MEIPASS)
│           └── ...                    # Python 3.12 runtime, ONNX Runtime, OpenCV, USearch, ReportLab
├── bin/
│   ├── ffmpeg(.exe)                   # Strictly LGPLv2.1+ CLI (zero --enable-gpl / --enable-nonfree)
│   ├── ffprobe(.exe)                  # Strictly LGPLv2.1+ CLI
│   ├── fpcalc(.exe)                   # Chromaprint v1.6.2 (LGPLv2.1+ / MIT)
│   └── libav*.dylib / av*.dll         # Shared LGPL libraries (@loader_path on macOS, sibling DLLs on Windows)
└── licenses/
    ├── THIRD_PARTY_NOTICES.txt        # Displayed in Settings -> Engine & Backup -> About & Third-Party Notices
    ├── SBOM-cyclonedx.json            # CycloneDX 1.5 Software Bill of Materials
    ├── LICENSE-APACHE-2.0.txt         # Kakapo VG license
    ├── LICENSE-LGPL-2.1.txt           # Upstream LGPLv2.1 license text (copied from staged FFmpeg)
    ├── LGPL-2.1-COMPLIANCE.md         # Compliance & user-substitution summary
    └── LGPL_SOURCE_PROVENANCE.txt     # Exact upstream source URLs & SHA-256 digests
```

### Why PyInstaller `--onedir` (Not `--onefile`)
- Eliminates 100+ MB per-launch decompression into `/tmp` / `%TEMP%`.
- Prevents macOS Gatekeeper / Hardened Runtime notarization rejections triggered by self-extracting unsigned `.dylib`/`.so` caches.
- Enables deterministic inside-out recursive `codesign` of every nested Mach-O binary before signing the outer `.app` bundle.

---

## 2. Strict LGPLv2.1+ External Subprocess Isolation (ADR-006)

> **Never bundle Homebrew FFmpeg.** Homebrew builds include `--enable-gpl` (`libx264`/`libx265`) and link to `/opt/homebrew/opt/*`.

### macOS Apple Silicon (`arm64`)
`scripts/build_macos_lgpl_ffmpeg.sh` builds lean LGPLv2.1+ shared FFmpeg/FFprobe from the official source archive:
- **Source:** `https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz`
- **Pinned SHA-256:** `733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1`
- **Flags:** `--disable-gpl --disable-nonfree --disable-version3 --disable-autodetect --enable-shared --disable-static --enable-videotoolbox --enable-audiotoolbox --enable-zlib --enable-bzlib --enable-iconv`
- **Relocation:** Rewrites all dylib install names with `install_name_tool` to `@loader_path/<name>.dylib` so clean machines require zero Homebrew dependencies.
- **Chromaprint:** Downloads official `chromaprint-fpcalc-1.6.2-macos-arm64.tar.gz` (SHA-256 `f3bc56cb42d89a01237bb3f3629329e4ec75f7c1b0217acf6e9bf952ac47979b`).

### Windows (`x64`)
`scripts/stage_lgpl_binaries.py --os windows` stages:
- **FFmpeg:** BtbN `ffmpeg-n8.1-latest-win64-lgpl-shared-8.1.zip` verified against BtbN's `checksums.sha256` (or explicit `--ffmpeg-url` + `--ffmpeg-sha256` for pinned offline mirrors).
- **Chromaprint:** Official `chromaprint-fpcalc-1.6.2-windows-x86_64.zip` (SHA-256 `b74369726676670af3ab0eadff45f960cf969fdf4a87a971ba37eaf8d530e874`).

### Automated LGPL Compliance Gate
Every release build runs `python3 scripts/verify_lgpl_binaries.py`, which **hard-fails the build** if:
- Any `--enable-gpl`, `--enable-nonfree`, `--enable-libx264`, `--enable-libx265`, `--enable-libfdk-aac`, or `GPL` banner appears in `ffmpeg -version` / `ffprobe -version`.
- Any macOS binary/dylib links to `/opt/homebrew/`, `/usr/local/`, or `/opt/local/`.
- Any required Windows shared LGPL DLL (`avcodec-*.dll`, `avformat-*.dll`, `avutil-*.dll`, `swscale-*.dll`, `swresample-*.dll`) is missing.

### User Binary Substitution (LGPLv2.1 §6)
Users can override any bundled CLI tool at runtime without modifying the signed app bundle:
```bash
export KAKAPO_VG_FFMPEG_BIN=/path/to/custom/ffmpeg
export KAKAPO_VG_FFPROBE_BIN=/path/to/custom/ffprobe
export KAKAPO_VG_FPCALC_BIN=/path/to/custom/fpcalc
```

---

## 3. Local Packaging Commands

```bash
# 1. Build frontend production bundle
npm ci && npm run typecheck && npm test && npm run build

# 2. Freeze Python 3.12 sidecar (--onedir)
python3 scripts/build_sidecar.py

# 3. Stage & verify strictly LGPLv2.1+ FFmpeg, FFprobe, and Chromaprint
python3 scripts/stage_lgpl_binaries.py
python3 scripts/verify_lgpl_binaries.py

# 4. Generate CycloneDX 1.5 SBOM & consolidated THIRD_PARTY_NOTICES.txt
python3 scripts/generate_sbom_and_notices.py

# 5. Clean-machine & crash-recovery smoke test against the frozen sidecar
python3 scripts/smoke_test_bundle.py \
  --sidecar src-tauri/resources/sidecar/kakapo-vg-engine/kakapo-vg-engine \
  --bundled-bin-dir src-tauri/resources/bin \
  --require-lgpl

# 6. Build Tauri 2 desktop installers
# macOS arm64:
npx tauri build --config src-tauri/tauri.release.conf.json --bundles dmg,app
# Windows x64:
npx tauri build --config src-tauri/tauri.release.conf.json --bundles msi,nsis
```

---

## 4. Conditional Code-Signing & Notarization Secrets

`.github/workflows/release.yml` builds working unsigned / ad-hoc installers when signing secrets are absent and automatically enables full production signing when secrets are configured in **GitHub Repository Settings → Secrets and variables → Actions**:

| Secret Name | Platform | Purpose |
|---|---|---|
| `APPLE_CERTIFICATE` | macOS | Base64-encoded Developer ID Application `.p12` certificate |
| `APPLE_CERTIFICATE_PASSWORD` | macOS | Password protecting the `.p12` certificate |
| `APPLE_SIGNING_IDENTITY` | macOS | Signing identity string (e.g., `Developer ID Application: Name (TEAMID)`) |
| `APPLE_KEYCHAIN_PASSWORD` | macOS | Optional password for ephemeral CI signing keychain |
| `APPLE_API_KEY` | macOS | Base64-encoded App Store Connect API `.p8` key for `xcrun notarytool` |
| `APPLE_API_KEY_ID` | macOS | App Store Connect API Key ID |
| `APPLE_API_ISSUER` | macOS | App Store Connect API Issuer UUID |
| `WINDOWS_CERTIFICATE` | Windows | Base64-encoded Authenticode `.pfx` code-signing certificate |
| `WINDOWS_CERTIFICATE_PASSWORD` | Windows | Password protecting the `.pfx` certificate |

### macOS Hardened Runtime Entitlements
[src-tauri/entitlements.plist](src-tauri/entitlements.plist) grants the minimal entitlements required for embedded CPython + ONNX Runtime + CoreML execution:
- `com.apple.security.cs.allow-jit`
- `com.apple.security.cs.allow-unsigned-executable-memory`
- `com.apple.security.cs.disable-library-validation`

`scripts/codesign_macos.sh` recursively signs all nested `.dylib`, `.so`, and Mach-O executables inside `Contents/Resources/sidecar/` and `Contents/Resources/bin/` first, then signs `Kakapo VG.app`, verifies with `codesign --verify --deep --strict`, rebuilds the `.dmg`, and submits/staples via `xcrun notarytool` + `xcrun stapler`.

---

## 5. Orphan-Process & Crash-Recovery Protections

- **Windows:** `src-tauri/src/sidecar.rs` attaches every spawned sidecar to a Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`), guaranteeing immediate child termination if the desktop app is force-killed in Task Manager.
- **macOS & Windows:** `RunEvent::Exit` invokes authenticated `POST /v1/system/shutdown`, backed by a Python parent-PID watchdog thread and startup `recover_interrupted_jobs()` SQLite WAL recovery.
