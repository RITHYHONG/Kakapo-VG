"""End-to-end subprocess lifecycle tests for the Kakapo VG Python sidecar."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

import httpx

from kakapo_vg_engine.security.auth import CORRELATION_ID_HEADER, REQUEST_ID_HEADER, TOKEN_HEADER


def _spawn_sidecar(data_dir: Path, token: str) -> tuple[subprocess.Popen[str], dict[str, object]]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "kakapo_vg_engine"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None
    bootstrap = json.dumps(
        {
            "auth_token": token,
            "data_dir": str(data_dir),
            "parent_pid": os.getpid(),
            "port": 0,
        }
    )
    proc.stdin.write(bootstrap)
    proc.stdin.close()

    ready_line = proc.stdout.readline().strip()
    if not ready_line:
        stderr_out = proc.stderr.read() if proc.stderr else ""
        raise AssertionError(f"Sidecar failed to emit ready handshake; stderr={stderr_out}")
    handshake = json.loads(ready_line)
    assert handshake["event"] == "ready"
    assert handshake["host"] == "127.0.0.1"
    assert int(handshake["port"]) > 0
    return proc, handshake


def test_sidecar_subprocess_auth_persistence_and_crash_recovery(
    tmp_path: Path, sample_media_dir: Path
) -> None:
    data_dir = tmp_path / "sidecar_data"
    token1 = secrets.token_hex(32)
    proc1, hs1 = _spawn_sidecar(data_dir, token1)
    base1 = f"http://127.0.0.1:{hs1['port']}"
    headers1 = {
        TOKEN_HEADER: token1,
        REQUEST_ID_HEADER: "e2e-req-1",
        CORRELATION_ID_HEADER: "e2e-corr-1",
    }

    try:
        with httpx.Client(timeout=15.0, trust_env=False) as client:
            # Unauthenticated request must fail with 401
            unauth = client.get(f"{base1}/v1/health")
            assert unauth.status_code == 401

            # Authenticated health check succeeds
            health = client.get(f"{base1}/v1/health", headers=headers1)
            assert health.status_code == 200
            assert health.json()["data"]["offline_mode"] is True

            # Import a real video and persist metadata
            imp = client.post(
                f"{base1}/v1/videos/import",
                headers=headers1,
                json={"source_path": str(sample_media_dir / "sample_av.mp4"), "role": "reference"},
            )
            assert imp.status_code == 200
            imported_video_id = imp.json()["data"]["video"]["id"]

            # Graceful shutdown via authenticated endpoint
            shut = client.post(f"{base1}/v1/system/shutdown", headers=headers1)
            assert shut.status_code == 200
            assert shut.json()["data"]["shutting_down"] is True

        exit_code = proc1.wait(timeout=10.0)
        assert exit_code == 0
    finally:
        if proc1.poll() is None:
            proc1.kill()

    # Restart fresh sidecar against same data_dir with a NEW ephemeral token
    token2 = secrets.token_hex(32)
    proc2, hs2 = _spawn_sidecar(data_dir, token2)
    base2 = f"http://127.0.0.1:{hs2['port']}"
    headers2 = {
        TOKEN_HEADER: token2,
        REQUEST_ID_HEADER: "e2e-req-2",
        CORRELATION_ID_HEADER: "e2e-corr-2",
    }
    try:
        with httpx.Client(timeout=15.0, trust_env=False) as client:
            # Old token from previous session must be rejected
            old_tok = client.get(f"{base2}/v1/videos", headers={TOKEN_HEADER: token1})
            assert old_tok.status_code == 401

            # Persisted video survives restart intact
            vid = client.get(f"{base2}/v1/videos/{imported_video_id}", headers=headers2)
            assert vid.status_code == 200
            assert vid.json()["data"]["id"] == imported_video_id

        # Abrupt crash simulation (SIGKILL on POSIX, TerminateProcess on Windows) + clean restart
        proc2.kill()
        proc2.wait(timeout=5.0)
    finally:
        if proc2.poll() is None:
            proc2.kill()

    token3 = secrets.token_hex(32)
    proc3, hs3 = _spawn_sidecar(data_dir, token3)
    base3 = f"http://127.0.0.1:{hs3['port']}"
    try:
        with httpx.Client(timeout=15.0, trust_env=False) as client:
            diag = client.get(
                f"{base3}/v1/diagnostics",
                headers={TOKEN_HEADER: token3},
            )
            assert diag.status_code == 200
            assert diag.json()["data"]["schema_revision"] == "0002_collection_audio_assets"
            client.post(f"{base3}/v1/system/shutdown", headers={TOKEN_HEADER: token3})
        assert proc3.wait(timeout=10.0) == 0
    finally:
        if proc3.poll() is None:
            proc3.kill()
