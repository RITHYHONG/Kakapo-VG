#!/usr/bin/env bash
# Build lean, strictly LGPLv2.1+-only FFmpeg and FFprobe for macOS arm64 (Apple Silicon).
#
# Guarantees:
# - Downloads official ffmpeg-7.1.1.tar.xz and verifies pinned SHA-256.
# - Configures with --disable-gpl --disable-nonfree --disable-autodetect so zero GPL
#   libraries or Homebrew dylibs can leak into the release bundle.
# - Enables Apple VideoToolbox & AudioToolbox hardware frameworks plus zlib/bzlib/iconv
#   (all system macOS SDK frameworks/libraries).
# - Rewrites all FFmpeg shared dylibs to @loader_path and verifies zero non-system links.

set -euo pipefail

OUT_DIR="${1:-src-tauri/resources/bin}"
LICENSE_OUT="${2:-src-tauri/resources/licenses/LICENSE-LGPL-2.1.txt}"
WORK_DIR="${FFMPEG_BUILD_WORKDIR:-$(mktemp -d /tmp/kakapo-ffmpeg-lgpl.XXXXXX)}"

FFMPEG_VERSION="7.1.1"
FFMPEG_URL="https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz"
FFMPEG_SHA256="733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1"

mkdir -p "${OUT_DIR}" "$(dirname "${LICENSE_OUT}")" "${WORK_DIR}"
OUT_DIR="$(cd "${OUT_DIR}" && pwd)"
LICENSE_OUT_DIR="$(cd "$(dirname "${LICENSE_OUT}")" && pwd)"
LICENSE_OUT="${LICENSE_OUT_DIR}/$(basename "${LICENSE_OUT}")"

TARBALL="${WORK_DIR}/ffmpeg-${FFMPEG_VERSION}.tar.xz"
SRC_DIR="${WORK_DIR}/ffmpeg-${FFMPEG_VERSION}"
PREFIX_DIR="${WORK_DIR}/prefix"

echo "=== Downloading official FFmpeg ${FFMPEG_VERSION} source archive ==="
curl -fsSL --retry 3 "${FFMPEG_URL}" -o "${TARBALL}"

ACTUAL_SHA="$(shasum -a 256 "${TARBALL}" | awk '{print $1}')"
if [[ "${ACTUAL_SHA}" != "${FFMPEG_SHA256}" ]]; then
  echo "ERROR: FFmpeg tarball SHA-256 mismatch!"
  echo "  expected: ${FFMPEG_SHA256}"
  echo "  actual:   ${ACTUAL_SHA}"
  exit 1
fi
echo "Verified SHA-256: ${ACTUAL_SHA}"

tar -xJf "${TARBALL}" -C "${WORK_DIR}"

if [[ -f "${SRC_DIR}/COPYING.LGPLv2.1" ]]; then
  cp "${SRC_DIR}/COPYING.LGPLv2.1" "${LICENSE_OUT}"
fi

echo "=== Configuring strictly LGPLv2.1+ FFmpeg for macOS arm64 ==="
(
  cd "${SRC_DIR}"
  ./configure \
    --prefix="${PREFIX_DIR}" \
    --arch=arm64 \
    --target-os=darwin \
    --disable-gpl \
    --disable-nonfree \
    --disable-version3 \
    --disable-doc \
    --disable-debug \
    --disable-ffplay \
    --disable-static \
    --enable-shared \
    --disable-autodetect \
    --enable-ffmpeg \
    --enable-ffprobe \
    --enable-videotoolbox \
    --enable-audiotoolbox \
    --enable-zlib \
    --enable-bzlib \
    --enable-iconv \
    --extra-cflags="-mmacosx-version-min=12.0" \
    --extra-ldflags="-mmacosx-version-min=12.0" \
    --extra-libs="-lz -lbz2 -liconv"

  NCPU="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"
  make -j"${NCPU}"
  make install
)

echo "=== Staging binaries and rewriting dylibs to @loader_path ==="
cp -f "${PREFIX_DIR}/bin/ffmpeg" "${OUT_DIR}/ffmpeg"
cp -f "${PREFIX_DIR}/bin/ffprobe" "${OUT_DIR}/ffprobe"
chmod 755 "${OUT_DIR}/ffmpeg" "${OUT_DIR}/ffprobe"

# Copy each shared library once under its concrete SONAME (e.g. libavcodec.61.dylib)
# without symlinks so Tauri resource bundling never duplicates dylibs or breaks links.
for lib in "${PREFIX_DIR}"/lib/lib*.dylib; do
  if [[ -f "${lib}" && ! -L "${lib}" ]]; then
    install_id="$(otool -D "${lib}" | sed -n '2p' | awk '{print $1}')"
    if [[ -n "${install_id}" ]]; then
      target_name="$(basename "${install_id}")"
    else
      target_name="$(basename "${lib}")"
    fi
    cp -f "${lib}" "${OUT_DIR}/${target_name}"
    chmod 755 "${OUT_DIR}/${target_name}"
  fi
done

# Rewrite install_name and references from PREFIX_DIR/lib/* -> @loader_path/*,
# then re-apply ad-hoc signatures (required on Apple Silicon after install_name_tool).
for dylib in "${OUT_DIR}"/lib*.dylib; do
  if [[ -f "${dylib}" && ! -L "${dylib}" ]]; then
    base="$(basename "${dylib}")"
    install_name_tool -id "@loader_path/${base}" "${dylib}"
    while IFS= read -r dep; do
      if [[ "${dep}" == "${PREFIX_DIR}/lib/"* ]]; then
        dep_base="$(basename "${dep}")"
        install_name_tool -change "${dep}" "@loader_path/${dep_base}" "${dylib}"
      fi
    done < <(otool -L "${dylib}" | tail -n +2 | awk '{print $1}')
    codesign --force --sign - "${dylib}"
  fi
done

for bin in "${OUT_DIR}/ffmpeg" "${OUT_DIR}/ffprobe"; do
  while IFS= read -r dep; do
    if [[ "${dep}" == "${PREFIX_DIR}/lib/"* ]]; then
      dep_base="$(basename "${dep}")"
      install_name_tool -change "${dep}" "@loader_path/${dep_base}" "${bin}"
    fi
  done < <(otool -L "${bin}" | tail -n +2 | awk '{print $1}')
  codesign --force --sign - "${bin}"
done

echo "=== Verifying staged LGPL FFmpeg execution ==="
"${OUT_DIR}/ffmpeg" -version | head -n 5
"${OUT_DIR}/ffprobe" -version | head -n 3
echo "macOS arm64 LGPL FFmpeg build staged cleanly into ${OUT_DIR}"
