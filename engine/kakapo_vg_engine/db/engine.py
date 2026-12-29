"""SQLite engine initialization, Alembic migrations, and online backup utilities."""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command

_ENGINE_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_DIR = _ENGINE_ROOT / "alembic"


def resolve_alembic_dir() -> Path:
    """Resolve the Alembic migrations directory in both dev and PyInstaller frozen bundles."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(str(meipass)) / "alembic")
        exe_parent = Path(sys.executable).resolve().parent
        candidates.append(exe_parent / "alembic")
        candidates.append(exe_parent / "_internal" / "alembic")
    candidates.append(_ALEMBIC_DIR)

    for candidate in candidates:
        if (candidate / "env.py").is_file():
            return candidate
    raise FileNotFoundError(
        "Unable to locate Alembic migration directory (checked: "
        + ", ".join(str(c) for c in candidates)
        + ")."
    )


def _set_sqlite_pragmas(dbapi_connection: object, _connection_record: object) -> None:
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA synchronous = NORMAL")
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.close()


def create_sqlite_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        future=True,
        connect_args={"check_same_thread": False, "timeout": 15.0},
    )
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def run_migrations(db_path: Path) -> str:
    """Apply Alembic migrations up to head and return the current revision ID."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    alembic_dir = resolve_alembic_dir()
    alembic_cfg = AlembicConfig()
    alembic_cfg.set_main_option("script_location", str(alembic_dir))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(alembic_cfg, "head")

    engine = create_sqlite_engine(db_path)
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).fetchone()
            return str(row[0]) if row else "unknown"
    finally:
        engine.dispose()


def get_schema_revision(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).fetchone()
        return str(row[0]) if row else "unknown"


def backup_sqlite_database(db_path: Path, backup_dir: Path) -> tuple[Path, int, str]:
    """Create a crash-safe SQLite backup using the online backup API and verify integrity."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"kakapo_vg_backup_{timestamp}.db"

    source_conn = sqlite3.connect(str(db_path), timeout=15.0)
    dest_conn = sqlite3.connect(str(backup_path), timeout=15.0)
    try:
        source_conn.backup(dest_conn)
        dest_conn.commit()
        check_row = dest_conn.execute("PRAGMA integrity_check").fetchone()
        integrity = str(check_row[0]) if check_row else "unknown"
    finally:
        dest_conn.close()
        source_conn.close()

    size_bytes = backup_path.stat().st_size
    return backup_path, size_bytes, integrity
