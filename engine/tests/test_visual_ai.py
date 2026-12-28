"""Offline deterministic tests for M4 Visual AI: perceptual hashing, ONNX models & similarity."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import cv2
import httpx
import numpy as np
import onnx
import pytest
from fastapi.testclient import TestClient
from onnx import TensorProto, helper, numpy_helper

from kakapo_vg_engine.api.app import create_engine_app
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.db.models import FrameEmbedding, ModelVersion
from kakapo_vg_engine.security.auth import TOKEN_HEADER
from kakapo_vg_engine.vision.model_manager import (
    ModelCatalogEntry,
    ModelManagerError,
    _enforce_https_allowlist,
    compute_sha256_file,
    seed_model_catalog,
)
from kakapo_vg_engine.vision.perceptual import (
    compute_frame_fingerprint,
    dhash_similarity,
    hamming_distance_hex,
    histogram_cosine_similarity,
    phash_similarity,
)

AUTH_TOKEN = "b" * 64


def _build_synthetic_vision_onnx(target_path: Path, dim: int = 32) -> str:
    """Build a tiny, spatially discriminative ONNX vision graph offline (224x224 -> dim)."""
    rng = np.random.default_rng(seed=202604)
    # Pool [B, 3, 224, 224] -> [B, 3, 4, 4] -> flatten [B, 48] -> project [B, dim]
    proj_raw = rng.standard_normal((48, dim)).astype(np.float32)
    # Orthonormalize columns so distinct spatial patches separate cleanly
    q_mat, _ = np.linalg.qr(proj_raw)
    proj = np.ascontiguousarray(q_mat[:, :dim], dtype=np.float32)

    x_input = helper.make_tensor_value_info(
        "pixel_values", TensorProto.FLOAT, ["batch", 3, 224, 224]
    )
    y_output = helper.make_tensor_value_info("image_embeds", TensorProto.FLOAT, ["batch", dim])

    shape_init = numpy_helper.from_array(np.array([-1, 48], dtype=np.int64), name="flat_shape")
    proj_init = numpy_helper.from_array(proj, name="proj_weight")

    pool_node = helper.make_node(
        "AveragePool",
        inputs=["pixel_values"],
        outputs=["pooled"],
        kernel_shape=[56, 56],
        strides=[56, 56],
    )
    reshape_node = helper.make_node(
        "Reshape",
        inputs=["pooled", "flat_shape"],
        outputs=["flattened"],
    )
    matmul_node = helper.make_node(
        "MatMul",
        inputs=["flattened", "proj_weight"],
        outputs=["image_embeds"],
    )

    graph = helper.make_graph(
        nodes=[pool_node, reshape_node, matmul_node],
        name="kakapo_synthetic_vision_encoder",
        inputs=[x_input],
        outputs=[y_output],
        initializer=[shape_init, proj_init],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    onnx.save(model, str(target_path))
    return compute_sha256_file(target_path)


def _create_ffmpeg_clip(output_path: Path, filter_expr: str, duration: float = 2.5) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed in test environment")
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        filter_expr,
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"FFmpeg clip generation failed: {proc.stderr}"
    return output_path


def _wait_for_job(
    client: TestClient, headers: dict[str, str], job_id: str, timeout_sec: float = 25.0
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        job_data = resp.json()["data"]
        if job_data["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return job_data
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not reach a terminal state within {timeout_sec}s.")


def test_perceptual_hashes_and_hsv_detect_similarity_and_separate_distinct_frames(
    tmp_path: Path,
) -> None:
    # Rich structured Frame A: quadrants + gradient + geometric shape
    img_a = np.zeros((240, 320, 3), dtype=np.uint8)
    img_a[:120, :160] = (30, 80, 210)
    img_a[:120, 160:] = (200, 170, 40)
    img_a[120:, :160] = (50, 180, 60)
    img_a[120:, 160:] = (40, 40, 60)
    cv2.circle(img_a, (160, 120), 48, (245, 245, 245), -1)

    # Frame A resized + mildly brightened + JPEG re-encoded
    img_a_mod = cv2.resize(img_a, (480, 360), interpolation=cv2.INTER_CUBIC)
    img_a_mod = np.clip(img_a_mod.astype(np.int16) + 12, 0, 255).astype(np.uint8)

    # Frame B completely distinct visual layout & palette
    img_b = np.full((240, 320, 3), (25, 20, 30), dtype=np.uint8)
    for y in range(0, 240, 24):
        cv2.line(img_b, (0, y), (320, 240 - y), (220, 40, 190), 6)
    cv2.rectangle(img_b, (20, 20), (100, 220), (240, 230, 10), -1)

    path_a = tmp_path / "frame_a.jpg"
    path_a_mod = tmp_path / "frame_a_mod.jpg"
    path_b = tmp_path / "frame_b.jpg"
    cv2.imwrite(str(path_a), img_a, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    cv2.imwrite(str(path_a_mod), img_a_mod, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
    cv2.imwrite(str(path_b), img_b, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

    fp_a = compute_frame_fingerprint("f-a", path_a)
    fp_a_mod = compute_frame_fingerprint("f-a-mod", path_a_mod)
    fp_b = compute_frame_fingerprint("f-b", path_b)

    assert len(fp_a.phash_hex) == 16
    assert len(fp_a.dhash_hex) == 16
    assert len(fp_a.color_hist_blob) == 128 * 4

    # Exact identity
    assert hamming_distance_hex(fp_a.phash_hex, fp_a.phash_hex) == 0
    assert phash_similarity(fp_a.phash_hex, fp_a.phash_hex) == 1.0
    assert dhash_similarity(fp_a.dhash_hex, fp_a.dhash_hex) == 1.0
    assert histogram_cosine_similarity(fp_a.color_hist_blob, fp_a.color_hist_blob) == pytest.approx(
        1.0, abs=1e-4
    )

    # Resized + brightened + JPEG re-encoded copy stays highly similar
    sim_p_mod = phash_similarity(fp_a.phash_hex, fp_a_mod.phash_hex)
    sim_d_mod = dhash_similarity(fp_a.dhash_hex, fp_a_mod.dhash_hex)
    sim_h_mod = histogram_cosine_similarity(fp_a.color_hist_blob, fp_a_mod.color_hist_blob)
    assert sim_p_mod >= 0.85
    assert sim_d_mod >= 0.85
    assert sim_h_mod is not None and sim_h_mod >= 0.70

    # Visually distinct Frame B separates cleanly
    sim_p_diff = phash_similarity(fp_a.phash_hex, fp_b.phash_hex)
    sim_d_diff = dhash_similarity(fp_a.dhash_hex, fp_b.dhash_hex)
    assert sim_p_diff < sim_p_mod - 0.15
    assert sim_d_diff < sim_d_mod - 0.15


def test_model_download_https_allowlist_and_startup_recovery(tmp_path: Path) -> None:
    # Verify SSRF/protocol protection on redirect allowlist
    _enforce_https_allowlist(httpx.Request("GET", "https://huggingface.co/model.onnx"))
    _enforce_https_allowlist(httpx.Request("GET", "https://cas-bridge.xethub.hf.co/blob"))

    with pytest.raises(ModelManagerError, match="non-HTTPS"):
        _enforce_https_allowlist(httpx.Request("GET", "http://huggingface.co/model.onnx"))
    with pytest.raises(ModelManagerError, match="untrusted"):
        _enforce_https_allowlist(httpx.Request("GET", "https://evil.example.com/model.onnx"))

    # Verify startup recovery cleans partial downloads and resets stuck 'downloading' state
    synth_onnx = tmp_path / "source_model.onnx"
    expected_sha = _build_synthetic_vision_onnx(synth_onnx, dim=32)
    catalog = (
        ModelCatalogEntry(
            model_key="test-vision-tiny",
            display_name="Test Vision Tiny",
            modality="visual",
            license_spdx="Apache-2.0",
            commercial_allowed=True,
            embedding_dim=32,
            description="Synthetic offline ONNX model for deterministic tests.",
            version_tag="v1",
            format="onnx_fp32",
            file_relative_path="test-vision-tiny/v1/model.onnx",
            file_size_bytes=synth_onnx.stat().st_size,
            expected_sha256=expected_sha,
            download_url="https://huggingface.co/test/model.onnx",
            preprocess_profile="siglip",
            recommended=True,
        ),
    )

    config = EngineConfig(
        data_dir=tmp_path / "data",
        auth_token=AUTH_TOKEN,
        allow_test_client=True,
    )
    runtime = create_engine_app(config, model_catalog=catalog)

    # Simulate an unclean crash mid-download leaving a .part file and DB status='downloading'
    part_path = config.models_dir / "test-vision-tiny" / "v1" / "model.onnx.part"
    part_path.parent.mkdir(parents=True, exist_ok=True)
    part_path.write_bytes(b"partial-bytes")

    with runtime.session_factory() as session:
        ver = session.query(ModelVersion).first()
        assert ver is not None
        ver.install_status = "downloading"
        session.commit()

        seed_model_catalog(session, config.models_dir, catalog=catalog)
        session.refresh(ver)
        assert ver.install_status == "not_installed"
        assert not part_path.exists()

    runtime.job_worker.shutdown(wait=True)
    runtime.db_engine.dispose()


def test_end_to_end_visual_ai_models_embeddings_and_pairwise_comparison(tmp_path: Path) -> None:
    synth_onnx = tmp_path / "synthetic_vision.onnx"
    expected_sha = _build_synthetic_vision_onnx(synth_onnx, dim=32)
    tampered_onnx = tmp_path / "tampered.onnx"
    tampered_bytes = bytearray(synth_onnx.read_bytes())
    tampered_bytes[-1] ^= 0xFF
    tampered_onnx.write_bytes(bytes(tampered_bytes))
    bad_ext = tmp_path / "not_onnx.pt"
    bad_ext.write_bytes(b"pickle-forbidden")

    catalog = (
        ModelCatalogEntry(
            model_key="test-vision-tiny",
            display_name="Test Vision Tiny",
            modality="visual",
            license_spdx="Apache-2.0",
            commercial_allowed=True,
            embedding_dim=32,
            description="Synthetic offline ONNX model for deterministic tests.",
            version_tag="v1",
            format="onnx_fp32",
            file_relative_path="test-vision-tiny/v1/model.onnx",
            file_size_bytes=synth_onnx.stat().st_size,
            expected_sha256=expected_sha,
            download_url="https://huggingface.co/test/model.onnx",
            preprocess_profile="clip",
            recommended=True,
        ),
    )

    config = EngineConfig(
        data_dir=tmp_path / "engine-data",
        auth_token=AUTH_TOKEN,
        allow_test_client=True,
    )
    runtime = create_engine_app(config, model_catalog=catalog)
    headers = {TOKEN_HEADER: AUTH_TOKEN}

    try:
        with TestClient(runtime.app) as client:
            # 1. Verify catalog seeded & zero models auto-downloaded
            models_resp = client.get("/v1/models", headers=headers)
            assert models_resp.status_code == 200
            models_data = models_resp.json()["data"]
            assert len(models_data["items"]) == 1
            mv_id = models_data["items"][0]["id"]
            assert models_data["items"][0]["install_status"] == "not_installed"
            assert models_data["onnxruntime_installed"] is True
            assert "CPUExecutionProvider" in models_data["available_execution_providers"]

            # 2. Reject tampered SHA-256 and non-.onnx file on air-gapped import
            bad_ext_resp = client.post(
                f"/v1/models/{mv_id}/import",
                headers=headers,
                json={"source_path": str(bad_ext)},
            )
            assert bad_ext_resp.status_code == 400
            assert bad_ext_resp.json()["error"]["code"] == "INVALID_MODEL_FORMAT"

            tampered_resp = client.post(
                f"/v1/models/{mv_id}/import",
                headers=headers,
                json={"source_path": str(tampered_onnx)},
            )
            assert tampered_resp.status_code == 422
            assert tampered_resp.json()["error"]["code"] == "MODEL_CHECKSUM_MISMATCH"

            # 3. Generate 3 synthetic local videos: original, resized/re-encoded copy, and unrelated
            clip_orig = _create_ffmpeg_clip(
                tmp_path / "original.mp4", "testsrc2=size=320x240:rate=15"
            )
            clip_resized = _create_ffmpeg_clip(
                tmp_path / "resized_copy.mp4",
                "testsrc2=size=480x360:rate=15,eq=brightness=0.05",
            )
            clip_unrelated = _create_ffmpeg_clip(
                tmp_path / "unrelated.mp4",
                "color=c=0x102090:size=320x240:rate=15,drawbox=x=40:y=40:w=240:h=80:color=yellow@1.0:t=fill",
            )

            def _import_clip(path: Path, role: str) -> str:
                r = client.post(
                    "/v1/videos/import",
                    headers=headers,
                    json={"source_path": str(path), "role": role, "profile": "balanced"},
                )
                assert r.status_code == 200
                return str(r.json()["data"]["video"]["id"])

            vid_orig = _import_clip(clip_orig, "reference")
            vid_resized = _import_clip(clip_resized, "query")
            vid_unrelated = _import_clip(clip_unrelated, "query")

            # 4. Extract frames BEFORE model install -> perceptual fingerprints auto-computed!
            for vid in (vid_orig, vid_resized):
                ex = client.post(
                    f"/v1/videos/{vid}/extract-frames",
                    headers=headers,
                    json={"extraction_mode": "fixed", "interval_seconds": 1.0},
                )
                assert ex.status_code == 200
                done = _wait_for_job(client, headers, ex.json()["data"]["id"])
                assert done["status"] == "COMPLETED"

            v_detail = client.get(f"/v1/videos/{vid_orig}", headers=headers).json()["data"]
            assert v_detail["extracted_frame_count"] >= 2
            assert v_detail["fingerprint_count"] == v_detail["extracted_frame_count"]
            assert v_detail["embedding_count"] == 0

            # Pairwise compare without ONNX model works via perceptual layer & discloses status
            cmp_no_ai = client.post(
                "/v1/videos/compare",
                headers=headers,
                json={"query_video_id": vid_resized, "target_video_id": vid_orig},
            )
            assert cmp_no_ai.status_code == 200
            cmp_no_ai_data = cmp_no_ai.json()["data"]
            assert cmp_no_ai_data["embedding_layer_status"] == "unavailable_no_model"
            assert cmp_no_ai_data["summary"]["exact_file_match"] is False
            assert cmp_no_ai_data["summary"]["max_phash_similarity"] >= 0.80

            # 5. Air-gapped import of verified synthetic ONNX model -> auto-activated
            imp_resp = client.post(
                f"/v1/models/{mv_id}/import",
                headers=headers,
                json={"source_path": str(synth_onnx)},
            )
            assert imp_resp.status_code == 200
            imp_data = imp_resp.json()["data"]
            assert imp_data["install_status"] == "installed"
            assert imp_data["verified_sha256"] == expected_sha
            assert imp_data["is_active"] is True

            # 6. Extract frames on clip_unrelated AFTER model install -> auto-generates embeddings!
            ex_unrel = client.post(
                f"/v1/videos/{vid_unrelated}/extract-frames",
                headers=headers,
                json={"extraction_mode": "fixed", "interval_seconds": 1.0},
            )
            assert ex_unrel.status_code == 200
            done_unrel = _wait_for_job(client, headers, ex_unrel.json()["data"]["id"])
            assert done_unrel["status"] == "COMPLETED"
            assert any(
                ev["to_status"] == "GENERATING_EMBEDDINGS" for ev in done_unrel["events"]
            )

            # 7. Run explicit on-demand /embed for original & resized copy
            for vid in (vid_orig, vid_resized):
                emb_resp = client.post(f"/v1/videos/{vid}/embed", headers=headers, json={})
                assert emb_resp.status_code == 200
                emb_job = _wait_for_job(client, headers, emb_resp.json()["data"]["id"])
                assert emb_job["status"] == "COMPLETED"

            # Verify binary .bin storage (not JSON in SQLite) & enriched video DTOs
            bin_path = config.artifacts_dir / "embeddings" / vid_orig / f"{mv_id}.bin"
            assert bin_path.is_file()
            with runtime.session_factory() as session:
                emb_rows = session.query(FrameEmbedding).all()
                assert len(emb_rows) >= 6
                orig_detail = client.get(f"/v1/videos/{vid_orig}", headers=headers).json()["data"]
                assert orig_detail["embedding_count"] == orig_detail["extracted_frame_count"]
                assert "test-vision-tiny" in str(orig_detail["embedded_model_key"])
                assert bin_path.stat().st_size == orig_detail["embedding_count"] * 32 * 4

            # Verify storage telemetry includes models_bytes & embeddings_bytes
            storage = client.get("/v1/storage/summary", headers=headers).json()["data"]
            assert storage["models_bytes"] >= synth_onnx.stat().st_size
            assert storage["embeddings_bytes"] > 0
            assert storage["embedding_count"] >= 6

            # 8. Pairwise comparison WITH ONNX embeddings: matching pair >> unrelated pair
            cmp_match = client.post(
                "/v1/videos/compare",
                headers=headers,
                json={"query_video_id": vid_resized, "target_video_id": vid_orig},
            )
            assert cmp_match.status_code == 200
            match_data = cmp_match.json()["data"]
            assert match_data["embedding_layer_status"] == "used"
            assert match_data["embedding_model_key"] == "test-vision-tiny"
            assert match_data["summary"]["exact_file_match"] is False
            assert match_data["summary"]["max_clip_cosine"] >= 0.90
            assert match_data["summary"]["max_phash_similarity"] >= 0.80
            assert len(match_data["pairs"]) >= 1
            assert any("ai_visual" in p["signals"] for p in match_data["pairs"])

            cmp_unrel = client.post(
                "/v1/videos/compare",
                headers=headers,
                json={"query_video_id": vid_unrelated, "target_video_id": vid_orig},
            )
            assert cmp_unrel.status_code == 200
            unrel_data = cmp_unrel.json()["data"]
            assert unrel_data["embedding_layer_status"] == "used"
            assert (
                unrel_data["summary"]["max_clip_cosine"]
                < match_data["summary"]["max_clip_cosine"] - 0.15
            )

            # Reject self-comparison cleanly
            same_resp = client.post(
                "/v1/videos/compare",
                headers=headers,
                json={"query_video_id": vid_orig, "target_video_id": vid_orig},
            )
            assert same_resp.status_code == 400
            assert same_resp.json()["error"]["code"] == "SAME_VIDEO_COMPARISON"

            # 9. Deleting model weights preserves DB FK integrity while freeing disk space
            del_model = client.delete(f"/v1/models/{mv_id}", headers=headers)
            assert del_model.status_code == 200
            assert del_model.json()["data"]["freed_bytes"] >= synth_onnx.stat().st_size
            after_models = client.get("/v1/models", headers=headers).json()["data"]
            assert after_models["items"][0]["install_status"] == "not_installed"

            # 10. Deleting a video removes its confined artifacts/embeddings/{video_id} directory
            del_vid = client.delete(f"/v1/videos/{vid_orig}", headers=headers)
            assert del_vid.status_code == 200
            assert not (config.artifacts_dir / "embeddings" / vid_orig).exists()
    finally:
        runtime.model_manager.shutdown()
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()
