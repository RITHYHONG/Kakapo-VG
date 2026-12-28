"""Local video import, FFprobe validation, deduplication, and non-destructive delete tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def test_import_valid_mp4_mkv_webm_and_dash_filename(
    api_client: TestClient, auth_headers: dict[str, str], sample_media_dir: Path
) -> None:
    mp4 = sample_media_dir / "sample_av.mp4"
    resp = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={
            "source_path": str(mp4),
            "role": "reference",
            "display_name": "Reference Clip Alpha",
            "profile": "balanced",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["operation"] == "video.import"

    video = body["data"]["video"]
    meta = video["metadata"]
    assert video["role"] == "reference"
    assert video["display_name"] == "Reference Clip Alpha"
    assert len(video["sha256_checksum"]) == 64
    assert meta["width"] == 320
    assert meta["height"] == 180
    assert meta["has_audio"] is True
    assert meta["video_codec"] == "h264"
    assert meta["audio_codec"] == "aac"
    assert meta["duration_seconds"] >= 1.0
    assert body["data"]["exact_duplicate_of_video_ids"] == []

    job = body["data"]["job"]
    assert job["status"] == "COMPLETED"
    assert job["progress_percent"] == 100.0
    statuses = [ev["to_status"] for ev in job["events"]]
    assert statuses == ["QUEUED", "INITIALIZING", "EXTRACTING_METADATA", "COMPLETED"]

    # Import silent MKV, WebM, and leading-dash filename
    for fname in ("sample_silent.mkv", "sample_clip.webm", "-injected-flag.mp4"):
        r = api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={"source_path": str(sample_media_dir / fname), "role": "query"},
        )
        assert r.status_code == 200, f"Failed importing {fname}: {r.text}"
        assert r.json()["data"]["job"]["status"] == "COMPLETED"

    # Re-importing the exact same MP4 flags exact SHA-256 duplicate
    dup_resp = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(mp4), "role": "query"},
    )
    assert dup_resp.status_code == 200
    assert video["id"] in dup_resp.json()["data"]["exact_duplicate_of_video_ids"]

    # Dashboard stats must reflect actual DB records
    stats_resp = api_client.get("/v1/dashboard/stats", headers=auth_headers)
    assert stats_resp.status_code == 200
    stats = stats_resp.json()["data"]
    assert stats["total_videos"] == 5
    assert stats["total_reference_videos"] == 1
    assert stats["total_query_videos"] == 4
    assert stats["completed_jobs"] == 5
    assert stats["failed_jobs"] == 0


def test_spoofed_and_corrupted_files_rejected_gracefully(
    api_client: TestClient, auth_headers: dict[str, str], sample_media_dir: Path
) -> None:
    for bad_name, expected_status, expected_code in [
        ("spoofed_text.mp4", 422, "INVALID_MEDIA_FILE"),
        ("corrupted.mp4", 422, "INVALID_MEDIA_FILE"),
        ("empty.mp4", 400, "EMPTY_FILE"),
    ]:
        resp = api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={"source_path": str(sample_media_dir / bad_name), "role": "query"},
        )
        assert resp.status_code == expected_status
        err = resp.json()["error"]
        assert err["code"] == expected_code
        job_id = err["details"]["job_id"]

        # Verify failed job and event audit trail persisted in SQLite
        job_resp = api_client.get(f"/v1/jobs/{job_id}", headers=auth_headers)
        assert job_resp.status_code == 200
        job_data = job_resp.json()["data"]
        assert job_data["status"] == "FAILED"
        assert job_data["error_code"] == expected_code
        assert len(job_data["events"]) >= 2


def test_delete_video_preserves_original_source_file(
    api_client: TestClient, auth_headers: dict[str, str], sample_media_dir: Path, tmp_path: Path
) -> None:
    copied = tmp_path / "keep_me_intact.mp4"
    copied.write_bytes((sample_media_dir / "sample_av.mp4").read_bytes())

    imp = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(copied), "role": "query"},
    )
    assert imp.status_code == 200
    video_id = imp.json()["data"]["video"]["id"]

    del_resp = api_client.delete(f"/v1/videos/{video_id}", headers=auth_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["data"]["source_file_preserved"] is True

    # Source file MUST remain untouched on disk
    assert copied.exists()
    assert api_client.get(f"/v1/videos/{video_id}", headers=auth_headers).status_code == 404
