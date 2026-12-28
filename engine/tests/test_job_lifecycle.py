"""13-state job lifecycle FSM, cancellation, interrupted crash recovery, and retry tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kakapo_vg_engine.api.app import EngineRuntime
from kakapo_vg_engine.contracts.schemas import JobStatus, JobType, ProcessingProfile
from kakapo_vg_engine.jobs.lifecycle import InvalidJobTransitionError


def test_all_13_job_statuses_defined_and_invalid_jumps_rejected(
    engine_runtime: EngineRuntime,
) -> None:
    expected = {
        "QUEUED",
        "INITIALIZING",
        "EXTRACTING_METADATA",
        "EXTRACTING_FRAMES",
        "DETECTING_SCENES",
        "GENERATING_EMBEDDINGS",
        "ANALYZING_AUDIO",
        "SEARCHING_REFERENCES",
        "MATCHING_SEGMENTS",
        "GENERATING_REPORT",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
    }
    assert {s.value for s in JobStatus} == expected

    jm = engine_runtime.job_manager
    with engine_runtime.session_factory() as session:
        job = jm.create_job(
            session,
            job_type=JobType.ANALYZE_VIDEO,
            profile=ProcessingProfile.BALANCED,
            correlation_id="fsm-test-1",
        )
        # Jumping straight from QUEUED -> COMPLETED must be rejected
        with pytest.raises(InvalidJobTransitionError):
            jm.transition(session, job.id, JobStatus.COMPLETED, message="illegal skip")

        jm.transition(session, job.id, JobStatus.INITIALIZING, message="init", progress_percent=5.0)
        jm.transition(
            session, job.id, JobStatus.EXTRACTING_METADATA, message="meta", progress_percent=15.0
        )
        jm.transition(
            session, job.id, JobStatus.EXTRACTING_FRAMES, message="frames", progress_percent=30.0
        )
        jm.transition(
            session, job.id, JobStatus.DETECTING_SCENES, message="scenes", progress_percent=45.0
        )
        jm.transition(
            session,
            job.id,
            JobStatus.GENERATING_EMBEDDINGS,
            message="embed",
            progress_percent=60.0,
        )
        jm.transition(
            session, job.id, JobStatus.ANALYZING_AUDIO, message="audio", progress_percent=75.0
        )
        jm.transition(
            session,
            job.id,
            JobStatus.SEARCHING_REFERENCES,
            message="search",
            progress_percent=85.0,
        )
        jm.transition(
            session, job.id, JobStatus.MATCHING_SEGMENTS, message="align", progress_percent=92.0
        )
        jm.transition(
            session, job.id, JobStatus.GENERATING_REPORT, message="report", progress_percent=98.0
        )
        jm.transition(session, job.id, JobStatus.COMPLETED, message="done", progress_percent=100.0)

        # Terminal states cannot transition further
        with pytest.raises(InvalidJobTransitionError):
            jm.transition(session, job.id, JobStatus.FAILED, message="too late")


def test_job_cancellation_and_crash_recovery_with_retry(
    engine_runtime: EngineRuntime,
    api_client: TestClient,
    auth_headers: dict[str, str],
    sample_media_dir: Path,
) -> None:
    jm = engine_runtime.job_manager
    valid_mp4 = sample_media_dir / "sample_av.mp4"

    # 1. Create a job and cancel it via API
    with engine_runtime.session_factory() as session:
        cancel_target = jm.create_job(
            session,
            job_type=JobType.IMPORT_METADATA,
            profile=ProcessingProfile.ECO,
            correlation_id="cancel-test",
            config={"source_path": str(valid_mp4), "role": "query"},
        )
        cancel_id = cancel_target.id

    cancel_resp = api_client.post(f"/v1/jobs/{cancel_id}/cancel", headers=auth_headers)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["data"]["status"] == "CANCELLED"

    # 2. Simulate an unclean crash leaving a job stuck in EXTRACTING_METADATA
    with engine_runtime.session_factory() as session:
        crashed = jm.create_job(
            session,
            job_type=JobType.IMPORT_METADATA,
            profile=ProcessingProfile.BALANCED,
            correlation_id="crash-test",
            config={"source_path": str(valid_mp4), "role": "reference"},
        )
        jm.transition(session, crashed.id, JobStatus.INITIALIZING, message="init")
        jm.transition(session, crashed.id, JobStatus.EXTRACTING_METADATA, message="mid-probe")
        crashed_id = crashed.id

    recovered_count = jm.recover_interrupted_jobs()
    assert recovered_count == 1

    recovered_resp = api_client.get(f"/v1/jobs/{crashed_id}", headers=auth_headers)
    assert recovered_resp.status_code == 200
    recovered_job = recovered_resp.json()["data"]
    assert recovered_job["status"] == "FAILED"
    assert recovered_job["error_code"] == "SIDECAR_INTERRUPTED"
    assert recovered_job["recoverable"] is True

    # 3. Retry the recovered job via API and verify it completes cleanly
    retry_resp = api_client.post(f"/v1/jobs/{crashed_id}/retry", headers=auth_headers)
    assert retry_resp.status_code == 200
    retried = retry_resp.json()["data"]
    assert retried["job"]["status"] == "COMPLETED"
    assert retried["job"]["retry_of_job_id"] == crashed_id
    assert retried["video"]["role"] == "reference"
