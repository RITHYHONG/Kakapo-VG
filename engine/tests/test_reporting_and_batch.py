"""Offline deterministic tests for M8 Reporting: risk policy, PDF/MD export, notes & batch scan."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from kakapo_vg_engine.api.app import EngineRuntime
from kakapo_vg_engine.contracts.schemas import (
    JobStatus,
    JobType,
    MatchEvidenceDTO,
    MatchSegmentDTO,
    PersistedMatchDTO,
    ProcessingProfile,
    RiskCategory,
    VideoMetadataDTO,
    VideoRecordDTO,
    VideoRole,
)
from kakapo_vg_engine.reporting.risk import assess_video_risk
from tests.test_matching_benchmarks import (
    _REF_CHORDS,
    _UNRELATED_CHORDS,
    _encode_synthetic_video,
    _run_ffmpeg,
    _synth_wav,
)


def _wait_for_job(
    client: TestClient, headers: dict[str, str], job_id: str, timeout_sec: float = 60.0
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


def _sample_video_dto(
    *, frames: int = 10, audio_fps: int = 80, duration: float = 12.0
) -> VideoRecordDTO:
    return VideoRecordDTO(
        id="vid-policy-test",
        role=VideoRole.QUERY,
        display_name="Policy Test Clip",
        original_filename="policy_test.mp4",
        source_path="/Users/demo/Movies/policy_test.mp4",
        file_size_bytes=1_000_000,
        sha256_checksum="a" * 64,
        import_status="imported",
        indexing_status="not_indexed",
        created_at="2026-12-29T00:00:00Z",
        updated_at="2026-12-29T00:00:00Z",
        extracted_frame_count=frames,
        audio_fingerprint_count=audio_fps,
        audio_algorithm="chromaprint_fpcalc_v2" if audio_fps > 0 else None,
        metadata=VideoMetadataDTO(
            duration_seconds=duration,
            width=640,
            height=360,
            fps=24.0,
            video_codec="h264",
            audio_codec="aac" if audio_fps > 0 else None,
            stream_count=2 if audio_fps > 0 else 1,
            video_stream_count=1,
            audio_stream_count=1 if audio_fps > 0 else 0,
            has_audio=audio_fps > 0,
            extracted_at="2026-12-29T00:00:00Z",
        ),
    )


def _make_match(
    *,
    modality: str,
    duration: float,
    frames: int,
    confidence: float,
    ev_category: str = "temporal_sequence",
) -> PersistedMatchDTO:
    return PersistedMatchDTO(
        id="m-1",
        scan_job_id="j-1",
        query_video_id="vid-policy-test",
        reference_video_id="ref-1",
        reference_video_name="Ref One",
        risk_category=RiskCategory.MEDIUM,
        visual_similarity_score=confidence if modality != "audio" else None,
        audio_similarity_score=confidence if modality != "visual" else None,
        matched_duration_sec=duration,
        coverage_ratio=min(1.0, duration / 12.0),
        summary="Test match",
        created_at="2026-12-29T00:00:00Z",
        segments=[
            MatchSegmentDTO(
                id="s-1",
                modality=modality,
                query_start_sec=1.0,
                query_end_sec=1.0 + duration,
                ref_start_sec=0.0,
                ref_end_sec=duration,
                matched_duration_sec=duration,
                supporting_frame_count=frames,
                confidence_score=confidence,
                transformation_indicators=[],
                evidence=[
                    MatchEvidenceDTO(
                        id="e-1",
                        evidence_category=ev_category,
                        detection_method="test_method",
                        metric_name="score",
                        metric_value=confidence,
                        algorithm_version="test-v1",
                        explanation="Test evidence.",
                        limitations_note="Local only.",
                        created_at="2026-12-29T00:00:00Z",
                    )
                ],
                created_at="2026-12-29T00:00:00Z",
            )
        ],
    )


def test_risk_policy_matrix_covers_all_tiers_and_zero_reference_guard() -> None:
    vid = _sample_video_dto()

    # 1. Zero searched references -> REVIEW_REQUIRED (never false LOW!)
    zero_refs = assess_video_risk(
        video=vid,
        matches=[],
        references_searched_video=0,
        references_searched_audio=0,
        audio_checked=True,
    )
    assert zero_refs.overall_risk == RiskCategory.REVIEW_REQUIRED

    # 2. Incomplete video (0 frames, 0 audio fps) even with references -> REVIEW_REQUIRED
    unextracted = assess_video_risk(
        video=_sample_video_dto(frames=0, audio_fps=0),
        matches=[],
        references_searched_video=3,
        references_searched_audio=1,
        audio_checked=False,
    )
    assert unextracted.overall_risk == RiskCategory.REVIEW_REQUIRED

    # 3. >= 1 reference searched + analysis inputs + 0 matches -> LOW (never claims copyright-free)
    clean_low = assess_video_risk(
        video=vid,
        matches=[],
        references_searched_video=2,
        references_searched_audio=1,
        audio_checked=True,
    )
    assert clean_low.overall_risk == RiskCategory.LOW
    assert all("100% copyright-free" not in lim.lower() for lim in clean_low.limitations)
    assert any("local_only" in lim for lim in clean_low.limitations)

    # 4. Moderate match -> MEDIUM
    med = assess_video_risk(
        video=vid,
        matches=[_make_match(modality="visual", duration=2.5, frames=2, confidence=0.78)],
        references_searched_video=2,
        references_searched_audio=0,
        audio_checked=False,
    )
    assert med.overall_risk == RiskCategory.MEDIUM

    # 5. Short low-confidence segment -> REVIEW_REQUIRED
    ambig = assess_video_risk(
        video=vid,
        matches=[_make_match(modality="visual", duration=1.2, frames=2, confidence=0.66)],
        references_searched_video=2,
        references_searched_audio=0,
        audio_checked=False,
    )
    assert ambig.overall_risk == RiskCategory.REVIEW_REQUIRED

    # 6. Multimodal OR sustained visual OR exact file -> HIGH (even with user licensing attestation)
    mm_high = assess_video_risk(
        video=vid,
        matches=[_make_match(modality="multimodal", duration=3.0, frames=3, confidence=0.82)],
        references_searched_video=2,
        references_searched_audio=1,
        audio_checked=True,
        licensing_verified=True,
        licensing_note="Studio license #42",
    )
    assert mm_high.overall_risk == RiskCategory.HIGH
    assert mm_high.licensing_verified is True
    assert any("Studio license #42" in r for r in mm_high.rationale_bullets)

    exact_high = assess_video_risk(
        video=vid,
        matches=[
            _make_match(
                modality="visual",
                duration=1.0,
                frames=0,
                confidence=1.0,
                ev_category="exact_file",
            )
        ],
        references_searched_video=1,
        references_searched_audio=0,
    )
    assert exact_high.overall_risk == RiskCategory.HIGH


def test_review_notes_report_generation_pdf_markdown_and_delete(
    api_client: TestClient, auth_headers: dict[str, str], tmp_path: Path
) -> None:
    """E2E: review notes persistence -> ReportLab PDF + Markdown generation -> delete cleanup."""
    ref_wav = _synth_wav(tmp_path / "ref.wav", _REF_CHORDS, duration_sec=8.0)
    ref_mp4 = _encode_synthetic_video(
        tmp_path / "ref_master.mp4", duration_sec=8.0, variant="reference", wav_path=ref_wav
    )
    query_mp4 = tmp_path / "draft_mirrored.mp4"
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
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(query_mp4),
        ]
    )

    def _prep(path: Path, role: str, name: str) -> str:
        imp = api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={"source_path": str(path), "role": role, "display_name": name},
        )
        assert imp.status_code == 200
        vid_id = str(imp.json()["data"]["video"]["id"])
        ext = api_client.post(
            f"/v1/videos/{vid_id}/extract-frames",
            headers=auth_headers,
            json={"extraction_mode": "fixed", "interval_seconds": 1.0},
        )
        assert _wait_for_job(api_client, auth_headers, ext.json()["data"]["id"])["status"] == (
            "COMPLETED"
        )
        aud = api_client.post(
            f"/v1/videos/{vid_id}/analyze-audio",
            headers=auth_headers,
            json={"force": True},
        )
        assert _wait_for_job(api_client, auth_headers, aud.json()["data"]["id"])["status"] == (
            "COMPLETED"
        )
        return vid_id

    _prep(ref_mp4, "reference", "Studio <Master & Ref>")
    query_id = _prep(query_mp4, "query", "Draft <Cut & Review>")

    # Run M7 segment matching first
    mjob = api_client.post(
        f"/v1/videos/{query_id}/match-segments",
        headers=auth_headers,
        json={"enable_mirror": True, "include_audio": True},
    )
    assert _wait_for_job(api_client, auth_headers, mjob.json()["data"]["id"])["status"] == (
        "COMPLETED"
    )

    matches_data = api_client.get(f"/v1/videos/{query_id}/matches", headers=auth_headers).json()[
        "data"
    ]
    assert matches_data["total_matches"] == 1
    match_id = str(matches_data["matches"][0]["id"])

    # Persist manual review notes containing XML special chars (< & >) to verify safe PDF escaping
    note_text = "Cleared via <Studio & Partner License #2026-42>; mirrored B-roll confirmed."
    patch_note = api_client.patch(
        f"/v1/matches/{match_id}/review-notes",
        headers=auth_headers,
        json={"review_notes": note_text},
    )
    assert patch_note.status_code == 200, patch_note.text
    assert patch_note.json()["data"]["review_notes"] == note_text

    # Generate full Investigation Report (Markdown + ReportLab PDF with embedded frame previews)
    rjob = api_client.post(
        f"/v1/videos/{query_id}/reports",
        headers=auth_headers,
        json={
            "include_pdf": True,
            "licensing_verified": True,
            "licensing_note": "Invoice #2026-42",
        },
    )
    assert rjob.status_code == 200, rjob.text
    rjob_done = _wait_for_job(api_client, auth_headers, rjob.json()["data"]["id"])
    assert rjob_done["status"] == "COMPLETED", rjob_done

    event_states = [ev["to_status"] for ev in rjob_done["events"]]  # type: ignore[index]
    assert "GENERATING_REPORT" in event_states
    assert event_states[-1] == "COMPLETED"

    # List & inspect persisted report
    rep_list = api_client.get(
        f"/v1/reports?video_id={query_id}", headers=auth_headers
    ).json()["data"]
    assert rep_list["total"] == 1
    rep = rep_list["items"][0]
    report_id = str(rep["id"])
    assert rep["overall_risk"] == "HIGH"
    assert rep["scan_scope"] == "local_only"
    assert rep["audio_checked"] is True
    assert rep["licensing_verified"] is True
    assert rep["has_pdf"] is True
    assert rep["pdf_size_bytes"] > 2000
    assert note_text in rep["summary_markdown"]
    assert "Invoice #2026-42" in rep["summary_markdown"]
    assert "100% copyright-free" not in rep["summary_markdown"].lower()

    # Verify PDF artifact resolves strictly inside data_dir and has valid %PDF- magic header
    pdf_desc = api_client.get(
        f"/v1/reports/{report_id}/resolve-pdf", headers=auth_headers
    )
    assert pdf_desc.status_code == 200, pdf_desc.text
    pdf_path = Path(pdf_desc.json()["data"]["file_path"])
    assert pdf_path.is_file()
    raw_pdf = pdf_path.read_bytes()
    assert raw_pdf.startswith(b"%PDF-")
    assert b"%%EOF" in raw_pdf

    # Verify video detail & storage telemetry reflect report
    v_detail = api_client.get(f"/v1/videos/{query_id}", headers=auth_headers).json()["data"]
    assert v_detail["report_count"] == 1
    assert v_detail["latest_report_risk"] == "HIGH"

    storage = api_client.get("/v1/storage/summary", headers=auth_headers).json()["data"]
    assert storage["report_count"] == 1
    assert storage["reports_bytes"] >= len(raw_pdf)

    # Delete report -> removes DB record + PDF artifact without touching video or matches
    del_resp = api_client.delete(f"/v1/reports/{report_id}", headers=auth_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["data"]["pdf_deleted"] is True
    assert not pdf_path.exists()
    assert api_client.get(f"/v1/videos/{query_id}/matches", headers=auth_headers).json()["data"][
        "total_matches"
    ] == 1


def test_batch_scan_end_to_end_sequential_reports_and_retry(
    api_client: TestClient,
    engine_runtime: EngineRuntime,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    """E2E: sequential batch_analyze processes matching + clean clips into HIGH & LOW reports."""
    ref_wav = _synth_wav(tmp_path / "b_ref.wav", _REF_CHORDS, duration_sec=8.0)
    unrel_wav = _synth_wav(tmp_path / "b_unrel.wav", _UNRELATED_CHORDS, duration_sec=8.0)

    ref_mp4 = _encode_synthetic_video(
        tmp_path / "b_ref.mp4", duration_sec=8.0, variant="reference", wav_path=ref_wav
    )
    match_draft = tmp_path / "b_draft_match.mp4"
    match_draft.write_bytes(ref_mp4.read_bytes())
    clean_draft = _encode_synthetic_video(
        tmp_path / "b_draft_clean.mp4", duration_sec=8.0, variant="unrelated", wav_path=unrel_wav
    )

    # Import reference and extract its frames/audio so the library is ready
    ref_id = str(
        api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={"source_path": str(ref_mp4), "role": "reference", "display_name": "Batch Ref"},
        ).json()["data"]["video"]["id"]
    )
    ext = api_client.post(
        f"/v1/videos/{ref_id}/extract-frames",
        headers=auth_headers,
        json={"extraction_mode": "fixed", "interval_seconds": 1.0},
    )
    assert _wait_for_job(api_client, auth_headers, ext.json()["data"]["id"])["status"] == (
        "COMPLETED"
    )
    aud = api_client.post(f"/v1/videos/{ref_id}/analyze-audio", headers=auth_headers, json={})
    assert _wait_for_job(api_client, auth_headers, aud.json()["data"]["id"])["status"] == (
        "COMPLETED"
    )

    # Import two raw draft videos (NO prior frames/audio extracted — batch pipeline handles all!)
    draft_match_id = str(
        api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={
                "source_path": str(match_draft),
                "role": "query",
                "display_name": "Batch Draft Matching",
            },
        ).json()["data"]["video"]["id"]
    )
    draft_clean_id = str(
        api_client.post(
            "/v1/videos/import",
            headers=auth_headers,
            json={
                "source_path": str(clean_draft),
                "role": "query",
                "display_name": "Batch Draft Clean",
            },
        ).json()["data"]["video"]["id"]
    )

    batch_resp = api_client.post(
        "/v1/scans/batch",
        headers=auth_headers,
        json={
            "video_ids": [draft_match_id, draft_clean_id],
            "extraction_mode": "fixed",
            "include_audio": True,
            "generate_report": True,
            "include_pdf": True,
        },
    )
    assert batch_resp.status_code == 200, batch_resp.text
    batch_job_id = str(batch_resp.json()["data"]["id"])
    assert batch_resp.json()["data"]["job_type"] == "batch_analyze"

    done = _wait_for_job(api_client, auth_headers, batch_job_id, timeout_sec=90.0)
    assert done["status"] == "COMPLETED", done

    # Both clips now have persisted reports with truthful HIGH vs LOW classifications
    high_reps = api_client.get("/v1/reports?risk=HIGH", headers=auth_headers).json()["data"]
    low_reps = api_client.get("/v1/reports?risk=LOW", headers=auth_headers).json()["data"]
    assert any(r["video_id"] == draft_match_id and r["has_pdf"] for r in high_reps["items"])
    assert any(r["video_id"] == draft_clean_id and r["has_pdf"] for r in low_reps["items"])

    # Exercise POST /v1/jobs/{id}/retry on a CANCELLED batch_analyze job
    with engine_runtime.session_factory() as session:
        cjob = engine_runtime.job_manager.create_job(
            session,
            job_type=JobType.BATCH_ANALYZE,
            profile=ProcessingProfile.BALANCED,
            correlation_id="corr-batch-retry",
            video_id=draft_clean_id,
            config={
                "task": "batch_analyze",
                "video_ids": [draft_clean_id],
                "extraction_mode": "fixed",
                "collection_id": None,
                "include_audio": False,
                "generate_report": True,
                "include_pdf": False,
            },
            initial_message="Cancelled test batch.",
        )
        engine_runtime.job_manager.transition(
            session, cjob.id, JobStatus.CANCELLED, message="Simulated cancel."
        )
        cancelled_id = cjob.id

    retry_resp = api_client.post(f"/v1/jobs/{cancelled_id}/retry", headers=auth_headers)
    assert retry_resp.status_code == 200, retry_resp.text
    retried_done = _wait_for_job(
        api_client, auth_headers, retry_resp.json()["data"]["job"]["id"], timeout_sec=60.0
    )
    assert retried_done["status"] == "COMPLETED", retried_done
