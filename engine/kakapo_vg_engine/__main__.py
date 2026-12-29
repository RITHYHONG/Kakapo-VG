"""Managed sidecar entry point for Kakapo VG local processing engine.

Bootstrap protocol:
1. Parent host (Tauri Rust) writes a single JSON object to stdin and closes stdin:
   {"auth_token": "<64-char-hex>", "data_dir": "/abs/path", "parent_pid": 1234, "port": 0}
2. Sidecar binds strictly to 127.0.0.1:<port>, runs Alembic migrations & crash recovery,
   and emits one JSON handshake line to stdout:
   {"event": "ready", "host": "127.0.0.1", "port": 54321, "pid": 5678, "version": "1.0.0"}
3. Sidecar serves authenticated requests until POST /v1/system/shutdown, SIGTERM, or parent exit.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil
import uvicorn

from kakapo_vg_engine import __version__
from kakapo_vg_engine.api.app import create_engine_app
from kakapo_vg_engine.config import EngineConfig, resolve_tool_binary


def _read_bootstrap_payload() -> dict[str, Any]:
    raw = sys.stdin.read().strip()
    if not raw:
        raise RuntimeError("Missing JSON bootstrap payload on stdin.")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise RuntimeError("Bootstrap payload must be a JSON object.")
    return payload


def _start_parent_watchdog(parent_pid: int, trigger_shutdown: Any) -> None:
    def _watch() -> None:
        while True:
            time.sleep(1.5)
            if not psutil.pid_exists(parent_pid):
                trigger_shutdown()
                return

    thread = threading.Thread(target=_watch, name="kakapo-vg-parent-watchdog", daemon=True)
    thread.start()


def main() -> int:
    try:
        payload = _read_bootstrap_payload()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"kakapo-vg-engine bootstrap error: {exc}\n")
        sys.stderr.flush()
        return 2

    auth_token = str(payload.get("auth_token") or "")
    if len(auth_token) < 32:
        sys.stderr.write("kakapo-vg-engine error: auth_token must be at least 32 characters.\n")
        sys.stderr.flush()
        return 2

    data_dir_raw = payload.get("data_dir")
    if not data_dir_raw:
        sys.stderr.write("kakapo-vg-engine error: data_dir is required.\n")
        sys.stderr.flush()
        return 2

    requested_port = int(payload.get("port", 0))
    parent_pid_raw = payload.get("parent_pid")
    parent_pid = int(parent_pid_raw) if parent_pid_raw is not None else None

    # Pre-bind strictly on IPv4 loopback so we know the exact ephemeral port before serving.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", requested_port))
    sock.listen(128)
    bound_port = int(sock.getsockname()[1])

    ffmpeg_resolved, _ = resolve_tool_binary("ffmpeg", payload.get("ffmpeg_bin"))
    ffprobe_resolved, _ = resolve_tool_binary("ffprobe", payload.get("ffprobe_bin"))
    fpcalc_resolved, _ = resolve_tool_binary("fpcalc", payload.get("fpcalc_bin"))

    config = EngineConfig(
        data_dir=Path(str(data_dir_raw)).expanduser().resolve(),
        auth_token=auth_token,
        host="127.0.0.1",
        port=bound_port,
        parent_pid=parent_pid,
        ffmpeg_bin=ffmpeg_resolved,
        ffprobe_bin=ffprobe_resolved,
        fpcalc_bin=fpcalc_resolved,
    )

    server_holder: dict[str, uvicorn.Server] = {}

    def trigger_shutdown() -> None:
        srv = server_holder.get("server")
        if srv is not None:
            srv.should_exit = True

    runtime = create_engine_app(
        config,
        bound_port_getter=lambda: bound_port,
        shutdown_callback=trigger_shutdown,
    )

    uv_config = uvicorn.Config(
        app=runtime.app,
        host="127.0.0.1",
        port=bound_port,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(uv_config)
    server_holder["server"] = server

    def _handle_signal(_signum: int, _frame: Any) -> None:
        runtime.job_manager.cancel_all_active_jobs(reason="Process signal received.")
        trigger_shutdown()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    if parent_pid is not None and parent_pid > 0:
        _start_parent_watchdog(parent_pid, trigger_shutdown)

    ready_line = json.dumps(
        {
            "event": "ready",
            "host": "127.0.0.1",
            "port": bound_port,
            "pid": os.getpid(),
            "version": __version__,
            "schema_revision": runtime.schema_revision,
            "recovered_jobs": runtime.recovered_job_count,
        }
    )
    sys.stdout.write(ready_line + "\n")
    sys.stdout.flush()

    try:
        server.run(sockets=[sock])
    finally:
        runtime.job_worker.shutdown(wait=True)
        sock.close()
        runtime.db_engine.dispose()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
