#!/usr/bin/env bash
set -euo pipefail

echo "=== 1. Python Engine: Lint, Strict Typing & Tests ==="
(
  cd engine
  uv run ruff check kakapo_vg_engine tests
  uv run mypy kakapo_vg_engine
  uv run pytest -v
)

echo "=== 2. Frontend: TypeScript, Vitest & Production Build ==="
npm run typecheck
npm test
npm run build

echo "=== 3. Rust / Tauri Host: cargo clippy & cargo test ==="
if command -v cargo >/dev/null 2>&1; then
  (
    cd src-tauri
    cargo clippy --all-targets -- -D warnings
    cargo test
  )
else
  echo "SKIPPED: cargo / rustc is not installed on PATH. Install Rust via rustup to verify src-tauri."
  exit 2
fi
