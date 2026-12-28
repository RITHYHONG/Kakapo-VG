"""M3 offline PySceneDetect shot boundary detection and scene-linked keyframe tests."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kakapo_vg_engine.api.app import EngineRuntime
from kakapo_vg_engine.contracts.schemas import JobType, ProcessingProfile


def _generate_multi_scene_video(output_path: Path) -> Path:
    """Create a deterministic 7.5s MP4 with 3 visually distinct sharp-cut scenes (2.5s each)."""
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
        "smptebars=size=320x180:rate=24:duration=2.5",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x081028:size=320x180:rate=24:duration=2.5",
        "-f",
        "lavfi",
        "-i",
        "rgbtestsrc=size=320x180:rate=24:duration=2.5",
        "-filter_complex",
        "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=25.0)
    assert proc.returncode == 0, f"FFmpeg multi-scene clip failed: {proc.stderr}"
    return output_path


def _generate_single_shot_video(output_path: Path, *, duration: float = 5.0) -> Path:
    """Create a single continuous shot MP4 with zero abrupt cuts."""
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
        f"color=c=0x1e3a5f:size=320x180:rate=24:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20.0)
    assert proc.returncode == 0, f"FFmpeg single-shot clip failed: {proc.stderr}"
    return output_path


def _wait_for_job(
    client: TestClient,
    headers: dict[str, str],
    job_id: str,
    *,
    timeout_sec: float = 40.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        last = resp.json()["data"]
        if last["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return last
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not terminate in {timeout_sec}s; last={last}")


def test_multiscene_detection_adaptive_and_content_with_scene_linked_frames(
    api_client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    """PySceneDetect detects sharp cuts accurately and links extracted frames to scene_id."""
    clip_path = _generate_multi_scene_video(tmp_path / "three_scenes.mp4")

    imported = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(clip_path), "role": "query"},
    )
    assert imported.status_code == 200
    video_id = imported.json()["data"]["video"]["id"]

    # 1. Run AdaptiveDetector + scene-representative keyframe extraction
    detect_resp = api_client.post(
        f"/v1/videos/{video_id}/detect-scenes",
        headers=auth_headers,
        json={
            "detector": "adaptive",
            "sensitivity": "default",
            "min_scene_len_seconds": 0.6,
            "extract_keyframes": True,
        },
    )
    assert detect_resp.status_code == 200
    done = _wait_for_job(api_client, auth_headers, detect_resp.json()["data"]["id"])
    assert done["status"] == "COMPLETED", f"Unexpected job failure: {done}"
    visited_states = [ev["to_status"] for ev in done["events"]]
    assert "DETECTING_SCENES" in visited_states
    assert "EXTRACTING_FRAMES" in visited_states

    scenes_resp = api_client.get(f"/v1/videos/{video_id}/scenes", headers=auth_headers)
    assert scenes_resp.status_code == 200
    scenes_data = scenes_resp.json()["data"]
    assert scenes_data["detector_name"] == "AdaptiveDetector"
    assert scenes_data["total"] == 3, f"Expected 3 sharp scenes, got: {scenes_data['items']}"

    # Verify cut boundaries align closely with 2.5s and 5.0s cuts
    s0, s1, s2 = scenes_data["items"]
    assert abs(s0["end_time_sec"] - 2.5) <= 0.45
    assert abs(s1["end_time_sec"] - 5.0) <= 0.45
    assert s2["end_time_sec"] >= 7.0

    # Verify video record reflects persisted scene_count and extracted_frame_count
    video_detail = api_client.get(f"/v1/videos/{video_id}", headers=auth_headers).json()["data"]
    assert video_detail["scene_count"] == 3
    assert video_detail["extracted_frame_count"] >= 3

    # Verify every extracted frame is linked to one of the persisted scenes
    scene_ids = {s["id"] for s in scenes_data["items"]}
    frames_data = api_client.get(f"/v1/videos/{video_id}/frames", headers=auth_headers).json()[
        "data"
    ]
    assert frames_data["extraction_mode"] == "scene"
    assert frames_data["total"] >= 3
    for frame in frames_data["items"]:
        assert frame["scene_id"] in scene_ids

    # Verify server-side scene_id filtering on /frames
    filtered = api_client.get(
        f"/v1/videos/{video_id}/frames",
        headers=auth_headers,
        params={"scene_id": s1["id"]},
    ).json()["data"]
    assert filtered["total"] >= 1
    assert all(f["scene_id"] == s1["id"] for f in filtered["items"])

    # 2. Re-detect using ContentDetector (scenes only) and verify atomic replacement
    content_resp = api_client.post(
        f"/v1/videos/{video_id}/detect-scenes",
        headers=auth_headers,
        json={
            "detector": "content",
            "sensitivity": "default",
            "min_scene_len_seconds": 0.6,
            "extract_keyframes": False,
        },
    )
    assert content_resp.status_code == 200
    content_done = _wait_for_job(api_client, auth_headers, content_resp.json()["data"]["id"])
    assert content_done["status"] == "COMPLETED"

    content_scenes = api_client.get(f"/v1/videos/{video_id}/scenes", headers=auth_headers).json()[
        "data"
    ]
    assert content_scenes["detector_name"] == "ContentDetector"
    assert content_scenes["total"] == 3


def test_single_continuous_shot_scene_mode_and_retry(
    api_client: TestClient,
    auth_headers: dict[str, str],
    engine_runtime: EngineRuntime,
    tmp_path: Path,
) -> None:
    """Single continuous shot yields 1 full-duration scene, keyframes, clean retry, and delete."""
    shot_path = _generate_single_shot_video(tmp_path / "continuous_shot.mp4", duration=5.0)
    video_id = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(shot_path), "role": "reference"},
    ).json()["data"]["video"]["id"]

    # Calling extract-frames with extraction_mode="scene" runs full M3 scene + keyframe pipeline
    ext_resp = api_client.post(
        f"/v1/videos/{video_id}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "scene", "profile": "balanced"},
    )
    assert ext_resp.status_code == 200
    done = _wait_for_job(api_client, auth_headers, ext_resp.json()["data"]["id"])
    assert done["status"] == "COMPLETED"

    scenes_data = api_client.get(f"/v1/videos/{video_id}/scenes", headers=auth_headers).json()[
        "data"
    ]
    assert scenes_data["total"] == 1
    assert scenes_data["items"][0]["start_time_sec"] == 0.0
    assert scenes_data["items"][0]["end_time_sec"] >= 4.5

    frames_data = api_client.get(f"/v1/videos/{video_id}/frames", headers=auth_headers).json()[
        "data"
    ]
    assert frames_data["total"] >= 1
    assert all(f["scene_id"] == scenes_data["items"][0]["id"] for f in frames_data["items"])

    # Verify cancelling and retrying a detect_scenes job works cleanly
    with engine_runtime.session_factory() as session:
        cancelled_job = engine_runtime.job_manager.create_job(
            session,
            job_type=JobType.INDEX_REFERENCE,
            profile=ProcessingProfile.ECO,
            correlation_id="scene-retry-test",
            video_id=video_id,
            config={
                "task": "detect_scenes",
                "video_id": video_id,
                "detector": "adaptive",
                "sensitivity": "low",
                "min_scene_len_seconds": 0.6,
                "extract_keyframes": True,
            },
        )
        engine_runtime.job_manager.cancel_job(session, cancelled_job.id)
        cancelled_id = cancelled_job.id

    retry_resp = api_client.post(f"/v1/jobs/{cancelled_id}/retry", headers=auth_headers)
    assert retry_resp.status_code == 200
    retry_job = retry_resp.json()["data"]["job"]
    assert retry_job["retry_of_job_id"] == cancelled_id
    retried_done = _wait_for_job(api_client, auth_headers, retry_job["id"])
    assert retried_done["status"] == "COMPLETED"

    # Non-destructive delete removes scenes and frames while keeping source file intact
    del_resp = api_client.delete(f"/v1/videos/{video_id}", headers=auth_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["data"]["source_file_preserved"] is True
    assert shot_path.is_file()
