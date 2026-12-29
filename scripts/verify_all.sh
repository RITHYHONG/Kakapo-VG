#!/usr/bin/env bash
# Unified M1–M10 cross-stack verification script for Kakapo VG.
set -euo pipefail

echo "=== 1. Python Engine: Lint, Strict Typing & Full Pytest Suite ==="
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
(
  cd src-tauri
  cargo clippy --all-targets -- -D warnings
  CARGO_INCREMENTAL=0 cargo test -- --nocapture
)

echo "=== 4. SBOM & Third-Party Notices Generation Check ==="
uv run --project engine python scripts/generate_sbom_and_notices.py --output-dir src-tauri/resources/licenses

echo "=== All cross-stack verification gates PASSED ==="
