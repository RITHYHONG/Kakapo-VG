#!/usr/bin/env bash
# Recursive macOS Hardened Runtime code-signing and optional Apple Notarization for Kakapo VG.
#
# Conditional signing behavior:
# - If APPLE_SIGNING_IDENTITY is set:
#   1. Signs every nested Mach-O executable, .dylib, and .so inside Contents/Resources/sidecar
#      and Contents/Resources/bin FIRST (inside-out) with Hardened Runtime + entitlements.plist.
#   2. Signs the outer Kakapo VG.app bundle and verifies via `codesign --verify --deep --strict`.
#   3. Rebuilds/signs the .dmg and (when APPLE_API_KEY_PATH + APPLE_API_KEY_ID + APPLE_API_ISSUER
#      are set) submits to `xcrun notarytool submit --wait` and staples via `xcrun stapler`.
# - If APPLE_SIGNING_IDENTITY is unset:
#   Applies clean ad-hoc signing (`--sign -`) so unsigned CI/local dry-runs succeed reliably.

set -euo pipefail

APP_BUNDLE="${1:?Usage: codesign_macos.sh <path/to/Kakapo VG.app> [path/to/output.dmg]}"
DMG_PATH="${2:-}"
ENTITLEMENTS="${KAKAPO_ENTITLEMENTS:-src-tauri/entitlements.plist}"

if [[ ! -d "${APP_BUNDLE}" ]]; then
  echo "ERROR: App bundle not found: ${APP_BUNDLE}"
  exit 1
fi

SIGN_ID="${APPLE_SIGNING_IDENTITY:-}"

sign_macho_inside() {
  local root_dir="$1"
  local identity="$2"
  shift 2

  if [[ ! -d "${root_dir}" ]]; then
    return 0
  fi

  # Sign nested libraries (.dylib/.so) before executables (inside-out order)
  while IFS= read -r -d '' file; do
    if file -b "${file}" | grep -q "Mach-O"; then
      if [[ "$#" -gt 0 ]]; then
        codesign --force --sign "${identity}" "$@" "${file}"
      else
        codesign --force --sign "${identity}" "${file}"
      fi
    fi
  done < <(find "${root_dir}" -type f \( -name "*.dylib" -o -name "*.so" \) -print0)

  # Sign standalone Mach-O executables (sidecar binary, ffmpeg, ffprobe, fpcalc)
  while IFS= read -r -d '' file; do
    if file -b "${file}" | grep -q "Mach-O"; then
      if [[ "$#" -gt 0 ]]; then
        codesign --force --sign "${identity}" "$@" "${file}"
      else
        codesign --force --sign "${identity}" "${file}"
      fi
    fi
  done < <(find "${root_dir}" -type f ! -name "*.dylib" ! -name "*.so" -perm +111 -print0)
}

create_dmg() {
  local app_bundle="$1"
  local dmg_path="$2"
  local app_name
  app_name="$(basename "${app_bundle}")"
  local staging_dir
  staging_dir="$(mktemp -d /tmp/kakapo-dmg-staging.XXXXXX)"

  ditto "${app_bundle}" "${staging_dir}/${app_name}"
  ln -s /Applications "${staging_dir}/Applications"
  rm -f "${dmg_path}"
  if ! hdiutil create -volname "Kakapo VG" -srcfolder "${staging_dir}" -ov -format UDZO "${dmg_path}"; then
    rm -rf "${staging_dir}"
    return 1
  fi
  rm -rf "${staging_dir}"
  hdiutil verify "${dmg_path}"
}

if [[ -n "${SIGN_ID}" ]]; then
  echo "=== Signing macOS bundle with Developer ID: ${SIGN_ID} ==="
  sign_macho_inside "${APP_BUNDLE}/Contents/Resources/sidecar" "${SIGN_ID}" \
    --options runtime --timestamp --entitlements "${ENTITLEMENTS}"
  sign_macho_inside "${APP_BUNDLE}/Contents/Resources/bin" "${SIGN_ID}" \
    --options runtime --timestamp --entitlements "${ENTITLEMENTS}"

  codesign --force --sign "${SIGN_ID}" \
    --options runtime --timestamp \
    --entitlements "${ENTITLEMENTS}" \
    "${APP_BUNDLE}"

  echo "=== Verifying Hardened Runtime signature ==="
  codesign --verify --deep --strict --verbose=2 "${APP_BUNDLE}"

  if [[ -n "${DMG_PATH}" ]]; then
    echo "=== Rebuilding signed DMG: ${DMG_PATH} ==="
    create_dmg "${APP_BUNDLE}" "${DMG_PATH}"
    codesign --force --sign "${SIGN_ID}" --timestamp "${DMG_PATH}"

    if [[ -n "${APPLE_API_KEY_PATH:-}" && -n "${APPLE_API_KEY_ID:-}" && -n "${APPLE_API_ISSUER:-}" ]]; then
      echo "=== Submitting DMG for Apple Notarization ==="
      xcrun notarytool submit "${DMG_PATH}" \
        --key "${APPLE_API_KEY_PATH}" \
        --key-id "${APPLE_API_KEY_ID}" \
        --issuer "${APPLE_API_ISSUER}" \
        --wait
      xcrun stapler staple "${DMG_PATH}"
      xcrun stapler validate "${DMG_PATH}"
      echo "Apple Notarization & stapling succeeded."
    else
      echo "NOTICE: Signed with Developer ID, skipping Apple Notarization (APPLE_API_KEY_* not set)."
    fi
  fi
else
  echo "=== UNSIGNED_ADHOC_BUILD: APPLE_SIGNING_IDENTITY not set; applying ad-hoc signature ==="
  sign_macho_inside "${APP_BUNDLE}/Contents/Resources/sidecar" "-"
  sign_macho_inside "${APP_BUNDLE}/Contents/Resources/bin" "-"
  codesign --force --sign "-" "${APP_BUNDLE}"
  codesign --verify --deep --strict "${APP_BUNDLE}"

  if [[ -n "${DMG_PATH}" ]]; then
    echo "=== Creating ad-hoc DMG: ${DMG_PATH} ==="
    create_dmg "${APP_BUNDLE}" "${DMG_PATH}"
  fi
fi
