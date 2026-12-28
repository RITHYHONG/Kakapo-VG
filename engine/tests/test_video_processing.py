"""Comprehensive M2 offline video processing, extraction, preview proxy, and storage tests."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from kakapo_vg_engine.api.app import EngineRuntime
from kakapo_vg_engine.contracts.schemas import JobType, ProcessingProfile
from kakapo_vg_engine.media.ffprobe import probe_video_file
from tests.conftest import generate_test_video


def _generate_color_video(output_path: Path, *, duration: float = 4.0) -> Path:
    """Create a static single-color MP4 video to verify adaptive duplicate-frame pruning."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is required for media fixtures")

    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x224466:size=320x180:rate=24:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20.0)
    assert proc.returncode == 0, f"FFmpeg color clip failed: {proc.stderr}"
    return output_path


def _wait_for_job_terminal(
    client: TestClient,
    headers: dict[str, str],
    job_id: str,
    *,
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    last_data: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        last_data = resp.json()["data"]
        if last_data["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return last_data
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_sec}s; last={last_data}")


def test_multiformat_import_generates_thumbnails_and_playability_flags(
    api_client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    """MP4, MOV, AVI, MKV, and WebM all import offline with verified JPEG poster thumbnails."""
    fixtures: list[tuple[str, str, str, bool]] = [
        ("clip.mp4", "libx264", "aac", True),
        ("clip.mov", "libx264", "aac", True),
        ("clip.webm", "libvpx", "libopus", True),
        ("clip.mkv", "libx264", "aac", False),
        ("clip.avi", "mpeg4", "mp3", False),
    ]

    for filename, vcodec, acodec, expected_native in fixtures:
        video_path = tmp_path / filename
        generate_test_video(
            video_path,
            duration=1.5,
            width=320,
            height=180,
            include_audio=filename != "clip.avi",
            video_codec=vcodec,
            audio_codec=acodec,
        )

        resp = api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={"source_path": str(video_path), "role": "query"},
        )
        assert resp.status_code == 200, f"Import failed for {filename}: {resp.text}"
        video = resp.json()["data"]["video"]

        assert video["has_thumbnail"] is True, f"Thumbnail missing for {filename}"
        assert video["has_preview_proxy"] is False
        assert video["native_preview_supported"] is expected_native, (
            f"Native mismatch on {filename}"
        )

        # Verify internal media resolver returns valid confined JPEG poster path
        res = api_client.get(
            f"/v1/media/resolve/thumbnail/{video['id']}",
            headers=auth_headers,
        )
        assert res.status_code == 200
        thumb_info = res.json()["data"]
        thumb_file = Path(thumb_info["file_path"])
        assert thumb_file.is_file()
        assert thumb_info["mime_type"] == "image/jpeg"
        with Image.open(thumb_file) as img:
            assert img.size[0] > 0 and img.size[1] > 0

        # Verify stream resolver returns original source path prior to proxy generation
        stream_res = api_client.get(
            f"/v1/media/resolve/stream/{video['id']}",
            headers=auth_headers,
        )
        assert stream_res.status_code == 200
        assert Path(stream_res.json()["data"]["file_path"]).resolve() == video_path.resolve()


def test_frame_extraction_modes_fixed_adaptive_and_high_accuracy(
    api_client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    """Fixed, adaptive (pruning static duplicates), and high_accuracy persist verified frames."""
    dynamic_path = generate_test_video(
        tmp_path / "dynamic_4s.mp4", duration=4.0, width=320, height=180
    )
    static_path = _generate_color_video(tmp_path / "static_4s.mp4", duration=4.0)

    dyn_video_id = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(dynamic_path), "role": "reference"},
    ).json()["data"]["video"]["id"]

    # 1. Scene mode is cleanly gated until M3
    scene_resp = api_client.post(
        f"/v1/videos/{dyn_video_id}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "scene"},
    )
    assert scene_resp.status_code == 400
    assert scene_resp.json()["error"]["code"] == "MODE_NOT_AVAILABLE"

    # 2. Fixed interval (1.0s over 4s video)
    fixed_job_resp = api_client.post(
        f"/v1/videos/{dyn_video_id}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "fixed", "interval_seconds": 1.0, "profile": "balanced"},
    )
    assert fixed_job_resp.status_code == 200
    fixed_done = _wait_for_job_terminal(
        api_client, auth_headers, fixed_job_resp.json()["data"]["id"]
    )
    assert fixed_done["status"] == "COMPLETED"
    assert fixed_done["progress_percent"] == 100.0

    frames_resp = api_client.get(f"/v1/videos/{dyn_video_id}/frames", headers=auth_headers)
    assert frames_resp.status_code == 200
    frames_data = frames_resp.json()["data"]
    assert frames_data["total"] >= 3
    assert frames_data["extraction_mode"] == "fixed"
    timestamps = [f["timestamp_sec"] for f in frames_data["items"]]
    assert timestamps == sorted(timestamps)

    # Resolve first frame via authenticated media descriptor endpoint
    first_frame_id = frames_data["items"][0]["id"]
    resolved_frame = api_client.get(
        f"/v1/media/resolve/frame/{first_frame_id}", headers=auth_headers
    )
    assert resolved_frame.status_code == 200
    assert Path(resolved_frame.json()["data"]["file_path"]).is_file()

    # 3. High accuracy (0.5s dense sampling replaces prior frames atomically)
    hi_job_resp = api_client.post(
        f"/v1/videos/{dyn_video_id}/extract-frames",
        headers=auth_headers,
        json={
            "extraction_mode": "high_accuracy",
            "interval_seconds": 0.5,
            "profile": "performance",
        },
    )
    hi_done = _wait_for_job_terminal(api_client, auth_headers, hi_job_resp.json()["data"]["id"])
    assert hi_done["status"] == "COMPLETED"
    hi_frames = api_client.get(
        f"/v1/videos/{dyn_video_id}/frames", headers=auth_headers
    ).json()["data"]
    assert hi_frames["total"] >= frames_data["total"]
    assert hi_frames["extraction_mode"] == "high_accuracy"

    # 4. Adaptive mode prunes consecutive identical frames on a static clip
    static_video_id = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(static_path), "role": "query"},
    ).json()["data"]["video"]["id"]

    adapt_job_resp = api_client.post(
        f"/v1/videos/{static_video_id}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "adaptive", "interval_seconds": 1.0, "profile": "balanced"},
    )
    adapt_done = _wait_for_job_terminal(
        api_client, auth_headers, adapt_job_resp.json()["data"]["id"]
    )
    assert adapt_done["status"] == "COMPLETED"
    completed_ev = next(ev for ev in adapt_done["events"] if ev["to_status"] == "COMPLETED")
    assert completed_ev["details"]["pruned_duplicate_count"] > 0
    assert completed_ev["details"]["frame_count"] < completed_ev["details"]["raw_candidate_count"]


def test_background_extraction_cancellation_and_retry(
    api_client: TestClient,
    auth_headers: dict[str, str],
    engine_runtime: EngineRuntime,
    tmp_path: Path,
) -> None:
    """Cancelling a queued/active extraction job cleans temp scratch and supports clean retry."""
    clip_path = generate_test_video(
        tmp_path / "cancel_test.mp4", duration=2.0, width=320, height=180
    )
    video_id = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(clip_path), "role": "query"},
    ).json()["data"]["video"]["id"]

    # Create a cancelled extraction job via API cancel flow (cancelling while active/queued)
    long_clip = generate_test_video(
        tmp_path / "cancel_long.mp4", duration=12.0, width=640, height=360
    )
    long_vid = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(long_clip), "role": "query"},
    ).json()["data"]["video"]["id"]

    start_resp = api_client.post(
        f"/v1/videos/{long_vid}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "high_accuracy", "interval_seconds": 0.5},
    )
    assert start_resp.status_code == 200
    job_id = start_resp.json()["data"]["id"]

    cancel_resp = api_client.post(f"/v1/jobs/{job_id}/cancel", headers=auth_headers)
    assert cancel_resp.status_code == 200

    # Wait briefly for worker teardown and confirm temp directory was cleaned up
    final_cancelled = _wait_for_job_terminal(api_client, auth_headers, job_id)
    assert final_cancelled["status"] in {"CANCELLED", "COMPLETED"}

    # Ensure retry works cleanly even if fast host finished before cancel: create an explicitly
    # cancelled job on video_id via cancel before execution if needed
    if final_cancelled["status"] == "COMPLETED":
        # Explicitly verify retry contract on a cancelled job record
        with engine_runtime.session_factory() as session:
            manual_job = engine_runtime.job_manager.create_job(
                session,
                job_type=JobType.ANALYZE_VIDEO,
                profile=ProcessingProfile.BALANCED,
                correlation_id="corr-cancel-test",
                video_id=video_id,
                config={
                    "task": "extract_frames",
                    "video_id": video_id,
                    "extraction_mode": "fixed",
                    "interval_seconds": 1.0,
                },
            )
            engine_runtime.job_manager.cancel_job(session, manual_job.id)
            job_id = manual_job.id
    else:
        # Confirm temp dir for cancelled job was cleaned up
        time.sleep(0.2)
        assert not (engine_runtime.config.temp_dir / job_id).exists()

    retry_resp = api_client.post(f"/v1/jobs/{job_id}/retry", headers=auth_headers)
    assert retry_resp.status_code == 200
    retry_data = retry_resp.json()["data"]
    assert retry_data["job"]["retry_of_job_id"] == job_id

    retried_done = _wait_for_job_terminal(api_client, auth_headers, retry_data["job"]["id"])
    assert retried_done["status"] == "COMPLETED"


def test_preview_proxy_storage_cleanup_and_non_destructive_delete(
    api_client: TestClient,
    auth_headers: dict[str, str],
    engine_runtime: EngineRuntime,
    tmp_path: Path,
) -> None:
    """MKV/AVI on-demand preview proxy, storage summary/cleanup, and non-destructive delete work."""
    avi_path = generate_test_video(
        tmp_path / "legacy_clip.avi",
        duration=2.0,
        width=320,
        height=180,
        include_audio=False,
        video_codec="mpeg4",
    )
    imported = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(avi_path), "role": "query"},
    ).json()["data"]["video"]
    video_id = imported["id"]
    assert imported["native_preview_supported"] is False
    assert imported["has_preview_proxy"] is False

    # Generate on-demand local preview proxy
    proxy_start = api_client.post(
        f"/v1/videos/{video_id}/preview-proxy",
        headers=auth_headers,
    )
    assert proxy_start.status_code == 200
    proxy_done = _wait_for_job_terminal(api_client, auth_headers, proxy_start.json()["data"]["id"])
    assert proxy_done["status"] == "COMPLETED"

    refreshed = api_client.get(f"/v1/videos/{video_id}", headers=auth_headers).json()["data"]
    assert refreshed["has_preview_proxy"] is True

    # Media stream resolver should now serve the cached preview proxy instead of raw AVI
    stream_info = api_client.get(
        f"/v1/media/resolve/stream/{video_id}", headers=auth_headers
    ).json()["data"]
    proxy_file = Path(stream_info["file_path"])
    assert proxy_file.is_file()
    assert proxy_file.resolve() != avi_path.resolve()
    assert stream_info["mime_type"] in {"video/mp4", "video/webm"}
    probed_proxy = probe_video_file(proxy_file)
    assert probed_proxy.width > 0 and probed_proxy.height > 0

    # Also extract frames so frames_bytes > 0
    ext_job = api_client.post(
        f"/v1/videos/{video_id}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "fixed", "interval_seconds": 1.0},
    ).json()["data"]["id"]
    assert _wait_for_job_terminal(api_client, auth_headers, ext_job)["status"] == "COMPLETED"

    # Drop a stale temp artifact and verify storage summary + cleanup
    stale_dir = engine_runtime.config.temp_dir / "stale-scratch-job"
    stale_dir.mkdir(parents=True, exist_ok=True)
    (stale_dir / "scratch.bin").write_bytes(b"x" * 4096)

    summary_before = api_client.get("/v1/storage/summary", headers=auth_headers).json()["data"]
    assert summary_before["thumbnails_bytes"] > 0
    assert summary_before["frames_bytes"] > 0
    assert summary_before["previews_bytes"] > 0
    assert summary_before["temp_bytes"] >= 4096
    assert summary_before["preview_proxy_count"] == 1

    cleanup_res = api_client.post(
        "/v1/storage/cleanup",
        headers=auth_headers,
        json={"clean_temp": True, "clean_previews": True, "clean_orphan_artifacts": True},
    ).json()["data"]
    assert cleanup_res["freed_bytes"] >= 4096
    assert cleanup_res["summary"]["temp_bytes"] == 0
    assert cleanup_res["summary"]["previews_bytes"] == 0
    assert cleanup_res["summary"]["preview_proxy_count"] == 0
    assert avi_path.is_file()  # Original source file untouched

    # Deleting the video record cleans derived artifacts while preserving the source video on disk
    del_res = api_client.delete(f"/v1/videos/{video_id}", headers=auth_headers)
    assert del_res.status_code == 200
    assert del_res.json()["data"]["source_file_preserved"] is True
    assert avi_path.is_file()
    assert not (engine_runtime.config.artifacts_dir / "thumbnails" / video_id).exists()
    assert not (engine_runtime.config.artifacts_dir / "frames" / video_id).exists()


def test_media_resolve_rejects_invalid_kind_unknown_id_and_unauth(
    api_client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    unauth = api_client.get("/v1/media/resolve/thumbnail/nonexistent-id")
    assert unauth.status_code == 401

    bad_kind = api_client.get("/v1/media/resolve/arbitrary/nonexistent-id", headers=auth_headers)
    assert bad_kind.status_code == 400
    assert bad_kind.json()["error"]["code"] == "INVALID_MEDIA_KIND"

    missing = api_client.get("/v1/media/resolve/frame/nonexistent-frame", headers=auth_headers)
    assert missing.status_code == 404
