"""Security boundary tests for IPC authentication, DNS rebinding, and path hardening."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from kakapo_vg_engine.security.auth import (
    TOKEN_HEADER,
    is_valid_loopback_host_header,
    verify_token_constant_time,
)
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    cleanup_temp_dir,
    create_safe_job_temp_dir,
    validate_import_video_path,
)


def test_unauthenticated_requests_rejected_on_all_endpoints(api_client: TestClient) -> None:
    endpoints = [
        ("GET", "/v1/health"),
        ("GET", "/v1/diagnostics"),
        ("GET", "/v1/dashboard/stats"),
        ("GET", "/v1/videos"),
        ("GET", "/v1/jobs"),
        ("GET", "/v1/settings"),
        ("POST", "/v1/database/backup"),
    ]
    for method, path in endpoints:
        resp = api_client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} should require auth"
        body = resp.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "UNAUTHORIZED"

        bad_resp = api_client.request(method, path, headers={TOKEN_HEADER: "wrong-token"})
        assert bad_resp.status_code == 401


def test_dns_rebinding_host_header_rejected(
    api_client: TestClient, auth_headers: dict[str, str]
) -> None:
    headers = {**auth_headers, "Host": "attacker.example.com:8080"}
    resp = api_client.get("/v1/health", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "INVALID_HOST_HEADER"


def test_loopback_host_header_validator() -> None:
    assert is_valid_loopback_host_header("127.0.0.1:51234", 51234) is True
    assert is_valid_loopback_host_header("localhost:51234", 51234) is True
    assert is_valid_loopback_host_header("127.0.0.1:9999", 51234) is False
    assert is_valid_loopback_host_header("0.0.0.0:51234", 51234) is False
    assert is_valid_loopback_host_header("evil.com:51234", 51234) is False
    assert is_valid_loopback_host_header(None, 51234) is False


def test_constant_time_token_comparison() -> None:
    secret = "a" * 64
    assert verify_token_constant_time(secret, secret) is True
    assert verify_token_constant_time("a" * 63 + "b", secret) is False
    assert verify_token_constant_time("", secret) is False
    assert verify_token_constant_time(None, secret) is False


def test_path_validation_rejects_unsafe_inputs(tmp_path: Path) -> None:
    null_path = str(tmp_path / "bad\x00file.mp4")
    for invalid in ["", "   ", "relative/video.mp4", null_path, str(tmp_path)]:
        try:
            validate_import_video_path(invalid)
            raise AssertionError(f"Expected PathSecurityError for {invalid!r}")
        except PathSecurityError:
            pass

    empty_file = tmp_path / "empty.mp4"
    empty_file.write_bytes(b"")
    try:
        validate_import_video_path(str(empty_file))
        raise AssertionError("Expected PathSecurityError for empty file")
    except PathSecurityError as exc:
        assert exc.code == "EMPTY_FILE"


def test_temp_job_dir_containment_and_cleanup(tmp_path: Path) -> None:
    temp_root = tmp_path / "temp"
    job_dir = create_safe_job_temp_dir(temp_root, "job_12345678")
    assert job_dir.exists()
    (job_dir / "scratch.tmp").write_text("temp", encoding="utf-8")
    cleanup_temp_dir(job_dir, temp_root)
    assert not job_dir.exists()

    for bad_id in ["../escape", "a/b", "short", "bad id with spaces"]:
        try:
            create_safe_job_temp_dir(temp_root, bad_id)
            raise AssertionError(f"Expected rejection for {bad_id!r}")
        except PathSecurityError:
            pass
