"""End-to-end offline tests for M7 Advanced Matching IPC, persistence, vector index & retry."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import onnx
from fastapi.testclient import TestClient
from onnx import TensorProto, helper, numpy_helper

from kakapo_vg_engine.api.app import EngineRuntime, create_engine_app
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.contracts.schemas import JobStatus, JobType, ProcessingProfile
from kakapo_vg_engine.security.auth import TOKEN_HEADER
from kakapo_vg_engine.vision.model_manager import ModelCatalogEntry, compute_sha256_file
from tests.test_matching_benchmarks import (
    _REF_CHORDS,
    _UNRELATED_CHORDS,
    _encode_synthetic_video,
    _run_ffmpeg,
    _synth_wav,
)


def _wait_for_job(
    client: TestClient, headers: dict[str, str], job_id: str, timeout_sec: float = 45.0
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        job = resp.json()["data"]
        if job["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return job
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_sec}s")


def _build_synthetic_vision_onnx(target_path: Path, dim: int = 32) -> str:
    rng = np.random.default_rng(seed=202607)
    proj_raw = rng.standard_normal((48, dim)).astype(np.float32)
    q_mat, _ = np.linalg.qr(proj_raw)
    proj = np.ascontiguousarray(q_mat[:, :dim], dtype=np.float32)

    x_input = helper.make_tensor_value_info(
        "pixel_values", TensorProto.FLOAT, ["batch", 3, 224, 224]
    )
    y_output = helper.make_tensor_value_info("image_embeds", TensorProto.FLOAT, ["batch", dim])
    shape_init = numpy_helper.from_array(np.array([-1, 48], dtype=np.int64), name="flat_shape")
    proj_init = numpy_helper.from_array(proj, name="proj_weight")

    graph = helper.make_graph(
        nodes=[
            helper.make_node(
                "AveragePool",
                inputs=["pixel_values"],
                outputs=["pooled"],
                kernel_shape=[56, 56],
                strides=[56, 56],
            ),
            helper.make_node("Reshape", inputs=["pooled", "flat_shape"], outputs=["flattened"]),
            helper.make_node(
                "MatMul", inputs=["flattened", "proj_weight"], outputs=["image_embeds"]
            ),
        ],
        name="kakapo_m7_synthetic_vision",
        inputs=[x_input],
        outputs=[y_output],
        initializer=[shape_init, proj_init],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    onnx.save(model, str(target_path))
    return compute_sha256_file(target_path)


def _import_and_prepare_video(
    client: TestClient,
    headers: dict[str, str],
    *,
    path: Path,
    role: str,
    display_name: str,
    extract_audio: bool = True,
) -> str:
    imp = client.post(
        "/v1/videos/import",
        headers=headers,
        json={"source_path": str(path), "role": role, "display_name": display_name},
    )
    assert imp.status_code == 200, imp.text
    vid_id = str(imp.json()["data"]["video"]["id"])

    ext = client.post(
        f"/v1/videos/{vid_id}/extract-frames",
        headers=headers,
        json={"extraction_mode": "fixed", "interval_seconds": 1.0},
    )
    assert ext.status_code == 200, ext.text
    ext_job = _wait_for_job(client, headers, str(ext.json()["data"]["id"]))
    assert ext_job["status"] == "COMPLETED", ext_job

    if extract_audio:
        aud = client.post(
            f"/v1/videos/{vid_id}/analyze-audio",
            headers=headers,
            json={"force": True},
        )
        assert aud.status_code == 200, aud.text
        aud_job = _wait_for_job(client, headers, str(aud.json()["data"]["id"]))
        assert aud_job["status"] == "COMPLETED", aud_job

    return vid_id


def test_match_segments_multimodal_persistence_dashboard_and_clear(
    api_client: TestClient, auth_headers: dict[str, str], tmp_path: Path
) -> None:
    """E2E: mirrored + letterboxed query with shared audio -> persisted multimodal evidence."""
    ref_wav = _synth_wav(tmp_path / "ref.wav", _REF_CHORDS, duration_sec=10.0)
    ref_mp4 = _encode_synthetic_video(
        tmp_path / "ref_master.mp4", duration_sec=10.0, variant="reference", wav_path=ref_wav
    )

    # Create transformed query: mirrored + black letterbox bars + same soundtrack
    query_mp4 = tmp_path / "query_mirrored_letterboxed.mp4"
    _run_ffmpeg(
        [
            "-i",
            str(ref_mp4),
            "-vf",
            "hflip,scale=480:270,pad=640:360:80:45:black",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(query_mp4),
        ]
    )

    ref_id = _import_and_prepare_video(
        api_client, auth_headers, path=ref_mp4, role="reference", display_name="Studio Master Clip"
    )
    query_id = _import_and_prepare_video(
        api_client, auth_headers, path=query_mp4, role="query", display_name="Mirrored Draft"
    )

    # Start cancellable Match Segments background job
    start_resp = api_client.post(
        f"/v1/videos/{query_id}/match-segments",
        headers=auth_headers,
        json={
            "enable_mirror": True,
            "enable_border_trim": True,
            "enable_crop": True,
            "include_audio": True,
        },
    )
    assert start_resp.status_code == 200, start_resp.text
    job_id = str(start_resp.json()["data"]["id"])

    completed = _wait_for_job(api_client, auth_headers, job_id)
    assert completed["status"] == "COMPLETED", completed

    # Verify authentic M7 lifecycle state progression in scan_job_events
    event_states = [ev["to_status"] for ev in completed["events"]]  # type: ignore[index]
    assert "SEARCHING_REFERENCES" in event_states
    assert "MATCHING_SEGMENTS" in event_states
    assert event_states[-1] == "COMPLETED"

    # Fetch persisted matches & evidence
    matches_resp = api_client.get(f"/v1/videos/{query_id}/matches", headers=auth_headers)
    assert matches_resp.status_code == 200, matches_resp.text
    mdata = matches_resp.json()["data"]
    assert mdata["total_matches"] == 1
    assert mdata["total_segments"] >= 1
    assert mdata["latest_scan_job_id"] == job_id

    match = mdata["matches"][0]
    assert match["reference_video_id"] == ref_id
    assert match["reference_video_name"] == "Studio Master Clip"
    assert match["risk_category"] == "HIGH"
    assert match["matched_duration_sec"] >= 6.0

    seg = match["segments"][0]
    assert seg["modality"] == "multimodal"
    indicators = set(seg["transformation_indicators"])
    assert "mirrored" in indicators
    assert "border_trimmed" in indicators
    assert "audio_match" in indicators

    ev_categories = {ev["evidence_category"] for ev in seg["evidence"]}
    assert "temporal_sequence" in ev_categories
    assert "perceptual_frame" in ev_categories
    assert "audio_fingerprint" in ev_categories
    for ev in seg["evidence"]:
        assert ev["explanation"]
        assert ev["limitations_note"]

    # Video detail & Dashboard reflect live persisted counts
    vid_detail = api_client.get(f"/v1/videos/{query_id}", headers=auth_headers).json()["data"]
    assert vid_detail["matched_segment_count"] == mdata["total_segments"]

    stats = api_client.get("/v1/dashboard/stats", headers=auth_headers).json()["data"]
    assert stats["potential_matches"] >= 1
    assert stats["videos_requiring_review"] >= 1

    # Clear persisted matches and verify cascade cleanup
    clr = api_client.delete(f"/v1/videos/{query_id}/matches", headers=auth_headers)
    assert clr.status_code == 200
    assert clr.json()["data"]["deleted_match_count"] == 1

    after_clr = api_client.get(f"/v1/videos/{query_id}/matches", headers=auth_headers).json()[
        "data"
    ]
    assert after_clr["total_matches"] == 0
    assert after_clr["total_segments"] == 0

    stats_after = api_client.get("/v1/dashboard/stats", headers=auth_headers).json()["data"]
    assert stats_after["potential_matches"] == 0
    assert stats_after["videos_requiring_review"] == 0


def test_match_segments_collection_scoping_and_standalone_audio(
    api_client: TestClient, auth_headers: dict[str, str], tmp_path: Path
) -> None:
    """Collection scoping isolates both video references and standalone audio references."""
    ref_wav = _synth_wav(tmp_path / "cue.wav", _REF_CHORDS, duration_sec=8.0)
    unrel_wav = _synth_wav(tmp_path / "unrel.wav", _UNRELATED_CHORDS, duration_sec=8.0)

    ref_a = _encode_synthetic_video(
        tmp_path / "ref_a.mp4", duration_sec=8.0, variant="reference", wav_path=unrel_wav
    )
    query_vid = _encode_synthetic_video(
        tmp_path / "query_mix.mp4", duration_sec=8.0, variant="reference", wav_path=ref_wav
    )

    ref_a_id = _import_and_prepare_video(
        api_client, auth_headers, path=ref_a, role="reference", display_name="Ref Visual A"
    )
    query_id = _import_and_prepare_video(
        api_client, auth_headers, path=query_vid, role="query", display_name="Query Mix"
    )

    # Create two collections: ColAudio (standalone audio only) and ColVideo (Ref Visual A only)
    col_audio = api_client.post(
        "/v1/collections", headers=auth_headers, json={"name": "Licensed Cues"}
    ).json()["data"]["id"]
    col_video = api_client.post(
        "/v1/collections", headers=auth_headers, json={"name": "Video Masters"}
    ).json()["data"]["id"]

    # Import standalone audio cue into ColAudio
    aud_imp = api_client.post(
        "/v1/audio/import",
        headers=auth_headers,
        json={
            "source_path": str(ref_wav),
            "display_name": "Licensed Cue Track",
            "collection_id": col_audio,
        },
    )
    assert aud_imp.status_code == 200, aud_imp.text
    aud_id = str(aud_imp.json()["data"]["audio"]["id"])

    # Assign Ref Visual A to ColVideo
    add_v = api_client.post(
        f"/v1/collections/{col_video}/videos",
        headers=auth_headers,
        json={"video_id": ref_a_id},
    )
    assert add_v.status_code == 200

    # Scope scan to ColAudio -> should ONLY match the standalone audio cue (not Ref Visual A!)
    job1 = api_client.post(
        f"/v1/videos/{query_id}/match-segments",
        headers=auth_headers,
        json={"collection_id": col_audio, "include_audio": True},
    )
    assert job1.status_code == 200
    done1 = _wait_for_job(api_client, auth_headers, str(job1.json()["data"]["id"]))
    assert done1["status"] == "COMPLETED"

    res1 = api_client.get(f"/v1/videos/{query_id}/matches", headers=auth_headers).json()["data"]
    assert res1["total_matches"] == 1
    m0 = res1["matches"][0]
    assert m0["reference_video_id"] is None
    assert m0["reference_audio_id"] == aud_id
    assert m0["reference_audio_name"] == "Licensed Cue Track"
    assert m0["segments"][0]["modality"] == "audio"

    # Invalid collection_id or video_id returns clean 404
    bad_col = api_client.post(
        f"/v1/videos/{query_id}/match-segments",
        headers=auth_headers,
        json={"collection_id": "nonexistent-col"},
    )
    assert bad_col.status_code == 404
    bad_vid = api_client.get("/v1/videos/nonexistent-vid/matches", headers=auth_headers)
    assert bad_vid.status_code == 404


def test_mirrored_onnx_query_retrieval_keeps_1x_vector_index(
    tmp_path: Path, auth_token: str
) -> None:
    """Mirrored ONNX query pass retrieves reference via 1x USearch index without bloating index."""
    model_file = tmp_path / "m7_vision.onnx"
    model_sha = _build_synthetic_vision_onnx(model_file, dim=32)

    catalog = (
        ModelCatalogEntry(
            model_key="m7-test-vision",
            display_name="M7 Synthetic Vision",
            modality="visual",
            license_spdx="Apache-2.0",
            commercial_allowed=True,
            embedding_dim=32,
            description="Deterministic offline vision encoder for M7 mirrored retrieval test.",
            version_tag="v1",
            format="onnx_fp32",
            file_relative_path="m7-test-vision/v1/model.onnx",
            file_size_bytes=model_file.stat().st_size,
            expected_sha256=model_sha,
            download_url="https://example.invalid/offline.onnx",
            preprocess_profile="clip",
            recommended=True,
        ),
    )

    config = EngineConfig(
        data_dir=tmp_path / "m7_onnx_data",
        auth_token=auth_token,
        allow_test_client=True,
    )
    runtime: EngineRuntime = create_engine_app(config, model_catalog=catalog)

    headers = {TOKEN_HEADER: auth_token}
    try:
        with TestClient(runtime.app) as client:
            # Install and activate local synthetic ONNX model
            models = client.get("/v1/models", headers=headers).json()["data"]["items"]
            mv_id = next(m["id"] for m in models if m["model_key"] == "m7-test-vision")
            imp_m = client.post(
                f"/v1/models/{mv_id}/import",
                headers=headers,
                json={"source_path": str(model_file)},
            )
            assert imp_m.status_code == 200, imp_m.text
            act_m = client.post(f"/v1/models/{mv_id}/activate", headers=headers)
            assert act_m.status_code == 200

            # Build reference & mirrored query clips
            ref_mp4 = _encode_synthetic_video(
                tmp_path / "ref_vec.mp4", duration_sec=8.0, variant="reference", wav_path=None
            )
            mir_mp4 = tmp_path / "query_vec_mirrored.mp4"
            _run_ffmpeg(
                [
                    "-i",
                    str(ref_mp4),
                    "-vf",
                    "hflip",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(mir_mp4),
                ]
            )

            ref_id = _import_and_prepare_video(
                client,
                headers,
                path=ref_mp4,
                role="reference",
                display_name="Ref Vec",
                extract_audio=False,
            )
            query_id = _import_and_prepare_video(
                client,
                headers,
                path=mir_mp4,
                role="query",
                display_name="Mirrored Vec",
                extract_audio=False,
            )

            # Index reference into USearch (1x vectors) + embed query video
            idx_job = client.post(
                f"/v1/videos/{ref_id}/index", headers=headers, json={"force": True}
            )
            assert idx_job.status_code == 200
            idx_done = _wait_for_job(client, headers, idx_job.json()["data"]["id"])
            assert idx_done["status"] == "COMPLETED"

            emb_job = client.post(f"/v1/videos/{query_id}/embed", headers=headers, json={})
            assert emb_job.status_code == 200
            emb_done = _wait_for_job(client, headers, emb_job.json()["data"]["id"])
            assert emb_done["status"] == "COMPLETED"

            idx_before = client.get("/v1/index/status", headers=headers).json()["data"]
            vectors_before = idx_before["total_indexed_vectors"]
            assert vectors_before > 0

            # Run Performance-profile Match Segments (mirrored + center-crop ONNX query passes)
            m_job = client.post(
                f"/v1/videos/{query_id}/match-segments",
                headers=headers,
                json={"profile": "performance", "include_audio": False},
            )
            assert m_job.status_code == 200
            done = _wait_for_job(client, headers, m_job.json()["data"]["id"])
            assert done["status"] == "COMPLETED", done

            # Reference USearch index remains strictly 1x size!
            idx_after = client.get("/v1/index/status", headers=headers).json()["data"]
            assert idx_after["total_indexed_vectors"] == vectors_before

            # Persisted segment includes AI visual evidence AND mirrored indicator
            matches = client.get(f"/v1/videos/{query_id}/matches", headers=headers).json()["data"]
            assert matches["total_matches"] == 1
            seg = matches["matches"][0]["segments"][0]
            assert "mirrored" in seg["transformation_indicators"]
            ev_cats = {ev["evidence_category"] for ev in seg["evidence"]}
            assert "ai_visual" in ev_cats
            assert "temporal_sequence" in ev_cats
    finally:
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()


def test_match_segments_retry_after_cancelled(
    api_client: TestClient,
    engine_runtime: EngineRuntime,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    """Retrying a CANCELLED match_segments job spawns a fresh job that completes cleanly."""
    ref_mp4 = _encode_synthetic_video(
        tmp_path / "retry_ref.mp4", duration_sec=6.0, variant="reference", wav_path=None
    )
    ref_id = _import_and_prepare_video(
        api_client,
        auth_headers,
        path=ref_mp4,
        role="reference",
        display_name="Retry Ref",
        extract_audio=False,
    )
    query_copy = tmp_path / "retry_query.mp4"
    query_copy.write_bytes(ref_mp4.read_bytes())
    query_id = _import_and_prepare_video(
        api_client,
        auth_headers,
        path=query_copy,
        role="query",
        display_name="Retry Query",
        extract_audio=False,
    )

    # Create a CANCELLED match_segments job in SQLite and exercise POST /v1/jobs/{id}/retry
    with engine_runtime.session_factory() as session:
        job = engine_runtime.job_manager.create_job(
            session,
            job_type=JobType.ANALYZE_VIDEO,
            profile=ProcessingProfile.BALANCED,
            correlation_id="corr-retry-m7",
            video_id=query_id,
            config={
                "task": "match_segments",
                "video_id": query_id,
                "collection_id": None,
                "enable_mirror": True,
                "enable_crop": True,
                "enable_border_trim": True,
                "include_audio": False,
                "max_references": 20,
            },
            initial_message="Queued test match job.",
        )
        engine_runtime.job_manager.transition(
            session,
            job.id,
            JobStatus.CANCELLED,
            message="Simulated cancellation for retry test.",
        )
        cancelled_job_id = job.id

    retry_resp = api_client.post(f"/v1/jobs/{cancelled_job_id}/retry", headers=auth_headers)
    assert retry_resp.status_code == 200, retry_resp.text
    retry_job_id = str(retry_resp.json()["data"]["job"]["id"])
    assert retry_job_id != cancelled_job_id

    done = _wait_for_job(api_client, auth_headers, retry_job_id)
    assert done["status"] == "COMPLETED", done

    matches = api_client.get(f"/v1/videos/{query_id}/matches", headers=auth_headers).json()["data"]
    assert matches["total_matches"] == 1
    assert matches["matches"][0]["reference_video_id"] == ref_id
