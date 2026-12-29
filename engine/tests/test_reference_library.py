"""Offline deterministic tests for M5 Reference Library: USearch index, collections & search."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import onnx
import pytest
from fastapi.testclient import TestClient
from onnx import TensorProto, helper, numpy_helper

from kakapo_vg_engine.api.app import create_engine_app
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.indexing.backend import USearchBackend
from kakapo_vg_engine.security.auth import TOKEN_HEADER
from kakapo_vg_engine.vision.model_manager import ModelCatalogEntry, compute_sha256_file

AUTH_TOKEN = "c" * 64


def _build_synthetic_vision_onnx(target_path: Path, dim: int = 32) -> str:
    rng = np.random.default_rng(seed=202605)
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
        name="kakapo_m5_synthetic_vision",
        inputs=[x_input],
        outputs=[y_output],
        initializer=[shape_init, proj_init],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    onnx.save(model, str(target_path))
    return compute_sha256_file(target_path)


def _create_ffmpeg_clip(output_path: Path, filter_expr: str, duration: float = 2.0) -> Path:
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
    client: TestClient, headers: dict[str, str], job_id: str, timeout_sec: float = 30.0
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        job_data = resp.json()["data"]
        if job_data["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return job_data
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_sec}s.")


def test_usearch_backend_upsert_remove_search_and_save_load(tmp_path: Path) -> None:
    backend = USearchBackend(ndim=4)
    assert backend.size() == 0
    assert backend.search_batch(np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), 3) == [[]]

    vecs = np.array(
        [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ],
        dtype=np.float32,
    )
    backend.add_batch([101, 202, 303], vecs)
    assert backend.size() == 3
    assert backend.contains(202)
    assert backend.all_keys() == {101, 202, 303}

    # Upsert replaces duplicate key cleanly
    backend.add_batch([202], np.array([[0.0, 0.0, 0.0, 1.0]], dtype=np.float32))
    assert backend.size() == 3

    hits = backend.search_batch(
        np.array([[0.0, 0.0, 0.0, 1.0], [1.0, 0.0, 0.0, 0.0]], dtype=np.float32),
        top_k=2,
    )
    assert hits[0][0].vector_key == 202
    assert hits[0][0].cosine_similarity >= 0.999
    assert hits[1][0].vector_key == 101
    assert hits[1][0].cosine_similarity >= 0.999

    # Persist, close, and restore cleanly
    idx_file = tmp_path / "sample.usearch"
    backend.save(idx_file)
    backend.close()

    restored = USearchBackend.load(idx_file)
    assert restored.size() == 3
    assert restored.remove_keys([303]) == 1
    assert restored.size() == 2
    assert not restored.contains(303)
    restored.close()


def test_reference_collections_crud_membership_and_duplicate_filtering(tmp_path: Path) -> None:
    config = EngineConfig(
        data_dir=tmp_path / "col-data",
        auth_token=AUTH_TOKEN,
        allow_test_client=True,
    )
    runtime = create_engine_app(config)
    headers = {TOKEN_HEADER: AUTH_TOKEN}

    try:
        with TestClient(runtime.app) as client:
            clip_a = _create_ffmpeg_clip(tmp_path / "clip_a.mp4", "testsrc2=size=320x240:rate=15")
            clip_a_dup = tmp_path / "clip_a_copy.mp4"
            shutil.copyfile(clip_a, clip_a_dup)
            clip_b = _create_ffmpeg_clip(
                tmp_path / "clip_b.mp4", "color=c=blue:size=320x240:rate=15"
            )

            vid_a = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(clip_a), "role": "reference"},
            ).json()["data"]["video"]["id"]
            vid_a_dup = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(clip_a_dup), "role": "reference"},
            ).json()["data"]["video"]["id"]
            vid_b = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(clip_b), "role": "reference"},
            ).json()["data"]["video"]["id"]

            # Create collection & reject case-insensitive duplicate name
            col_resp = client.post(
                "/v1/collections",
                headers=headers,
                json={"name": "Studio Originals", "description": "Owned master clips"},
            )
            assert col_resp.status_code == 200
            col_id = col_resp.json()["data"]["id"]

            dup_col = client.post(
                "/v1/collections",
                headers=headers,
                json={"name": "studio originals"},
            )
            assert dup_col.status_code == 409

            # Rename collection
            ren_resp = client.patch(
                f"/v1/collections/{col_id}",
                headers=headers,
                json={"name": "Owned Masters"},
            )
            assert ren_resp.status_code == 200
            assert ren_resp.json()["data"]["name"] == "Owned Masters"

            # Assign video A and verify filtered listing & collection badge enrichment
            add_resp = client.post(
                f"/v1/collections/{col_id}/videos",
                headers=headers,
                json={"video_id": vid_a},
            )
            assert add_resp.status_code == 200

            filtered = client.get(
                f"/v1/videos?collection_id={col_id}", headers=headers
            ).json()["data"]
            assert filtered["total"] == 1
            assert filtered["items"][0]["id"] == vid_a
            assert filtered["items"][0]["collections"][0]["name"] == "Owned Masters"

            # Duplicates-only filter returns vid_a and vid_a_dup, excluding vid_b
            dups = client.get("/v1/videos?duplicates_only=true", headers=headers).json()["data"]
            dup_ids = {item["id"] for item in dups["items"]}
            assert dup_ids == {vid_a, vid_a_dup}
            assert vid_b not in dup_ids

            # Deleting collection preserves all video records
            del_col = client.delete(f"/v1/collections/{col_id}", headers=headers)
            assert del_col.status_code == 200
            assert del_col.json()["data"]["videos_preserved"] is True

            all_vids = client.get("/v1/videos", headers=headers).json()["data"]
            assert all_vids["total"] == 3
    finally:
        runtime.model_manager.shutdown()
        runtime.job_worker.shutdown(wait=True)
        runtime.index_manager.close()
        runtime.db_engine.dispose()


def test_incremental_indexing_multi_reference_search_corruption_and_rebuild(
    tmp_path: Path,
) -> None:
    synth_onnx = tmp_path / "m5_vision.onnx"
    expected_sha = _build_synthetic_vision_onnx(synth_onnx, dim=32)

    catalog = (
        ModelCatalogEntry(
            model_key="test-m5-vision",
            display_name="Test M5 Vision",
            modality="visual",
            license_spdx="Apache-2.0",
            commercial_allowed=True,
            embedding_dim=32,
            description="Deterministic offline ONNX vision model for M5 library indexing.",
            version_tag="v1",
            format="onnx_fp32",
            file_relative_path="test-m5-vision/v1/model.onnx",
            file_size_bytes=synth_onnx.stat().st_size,
            expected_sha256=expected_sha,
            download_url="https://huggingface.co/test/m5_vision.onnx",
            preprocess_profile="clip",
            recommended=True,
        ),
    )

    config = EngineConfig(
        data_dir=tmp_path / "m5-data",
        auth_token=AUTH_TOKEN,
        allow_test_client=True,
    )
    runtime = create_engine_app(config, model_catalog=catalog)
    headers = {TOKEN_HEADER: AUTH_TOKEN}

    try:
        with TestClient(runtime.app) as client:
            # 1. Import & activate synthetic ONNX model offline
            mv_id = client.get("/v1/models", headers=headers).json()["data"]["items"][0]["id"]
            imp_m = client.post(
                f"/v1/models/{mv_id}/import",
                headers=headers,
                json={"source_path": str(synth_onnx)},
            )
            assert imp_m.status_code == 200
            assert imp_m.json()["data"]["is_active"] is True

            # 2. Generate 3 distinct reference clips + 1 resized/re-encoded query copy of ref_match
            ref_match_file = _create_ffmpeg_clip(
                tmp_path / "ref_match.mp4", "testsrc2=size=320x240:rate=15"
            )
            ref_other_1_file = _create_ffmpeg_clip(
                tmp_path / "ref_other_1.mp4",
                "color=c=0x102090:size=320x240:rate=15,drawbox=x=20:y=20:w=280:h=70:color=yellow@1.0:t=fill",
            )
            ref_other_2_file = _create_ffmpeg_clip(
                tmp_path / "ref_other_2.mp4",
                "color=c=0x106020:size=320x240:rate=15,drawbox=x=100:y=10:w=120:h=220:color=red@1.0:t=fill",
            )
            query_resized_file = _create_ffmpeg_clip(
                tmp_path / "query_resized.mp4",
                "testsrc2=size=480x360:rate=15,eq=brightness=0.04",
            )

            def _import(path: Path, role: str, name: str) -> str:
                r = client.post(
                    "/v1/videos/import",
                    headers=headers,
                    json={"source_path": str(path), "role": role, "display_name": name},
                )
                assert r.status_code == 200
                return str(r.json()["data"]["video"]["id"])

            ref_match = _import(ref_match_file, "reference", "Ref Match Source")
            ref_other_1 = _import(ref_other_1_file, "reference", "Ref Unrelated Blue")
            ref_other_2 = _import(ref_other_2_file, "reference", "Ref Unrelated Green")
            query_vid = _import(query_resized_file, "query", "Draft Resized Cut")

            # 3. Extract frames on all 3 references -> auto-embeds AND auto-indexes into USearch!
            for vid in (ref_match, ref_other_1, ref_other_2, query_vid):
                ex = client.post(
                    f"/v1/videos/{vid}/extract-frames",
                    headers=headers,
                    json={"extraction_mode": "fixed", "interval_seconds": 1.0},
                )
                assert ex.status_code == 200
                done = _wait_for_job(client, headers, ex.json()["data"]["id"])
                assert done["status"] == "COMPLETED"

            # Verify live index health, dashboard counts, and storage telemetry
            idx_status = client.get("/v1/index/status", headers=headers).json()["data"]
            assert idx_status["health"] == "healthy"
            assert idx_status["indexed_reference_videos"] == 3
            assert idx_status["total_reference_videos"] == 3
            assert idx_status["total_indexed_vectors"] >= 6
            active_idx_rel = idx_status["active_index"]["relative_path"]

            dash = client.get("/v1/dashboard/stats", headers=headers).json()["data"]
            assert dash["index_health"] == "healthy"
            assert dash["indexed_reference_count"] == 3
            assert dash["indexed_vector_count"] == idx_status["total_indexed_vectors"]

            storage = client.get("/v1/storage/summary", headers=headers).json()["data"]
            assert storage["indexes_bytes"] > 0
            assert storage["indexed_vector_count"] == idx_status["total_indexed_vectors"]

            # 4. Incremental indexing skip: calling /index without force skips unchanged vectors
            inc_resp = client.post(
                f"/v1/videos/{ref_match}/index",
                headers=headers,
                json={"force": False},
            )
            assert inc_resp.status_code == 200
            inc_job = _wait_for_job(client, headers, inc_resp.json()["data"]["id"])
            assert inc_job["status"] == "COMPLETED"
            completed_ev = inc_job["events"][-1]
            assert completed_ev["details"]["skipped_unchanged"] is True

            # 5. Organize into Collections & verify multi-reference USearch search + scoping
            col_target = client.post(
                "/v1/collections",
                headers=headers,
                json={"name": "Target Footage"},
            ).json()["data"]["id"]
            col_other = client.post(
                "/v1/collections",
                headers=headers,
                json={"name": "Unrelated Clips"},
            ).json()["data"]["id"]
            assert (
                client.post(
                    f"/v1/collections/{col_target}/videos",
                    headers=headers,
                    json={"video_id": ref_match},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/v1/collections/{col_other}/videos",
                    headers=headers,
                    json={"video_id": ref_other_1},
                ).status_code
                == 200
            )

            # Full library search ranks ref_match #1 via USearch
            lib_search = client.post(
                "/v1/library/search",
                headers=headers,
                json={"query_video_id": query_vid},
            )
            assert lib_search.status_code == 200
            s_data = lib_search.json()["data"]
            assert s_data["search_mode"] == "vector_index"
            assert s_data["searched_reference_count"] == 3
            assert s_data["indexed_reference_count"] == 3
            assert len(s_data["matches"]) >= 1
            assert s_data["matches"][0]["reference_video_id"] == ref_match
            assert s_data["matches"][0]["max_clip_cosine"] >= 0.90
            assert s_data["matches"][0]["collections"][0]["name"] == "Target Footage"
            assert len(s_data["matches"][0]["top_pairs"]) >= 1

            # Collection-scoped search strictly respects membership
            scoped_other = client.post(
                "/v1/library/search",
                headers=headers,
                json={"query_video_id": query_vid, "collection_id": col_other},
            ).json()["data"]
            assert scoped_other["searched_reference_count"] == 1
            assert all(m["reference_video_id"] != ref_match for m in scoped_other["matches"])

            scoped_target = client.post(
                "/v1/library/search",
                headers=headers,
                json={"query_video_id": query_vid, "collection_id": col_target},
            ).json()["data"]
            assert scoped_target["searched_reference_count"] == 1
            assert scoped_target["matches"][0]["reference_video_id"] == ref_match

            # 6. Verify integrity & create verified index backup
            verify_ok = client.post("/v1/index/verify", headers=headers).json()["data"]
            assert verify_ok["healthy"] is True
            assert verify_ok["checksum_valid"] is True
            assert verify_ok["missing_key_count"] == 0
            assert verify_ok["orphan_key_count"] == 0

            backup_resp = client.post("/v1/index/backup", headers=headers)
            assert backup_resp.status_code == 200
            backup_data = backup_resp.json()["data"]
            assert Path(backup_data["backup_path"]).is_file()
            assert Path(backup_data["manifest_path"]).is_file()
            assert compute_sha256_file(Path(backup_data["backup_path"])) == backup_data[
                "checksum_sha256"
            ]

            # 7. Corrupt index file on disk -> detect corruption, block backup, recover via Rebuild
            index_file = config.artifacts_dir / active_idx_rel
            corrupted_bytes = bytearray(index_file.read_bytes())
            corrupted_bytes[0] ^= 0xFF
            index_file.write_bytes(bytes(corrupted_bytes))

            verify_bad = client.post("/v1/index/verify", headers=headers).json()["data"]
            assert verify_bad["healthy"] is False
            assert verify_bad["checksum_valid"] is False
            assert verify_bad["status"] == "corrupted"

            bad_backup = client.post("/v1/index/backup", headers=headers)
            assert bad_backup.status_code == 409
            assert bad_backup.json()["error"]["code"] == "INDEX_CORRUPTED"

            # Rebuild recovers cleanly from persisted .bin embeddings without losing videos
            rebuild_resp = client.post(
                "/v1/index/rebuild",
                headers=headers,
                json={"embed_missing": False},
            )
            assert rebuild_resp.status_code == 200
            rebuild_job = _wait_for_job(client, headers, rebuild_resp.json()["data"]["id"])
            assert rebuild_job["status"] == "COMPLETED"

            verify_recovered = client.post("/v1/index/verify", headers=headers).json()["data"]
            assert verify_recovered["healthy"] is True
            assert verify_recovered["actual_vector_count"] == verify_ok["actual_vector_count"]

            post_rebuild_search = client.post(
                "/v1/library/search",
                headers=headers,
                json={"query_video_id": query_vid},
            ).json()["data"]
            assert post_rebuild_search["matches"][0]["reference_video_id"] == ref_match

            # 8. Deleting a reference video cleanly purges its vectors from USearch
            before_count = verify_recovered["actual_vector_count"]
            del_ref = client.delete(f"/v1/videos/{ref_match}", headers=headers)
            assert del_ref.status_code == 200

            verify_after_del = client.post("/v1/index/verify", headers=headers).json()["data"]
            assert verify_after_del["healthy"] is True
            assert verify_after_del["actual_vector_count"] < before_count
            assert verify_after_del["orphan_key_count"] == 0

            after_del_search = client.post(
                "/v1/library/search",
                headers=headers,
                json={"query_video_id": query_vid},
            ).json()["data"]
            assert all(m["reference_video_id"] != ref_match for m in after_del_search["matches"])
    finally:
        runtime.model_manager.shutdown()
        runtime.job_worker.shutdown(wait=True)
        runtime.index_manager.close()
        runtime.db_engine.dispose()
