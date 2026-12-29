#!/usr/bin/env python3
"""Stage strictly LGPLv2.1+ FFmpeg, FFprobe, and Chromaprint (fpcalc) binaries for release.

Supports macOS Apple Silicon (arm64) and Windows (x64):
- macOS arm64: builds/copies LGPL-only FFmpeg 7.1.1 (VideoToolbox/AudioToolbox, zero GPL)
  and downloads SHA-256-pinned Chromaprint v1.6.2 macOS arm64 fpcalc.
- Windows x64: downloads BtbN LGPL-shared FFmpeg verified against official checksums.sha256
  (or explicit --ffmpeg-url/--ffmpeg-sha256) and SHA-256-pinned Chromaprint v1.6.2 Windows fpcalc.
- Writes LGPL_SOURCE_PROVENANCE.txt alongside LICENSE-LGPL-2.1.txt in resources/licenses/.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BIN_DIR = REPO_ROOT / "src-tauri" / "resources" / "bin"
DEFAULT_LICENSE_DIR = REPO_ROOT / "src-tauri" / "resources" / "licenses"

CHROMAPRINT_VERSION = "1.6.2"
CHROMAPRINT_SOURCE_URL = (
    f"https://github.com/acoustid/chromaprint/releases/download/v{CHROMAPRINT_VERSION}/"
    f"chromaprint-{CHROMAPRINT_VERSION}.tar.gz"
)
CHROMAPRINT_SOURCE_SHA256 = "d54ada62c16b2db396d3251ec54fc7a58909c163131a1cfcf7fa6407dbc14360"

CHROMAPRINT_ASSETS: dict[str, tuple[str, str]] = {
    "macos": (
        f"https://github.com/acoustid/chromaprint/releases/download/v{CHROMAPRINT_VERSION}/"
        f"chromaprint-fpcalc-{CHROMAPRINT_VERSION}-macos-arm64.tar.gz",
        "f3bc56cb42d89a01237bb3f3629329e4ec75f7c1b0217acf6e9bf952ac47979b",
    ),
    "windows": (
        f"https://github.com/acoustid/chromaprint/releases/download/v{CHROMAPRINT_VERSION}/"
        f"chromaprint-fpcalc-{CHROMAPRINT_VERSION}-windows-x86_64.zip",
        "b74369726676670af3ab0eadff45f960cf969fdf4a87a971ba37eaf8d530e874",
    ),
}

BTBN_RELEASE_BASE = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest"
BTBN_WIN_LGPL_ARCHIVE = "ffmpeg-n8.1-latest-win64-lgpl-shared-8.1.zip"
BTBN_CHECKSUMS_URL = f"{BTBN_RELEASE_BASE}/checksums.sha256"

MACOS_FFMPEG_SOURCE_URL = "https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz"
MACOS_FFMPEG_SOURCE_SHA256 = "733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def download_https(url: str, dest: Path) -> None:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS download URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "KakapoVG-ReleaseBuilder/1.0"})
    with urllib.request.urlopen(req, timeout=180) as resp, dest.open("wb") as out:  # noqa: S310
        shutil.copyfileobj(resp, out)


def resolve_btbn_sha256(archive_name: str, tmp_dir: Path) -> str:
    checksums_path = tmp_dir / "checksums.sha256"
    download_https(BTBN_CHECKSUMS_URL, checksums_path)
    for line in checksums_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == archive_name:
            digest = parts[0].lower()
            if len(digest) == 64:
                return digest
    raise RuntimeError(f"Could not find SHA-256 entry for {archive_name} in {BTBN_CHECKSUMS_URL}")


def stage_chromaprint(target_os: str, bin_dir: Path, tmp_dir: Path) -> tuple[str, str]:
    url, expected_sha = CHROMAPRINT_ASSETS[target_os]
    archive_path = tmp_dir / Path(url).name
    print(f"Downloading Chromaprint {CHROMAPRINT_VERSION} for {target_os}...", flush=True)
    download_https(url, archive_path)
    actual_sha = sha256_file(archive_path)
    if actual_sha != expected_sha:
        raise RuntimeError(
            f"Chromaprint SHA-256 mismatch: expected {expected_sha}, got {actual_sha}"
        )

    extract_dir = tmp_dir / "chromaprint_extract"
    extract_dir.mkdir(parents=True, exist_ok=True)
    exe_name = "fpcalc.exe" if target_os == "windows" else "fpcalc"

    if target_os == "windows":
        with zipfile.ZipFile(archive_path) as zf:
            zf.extractall(extract_dir)
    else:
        with tarfile.open(archive_path, "r:gz") as tf:
            tf.extractall(extract_dir, filter="data")

    found = list(extract_dir.rglob(exe_name))
    if not found:
        raise FileNotFoundError(f"Expected {exe_name} inside {archive_path}")

    dest = bin_dir / exe_name
    shutil.copy2(found[0], dest)
    if target_os != "windows":
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"Staged {dest} (verified SHA-256 {actual_sha[:12]}...)", flush=True)
    return url, actual_sha


def stage_windows_ffmpeg(
    bin_dir: Path,
    license_dir: Path,
    tmp_dir: Path,
    *,
    ffmpeg_url: str | None = None,
    ffmpeg_sha256: str | None = None,
) -> tuple[str, str]:
    url = ffmpeg_url or f"{BTBN_RELEASE_BASE}/{BTBN_WIN_LGPL_ARCHIVE}"
    expected_sha = (ffmpeg_sha256 or "").lower().strip()
    if not expected_sha:
        expected_sha = resolve_btbn_sha256(Path(url).name, tmp_dir)

    archive_path = tmp_dir / Path(url).name
    print(f"Downloading Windows LGPL FFmpeg from {url}...", flush=True)
    download_https(url, archive_path)
    actual_sha = sha256_file(archive_path)
    if actual_sha != expected_sha:
        raise RuntimeError(
            f"Windows LGPL FFmpeg SHA-256 mismatch: expected {expected_sha}, got {actual_sha}"
        )

    extract_dir = tmp_dir / "ffmpeg_win_extract"
    with zipfile.ZipFile(archive_path) as zf:
        zf.extractall(extract_dir)

    ffmpeg_matches = list(extract_dir.rglob("ffmpeg.exe"))
    if not ffmpeg_matches:
        raise FileNotFoundError("ffmpeg.exe not found inside Windows LGPL FFmpeg archive")
    src_bin_dir = ffmpeg_matches[0].parent

    for item in src_bin_dir.iterdir():
        if item.is_file() and item.suffix.lower() in {".exe", ".dll"}:
            if item.name.lower() == "ffplay.exe":
                continue
            shutil.copy2(item, bin_dir / item.name)

    for lic_name in ("LICENSE.txt", "COPYING.LGPLv2.1"):
        found_lic = list(extract_dir.rglob(lic_name))
        if found_lic:
            shutil.copy2(found_lic[0], license_dir / "LICENSE-LGPL-2.1.txt")
            break

    print(f"Staged Windows LGPL FFmpeg/FFprobe + DLLs into {bin_dir}", flush=True)
    return url, actual_sha


def stage_macos_ffmpeg(
    bin_dir: Path,
    license_dir: Path,
    *,
    prebuilt_dir: Path | None = None,
) -> tuple[str, str]:
    if prebuilt_dir is not None:
        if not prebuilt_dir.is_dir():
            raise FileNotFoundError(f"Prebuilt FFmpeg directory does not exist: {prebuilt_dir}")
        for item in prebuilt_dir.iterdir():
            dest = bin_dir / item.name
            if item.is_symlink():
                dest.unlink(missing_ok=True)
                dest.symlink_to(item.readlink())
            elif item.is_file():
                shutil.copy2(item, dest)
        print(f"Copied prebuilt macOS LGPL FFmpeg binaries from {prebuilt_dir}", flush=True)
        return MACOS_FFMPEG_SOURCE_URL, MACOS_FFMPEG_SOURCE_SHA256

    build_script = REPO_ROOT / "scripts" / "build_macos_lgpl_ffmpeg.sh"
    subprocess.run(  # noqa: S603
        ["/usr/bin/env", "bash", str(build_script), str(bin_dir), str(license_dir / "LICENSE-LGPL-2.1.txt")],
        cwd=REPO_ROOT,
        check=True,
    )
    return MACOS_FFMPEG_SOURCE_URL, MACOS_FFMPEG_SOURCE_SHA256


def write_provenance(
    license_dir: Path,
    *,
    target_os: str,
    ffmpeg_url: str,
    ffmpeg_sha256: str,
    fpcalc_url: str,
    fpcalc_sha256: str,
) -> Path:
    license_dir.mkdir(parents=True, exist_ok=True)
    provenance_path = license_dir / "LGPL_SOURCE_PROVENANCE.txt"
    lines = [
        "Kakapo VG — Bundled LGPLv2.1+ External Binary Provenance",
        f"Generated UTC: {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"Target Platform: {target_os}",
        "",
        "1. FFmpeg & FFprobe (LGPLv2.1+, built without --enable-gpl and without --enable-nonfree)",
        f"   Archive / Source URL: {ffmpeg_url}",
        f"   SHA-256: {ffmpeg_sha256}",
        f"   Official Source Mirror: {MACOS_FFMPEG_SOURCE_URL}",
        "",
        f"2. Chromaprint fpcalc v{CHROMAPRINT_VERSION} (LGPLv2.1+ / MIT)",
        f"   Binary Archive URL: {fpcalc_url}",
        f"   Binary Archive SHA-256: {fpcalc_sha256}",
        f"   Source Archive URL: {CHROMAPRINT_SOURCE_URL}",
        f"   Source Archive SHA-256: {CHROMAPRINT_SOURCE_SHA256}",
        "",
        "User Substitution (LGPLv2.1 §6):",
        "   Set KAKAPO_VG_FFMPEG_BIN, KAKAPO_VG_FFPROBE_BIN, or KAKAPO_VG_FPCALC_BIN",
        "   to override any bundled CLI binary with a user-compiled compatible binary.",
        "",
    ]
    provenance_path.write_text("\n".join(lines), encoding="utf-8")
    return provenance_path


def main() -> int:
    detected = "windows" if platform.system().lower().startswith("win") else "macos"
    parser = argparse.ArgumentParser(description="Stage LGPL-only FFmpeg/FFprobe and Chromaprint binaries.")
    parser.add_argument("--os", dest="target_os", choices=["macos", "windows"], default=detected)
    parser.add_argument("--bin-dir", type=Path, default=DEFAULT_BIN_DIR)
    parser.add_argument("--license-dir", type=Path, default=DEFAULT_LICENSE_DIR)
    parser.add_argument("--prebuilt-ffmpeg-dir", type=Path, default=None)
    parser.add_argument("--ffmpeg-url", type=str, default=None)
    parser.add_argument("--ffmpeg-sha256", type=str, default=None)
    args = parser.parse_args()

    bin_dir = args.bin_dir.resolve()
    license_dir = args.license_dir.resolve()
    bin_dir.mkdir(parents=True, exist_ok=True)
    license_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="kakapo-lgpl-stage-") as tmp:
        tmp_dir = Path(tmp)
        if args.target_os == "windows":
            ff_url, ff_sha = stage_windows_ffmpeg(
                bin_dir,
                license_dir,
                tmp_dir,
                ffmpeg_url=args.ffmpeg_url,
                ffmpeg_sha256=args.ffmpeg_sha256,
            )
        else:
            ff_url, ff_sha = stage_macos_ffmpeg(
                bin_dir,
                license_dir,
                prebuilt_dir=args.prebuilt_ffmpeg_dir,
            )

        fp_url, fp_sha = stage_chromaprint(args.target_os, bin_dir, tmp_dir)

    prov = write_provenance(
        license_dir,
        target_os=args.target_os,
        ffmpeg_url=ff_url,
        ffmpeg_sha256=ff_sha,
        fpcalc_url=fp_url,
        fpcalc_sha256=fp_sha,
    )
    print(f"Wrote LGPL source provenance: {prov}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
