# Kakapo VG — LGPL v2.1+ External Subprocess Compliance Notice

Kakapo VG itself is licensed under the **Apache License 2.0** (`LICENSE`).

Release installers bundle external command-line tools licensed under the **GNU Lesser General Public License v2.1 or later (LGPLv2.1+)**:

1. **FFmpeg & FFprobe** (compiled strictly without `--enable-gpl` and without `--enable-nonfree`)
   - Official macOS release source archive: `https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz`
   - Pinned SHA-256: `733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1`
   - Windows x64 LGPL shared builds: `https://github.com/BtbN/FFmpeg-Builds/releases` (`win64-lgpl-shared`, verified via `checksums.sha256` and `scripts/verify_lgpl_binaries.py`)
   - Canonical license text: `https://www.gnu.org/licenses/old-licenses/lgpl-2.1.txt` (bundled alongside release binaries as `LICENSE-LGPL-2.1.txt` from the upstream archive)

2. **Chromaprint (`fpcalc` v1.6.2)**
   - Official source archive: `https://github.com/acoustid/chromaprint/releases/download/v1.6.2/chromaprint-1.6.2.tar.gz`
   - Pinned SHA-256: `d54ada62c16b2db396d3251ec54fc7a58909c163131a1cfcf7fa6407dbc14360`
   - macOS arm64 binary archive SHA-256: `f3bc56cb42d89a01237bb3f3629329e4ec75f7c1b0217acf6e9bf952ac47979b`
   - Windows x86_64 binary archive SHA-256: `b74369726676670af3ab0eadff45f960cf969fdf4a87a971ba37eaf8d530e874`

## Subprocess Isolation & User Binary Substitution

Kakapo VG invokes `ffmpeg`, `ffprobe`, and `fpcalc` exclusively as separate OS processes (`shell=False`) and does not statically or dynamically link them into the Rust host or Python engine.

Users may substitute their own compatible builds at any time without modifying the signed application bundle by setting environment variables before launch:

- `KAKAPO_VG_FFMPEG_BIN=/path/to/ffmpeg`
- `KAKAPO_VG_FFPROBE_BIN=/path/to/ffprobe`
- `KAKAPO_VG_FPCALC_BIN=/path/to/fpcalc`
