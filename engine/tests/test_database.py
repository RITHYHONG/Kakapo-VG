"""SQLite schema, Alembic migration, FK integrity, settings, and online backup tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from kakapo_vg_engine.api.app import EngineRuntime
from kakapo_vg_engine.db.engine import backup_sqlite_database
from kakapo_vg_engine.db.models import VideoMetadata

EXPECTED_TABLES = {
    "videos",
    "video_assets",
    "video_metadata",
    "scan_jobs",
    "scan_job_events",
    "scenes",
    "extracted_frames",
    "frame_fingerprints",
    "frame_embeddings",
    "audio_assets",
    "audio_fingerprints",
    "reference_collections",
    "collection_videos",
    "matches",
    "match_segments",
    "match_evidence",
    "source_candidates",
    "reports",
    "model_registry",
    "model_versions",
    "application_settings",
    "index_versions",
}


def test_all_22_tables_created_by_alembic(engine_runtime: EngineRuntime) -> None:
    inspector = inspect(engine_runtime.db_engine)
    actual_tables = set(inspector.get_table_names())
    missing = EXPECTED_TABLES - actual_tables
    assert not missing, f"Missing required SQLite tables: {missing}"
    assert "collection_audio_assets" in actual_tables
    assert engine_runtime.schema_revision == "0002_collection_audio_assets"


def test_sqlite_pragmas_and_foreign_key_enforcement(engine_runtime: EngineRuntime) -> None:
    with engine_runtime.db_engine.connect() as conn:
        fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar()
        journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar()
        assert fk_enabled == 1
        assert str(journal_mode).lower() == "wal"

    with engine_runtime.session_factory() as session:
        orphan = VideoMetadata(
            video_id="non-existent-video-id",
            stream_count=1,
            video_stream_count=1,
            audio_stream_count=0,
            has_audio=0,
            extracted_at="2026-12-28T00:00:00Z",
        )
        session.add(orphan)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_settings_seed_and_persistence(
    api_client: TestClient, auth_headers: dict[str, str]
) -> None:
    resp = api_client.get("/v1/settings", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["settings"]["processing.profile"] == "balanced"
    assert data["settings"]["privacy.online_discovery_enabled"] is False
    assert data["settings"]["privacy.telemetry_enabled"] is False

    upd = api_client.put(
        "/v1/settings",
        headers=auth_headers,
        json={"updates": {"processing.profile": "eco", "ui.theme": "light"}},
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["settings"]["processing.profile"] == "eco"
    assert upd.json()["data"]["settings"]["ui.theme"] == "light"

    bad = api_client.put(
        "/v1/settings",
        headers=auth_headers,
        json={"updates": {"unknown.key": True}},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_SETTING"


def test_online_database_backup_passes_integrity_check(
    engine_runtime: EngineRuntime, api_client: TestClient, auth_headers: dict[str, str]
) -> None:
    backup_path, size_bytes, integrity = backup_sqlite_database(
        engine_runtime.config.db_path, engine_runtime.config.backup_dir
    )
    assert backup_path.exists()
    assert size_bytes > 0
    assert integrity == "ok"

    conn = sqlite3.connect(str(backup_path))
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert EXPECTED_TABLES.issubset(tables)
    finally:
        conn.close()

    resp = api_client.post("/v1/database/backup", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["integrity_check"] == "ok"
    assert Path(resp.json()["data"]["backup_path"]).exists()
