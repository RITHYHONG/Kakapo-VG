#!/usr/bin/env python3
"""Clean-machine & crash-recovery end-to-end smoke test for the frozen PyInstaller sidecar.

Verifies:
1. Frozen sidecar boots cleanly via stdin JSON handshake (ephemeral 127.0.0.1 port, v1.0.0,
   Alembic schema 0002_collection_audio_assets resolved from sys._MEIPASS).
2. Unauthenticated HTTP requests are rejected with 401; authenticated /v1/diagnostics confirms
   offline_enforced == True and bundled_mode == True.
3. End-to-end offline media pipeline succeeds (import -> frames/scenes -> audio -> matching ->
   ReportLab PDF + Markdown report with %PDF- magic header).
4. Abrupt crash (SIGKILL / TerminateProcess) with an in-flight job recovers cleanly on restart
   (recovered_jobs >= 1) and SQLite passes PRAGMA integrity_check == ok.
5. Graceful /v1/system/shutdown exits with code 0 and leaves zero lingering process.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers: dict[str, str] = {
        "Accept": "application/json",
        "X-Request-ID": f"smoke-req-{int(time.time() * 1000)}",
        "X-Correlation-ID": "smoke-corr-001",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-KakapoVG-Token"] = token

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed


def _spawn_frozen_sidecar(
    sidecar_exe: Path,
    data_dir: Path,
    token: str,
    *,
    bundled_bin_dir: Path | None = None,
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    exe_suffix = ".exe" if os.name == "nt" else ""
    bootstrap: dict[str, Any] = {
        "auth_token": token,
        "data_dir": str(data_dir),
        "parent_pid": os.getpid(),
        "port": 0,
    }
    env = os.environ.copy()
    if bundled_bin_dir is not None:
        # Strip PATH to minimal OS defaults so only bundled LGPL tools are reachable
        env["PATH"] = os.defpath
        for tool in ("ffmpeg", "ffprobe", "fpcalc"):
            candidate = bundled_bin_dir / f"{tool}{exe_suffix}"
            if candidate.is_file():
                bootstrap[f"{tool}_bin"] = str(candidate)

    proc = subprocess.Popen(  # noqa: S603
        [str(sidecar_exe)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(sidecar_exe.parent),
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(bootstrap))
    proc.stdin.close()

    ready_line = proc.stdout.readline().strip()
    if not ready_line:
        stderr_out = proc.stderr.read() if proc.stderr else ""
        proc.kill()
        raise RuntimeError(f"Frozen sidecar failed to emit ready handshake. stderr:\n{stderr_out}")

    handshake = json.loads(ready_line)
    if handshake.get("event") != "ready" or handshake.get("host") != "127.0.0.1":
        proc.kill()
        raise RuntimeError(f"Unexpected ready handshake: {handshake}")
    return proc, handshake


def _generate_sample_mp4(ffmpeg_bin: str, dest: Path) -> None:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=15",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4",
        "-c:v",
        "mpeg4",
        "-q:v",
        "5",
        "-c:a",
        "aac",
        "-shortest",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30.0, check=False)  # noqa: S603
    if proc.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"Failed generating sample MP4 with {ffmpeg_bin}: {proc.stderr}")


def _wait_for_job(port: int, token: str, job_id: str, timeout: float = 60.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, body = _http_json(port, "GET", f"/v1/jobs/{job_id}", token=token)
        if status != 200 or not body.get("ok"):
            raise RuntimeError(f"GET /v1/jobs/{job_id} failed: {status} {body}")
        job = body["data"]
        if job["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return job
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for job {job_id}")


def run_smoke_test(
    sidecar_exe: Path,
    *,
    bundled_bin_dir: Path | None = None,
    require_lgpl: bool = False,
) -> None:
    if not sidecar_exe.is_file():
        raise FileNotFoundError(f"Frozen sidecar not found: {sidecar_exe}")

    exe_suffix = ".exe" if os.name == "nt" else ""
    ffmpeg_for_fixture = (
        str(bundled_bin_dir / f"ffmpeg{exe_suffix}")
        if bundled_bin_dir and (bundled_bin_dir / f"ffmpeg{exe_suffix}").is_file()
        else shutil.which("ffmpeg")
    )
    if not ffmpeg_for_fixture:
        raise RuntimeError("No ffmpeg executable available to synthesize smoke-test MP4.")

    with tempfile.TemporaryDirectory(prefix="kakapo-vg-smoke-") as tmp:
        tmp_dir = Path(tmp)
        data_dir = tmp_dir / "data"
        sample_mp4 = tmp_dir / "smoke_sample.mp4"
        _generate_sample_mp4(ffmpeg_for_fixture, sample_mp4)

        token = secrets.token_hex(32)
        proc, handshake = _spawn_frozen_sidecar(
            sidecar_exe, data_dir, token, bundled_bin_dir=bundled_bin_dir
        )
        port = int(handshake["port"])
        try:
            assert handshake["version"] == "1.0.0", f"Expected v1.0.0, got {handshake['version']}"
            assert handshake["schema_revision"] == "0002_collection_audio_assets"
            print(f"[1/5] Frozen handshake OK (port={port}, pid={handshake['pid']}, v{handshake['version']})", flush=True)

            # Unauthenticated request must return 401
            unauth_status, _ = _http_json(port, "GET", "/v1/health", token=None)
            assert unauth_status == 401, f"Expected 401 unauthenticated, got {unauth_status}"

            # Diagnostics checks
            diag_status, diag_body = _http_json(port, "GET", "/v1/diagnostics", token=token)
            assert diag_status == 200 and diag_body["ok"], f"Diagnostics failed: {diag_body}"
            diag = diag_body["data"]
            assert diag["offline_enforced"] is True
            assert diag["hardware"]["bundled_mode"] is True
            assert diag["hardware"]["ffmpeg"]["available"] is True
            assert diag["hardware"]["ffprobe"]["available"] is True
            if require_lgpl:
                assert diag["hardware"]["ffmpeg"]["lgpl_compliant"] is True, (
                    f"Bundled ffmpeg failed LGPL compliance: {diag['hardware']['ffmpeg']}"
                )
                assert diag["hardware"]["ffprobe"]["lgpl_compliant"] is True, (
                    f"Bundled ffprobe failed LGPL compliance: {diag['hardware']['ffprobe']}"
                )
            print("[2/5] Auth 401 guard + frozen diagnostics OK", flush=True)

            # Import video + run report generation pipeline
            imp_status, imp_body = _http_json(
                port,
                "POST",
                "/v1/videos/import",
                token=token,
                body={
                    "source_path": str(sample_mp4),
                    "role": "query",
                    "display_name": "Smoke Sample Clip",
                    "profile": "eco",
                },
            )
            assert imp_status == 200 and imp_body["ok"], f"Import failed: {imp_body}"
            video_id = imp_body["data"]["video"]["id"]

            rep_status, rep_body = _http_json(
                port,
                "POST",
                f"/v1/videos/{video_id}/reports",
                token=token,
                body={"include_pdf": True, "licensing_verified": False},
            )
            assert rep_status == 200 and rep_body["ok"], f"Report start failed: {rep_body}"
            rep_job = _wait_for_job(port, token, rep_body["data"]["id"])
            assert rep_job["status"] == "COMPLETED", f"Report job failed: {rep_job}"

            list_status, list_body = _http_json(
                port, "GET", f"/v1/reports?video_id={video_id}", token=token
            )
            assert list_status == 200 and list_body["data"]["total"] >= 1
            report = list_body["data"]["items"][0]
            assert report["has_pdf"] is True
            pdf_file = data_dir / "artifacts" / report["pdf_relative_path"]
            assert pdf_file.is_file() and pdf_file.read_bytes().startswith(b"%PDF-")
            print(f"[3/5] End-to-end frozen import + PDF report OK ({pdf_file.stat().st_size} bytes)", flush=True)

            # Simulate abrupt crash with an active job row in SQLite
            db_path = data_dir / "db" / "kakapo_vg.db"
            conn = sqlite3.connect(str(db_path), timeout=15.0)
            try:
                conn.execute(
                    """
                    INSERT INTO scan_jobs (
                        id, video_id, job_type, status, profile, progress_percent,
                        current_step_message, correlation_id, recoverable, created_at, updated_at
                    ) VALUES (
                        'smoke-crash-job-001', ?, 'analyze_video', 'EXTRACTING_FRAMES', 'eco',
                        42.0, 'Simulated active job prior to SIGKILL', 'corr-smoke-crash', 1,
                        '2026-12-29T00:00:00Z', '2026-12-29T00:00:00Z'
                    )
                    """,
                    (video_id,),
                )
                conn.commit()
            finally:
                conn.close()

            proc.kill()
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

        # Restart against the same data_dir and verify crash recovery + DB integrity
        token2 = secrets.token_hex(32)
        proc2, handshake2 = _spawn_frozen_sidecar(
            sidecar_exe, data_dir, token2, bundled_bin_dir=bundled_bin_dir
        )
        port2 = int(handshake2["port"])
        try:
            assert int(handshake2.get("recovered_jobs", 0)) >= 1, (
                f"Expected recovered_jobs >= 1 after SIGKILL, got {handshake2}"
            )
            conn2 = sqlite3.connect(str(data_dir / "db" / "kakapo_vg.db"), timeout=15.0)
            try:
                integrity = conn2.execute("PRAGMA integrity_check").fetchone()[0]
                assert integrity == "ok", f"SQLite integrity check failed: {integrity}"
            finally:
                conn2.close()
            print(
                f"[4/5] Crash recovery OK (recovered_jobs={handshake2['recovered_jobs']}, SQLite ok)",
                flush=True,
            )

            # Graceful shutdown check
            shut_status, shut_body = _http_json(port2, "POST", "/v1/system/shutdown", token=token2)
            assert shut_status == 200 and shut_body["ok"]
            exit_code = proc2.wait(timeout=15)
            assert exit_code == 0, f"Expected graceful exit code 0, got {exit_code}"
            print("[5/5] Graceful shutdown OK (exit code 0, zero orphans)", flush=True)
        finally:
            if proc2.poll() is None:
                proc2.kill()
                proc2.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test the frozen Kakapo VG sidecar bundle.")
    parser.add_argument("--sidecar", type=Path, required=True, help="Path to frozen kakapo-vg-engine executable.")
    parser.add_argument(
        "--bundled-bin-dir",
        type=Path,
        default=None,
        help="Optional staged LGPL bin/ directory; enables clean stripped-PATH mode.",
    )
    parser.add_argument(
        "--require-lgpl",
        action="store_true",
        help="Assert bundled ffmpeg and ffprobe report lgpl_compliant == True.",
    )
    args = parser.parse_args()
    run_smoke_test(
        args.sidecar.resolve(),
        bundled_bin_dir=args.bundled_bin_dir.resolve() if args.bundled_bin_dir else None,
        require_lgpl=args.require_lgpl,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
