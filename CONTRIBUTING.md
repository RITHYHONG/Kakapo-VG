# Contributing to Kakapo VG

Thank you for your interest in contributing to **Kakapo VG**! Kakapo VG is a local-first, offline-first desktop application for video similarity and copyright risk investigation built with **Tauri 2 (Rust)**, **React + TypeScript**, and a managed **Python 3.12** processing sidecar.

---

## Core Project Principles

Before opening a pull request, please keep these non-negotiable rules in mind:

1. **Local-First & Privacy-First:** Never add automatic video uploads, hidden network calls, or default-on telemetry. Any optional online discovery feature (M9) must remain strictly opt-in and disabled by default.
2. **Honest Evidence, Zero Mocked Scores:** Never fabricate copyright risk percentages, fake matches, or claim a video is "100% copyright-free."
3. **Strict License Hygiene:** Kakapo VG is Apache-2.0 licensed. Never bundle GPL-compiled FFmpeg/Chromaprint binaries or non-commercial model weights (see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) and [DECISIONS.md](DECISIONS.md)).
4. **Milestone Discipline:** Follow the sequential roadmap in [ROADMAP.md](ROADMAP.md) and verify every change against real automated tests.

---

## Development Setup

### Prerequisites
- **Node.js** `22.x` & **npm** `10+`
- **Python** `3.11` or `3.12` via **uv** (`https://docs.astral.sh/uv/`)
- **Rust** stable toolchain (`rustc`, `cargo`, `clippy`)
- **FFmpeg & FFprobe** available on `PATH`

### Bootstrap Locally
```bash
# 1. Install frontend dependencies
npm install

# 2. Create Python 3.12 engine environment
cd engine && uv sync --python 3.12 --extra dev && cd ..

# 3. Run the full 3-stack verification suite
./scripts/verify_m1.sh

# 4. Launch the desktop app in dev mode
npm run tauri dev
```

---

## Verification Checklist Before Submitting a PR

Every pull request must pass all three stacks cleanly:

- **Python Engine:** `cd engine && uv run ruff check kakapo_vg_engine tests && uv run mypy kakapo_vg_engine && uv run pytest -v`
- **Frontend UI:** `npm run typecheck && npm test && npm run build`
- **Rust / Tauri Host:** `cd src-tauri && cargo clippy --all-targets -- -D warnings && cargo test`

Update [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md), [TEST_REPORT.md](TEST_REPORT.md), and relevant architecture docs whenever behavior or schema changes.

---

## Pull Request Process

1. Fork the repository and create a descriptive branch from `main` (e.g., `feat/m2-thumbnail-extraction` or `fix/windows-path-handling`).
2. Keep PRs focused, well-typed, and accompanied by unit/integration tests.
3. Fill out the pull request template, including observed verification results.
4. All contributions are licensed under the [Apache License 2.0](LICENSE).
