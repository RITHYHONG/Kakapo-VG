"""13-state job lifecycle FSM, persisted audit events, cancellation, and crash recovery."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine.contracts.schemas import (
    TERMINAL_JOB_STATUSES,
    EventLevel,
    JobStatus,
    JobType,
    ProcessingProfile,
    utc_now_iso,
)
from kakapo_vg_engine.db.models import ScanJob, ScanJobEvent

ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.INITIALIZING, JobStatus.CANCELLED, JobStatus.FAILED}),
    JobStatus.INITIALIZING: frozenset(
        {
            JobStatus.EXTRACTING_METADATA,
            JobStatus.EXTRACTING_FRAMES,
            JobStatus.DETECTING_SCENES,
            JobStatus.GENERATING_EMBEDDINGS,
            JobStatus.ANALYZING_AUDIO,
            JobStatus.SEARCHING_REFERENCES,
            JobStatus.GENERATING_REPORT,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.EXTRACTING_METADATA: frozenset(
        {
            JobStatus.EXTRACTING_FRAMES,
            JobStatus.DETECTING_SCENES,
            JobStatus.ANALYZING_AUDIO,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.EXTRACTING_FRAMES: frozenset(
        {
            JobStatus.DETECTING_SCENES,
            JobStatus.GENERATING_EMBEDDINGS,
            JobStatus.ANALYZING_AUDIO,
            JobStatus.SEARCHING_REFERENCES,
            JobStatus.GENERATING_REPORT,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.DETECTING_SCENES: frozenset(
        {
            JobStatus.EXTRACTING_FRAMES,
            JobStatus.GENERATING_EMBEDDINGS,
            JobStatus.ANALYZING_AUDIO,
            JobStatus.SEARCHING_REFERENCES,
            JobStatus.GENERATING_REPORT,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.GENERATING_EMBEDDINGS: frozenset(
        {
            JobStatus.ANALYZING_AUDIO,
            JobStatus.SEARCHING_REFERENCES,
            JobStatus.GENERATING_REPORT,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.ANALYZING_AUDIO: frozenset(
        {
            JobStatus.SEARCHING_REFERENCES,
            JobStatus.MATCHING_SEGMENTS,
            JobStatus.GENERATING_REPORT,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.SEARCHING_REFERENCES: frozenset(
        {
            JobStatus.MATCHING_SEGMENTS,
            JobStatus.GENERATING_REPORT,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.MATCHING_SEGMENTS: frozenset(
        {
            JobStatus.GENERATING_REPORT,
            JobStatus.INITIALIZING,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.GENERATING_REPORT: frozenset(
        {
            JobStatus.INITIALIZING,
            JobStatus.COMPLETED,
            JobStatus.CANCELLED,
            JobStatus.FAILED,
        }
    ),
    JobStatus.COMPLETED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}


class InvalidJobTransitionError(ValueError):
    """Raised when attempting an illegal state machine transition."""


class JobManager:
    """Thread-safe coordinator for persisted processing jobs and cooperative cancellation."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._lock = threading.Lock()
        self._cancel_flags: dict[str, threading.Event] = {}

    def register_active_job(self, job_id: str) -> threading.Event:
        with self._lock:
            flag = threading.Event()
            self._cancel_flags[job_id] = flag
            return flag

    def unregister_active_job(self, job_id: str) -> None:
        with self._lock:
            self._cancel_flags.pop(job_id, None)

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            flag = self._cancel_flags.get(job_id)
            return flag.is_set() if flag is not None else False

    def active_job_count(self) -> int:
        with self._lock:
            return len(self._cancel_flags)

    def active_job_ids(self) -> set[str]:
        with self._lock:
            return set(self._cancel_flags.keys())

    def update_progress(
        self,
        session: Session,
        job_id: str,
        *,
        progress_percent: float,
        message: str | None = None,
    ) -> None:
        """Update in-flight job progress without adding noisy transition rows."""
        job = session.get(ScanJob, job_id)
        if job is None or JobStatus(job.status) in TERMINAL_JOB_STATUSES:
            return
        job.progress_percent = max(0.0, min(99.0, round(progress_percent, 1)))
        if message is not None:
            job.current_step_message = message
        job.updated_at = utc_now_iso()
        session.commit()

    def create_job(
        self,
        session: Session,
        *,
        job_type: JobType,
        profile: ProcessingProfile,
        correlation_id: str,
        video_id: str | None = None,
        config: dict[str, Any] | None = None,
        retry_of_job_id: str | None = None,
        initial_message: str = "Job queued for local execution.",
    ) -> ScanJob:
        now = utc_now_iso()
        job = ScanJob(
            id=str(uuid.uuid4()),
            video_id=video_id,
            job_type=job_type.value,
            status=JobStatus.QUEUED.value,
            profile=profile.value,
            progress_percent=0.0,
            current_step_message=initial_message,
            correlation_id=correlation_id,
            config_json=json.dumps(config or {}),
            recoverable=0,
            retry_of_job_id=retry_of_job_id,
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        session.add(
            ScanJobEvent(
                job_id=job.id,
                from_status=None,
                to_status=JobStatus.QUEUED.value,
                level=EventLevel.INFO.value,
                message=initial_message,
                progress_percent=0.0,
                details_json=None,
                created_at=now,
            )
        )
        session.commit()
        return job

    def transition(
        self,
        session: Session,
        job_id: str,
        to_status: JobStatus,
        *,
        message: str,
        progress_percent: float | None = None,
        level: EventLevel = EventLevel.INFO,
        details: dict[str, Any] | None = None,
        video_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        recoverable: bool | None = None,
    ) -> ScanJob:
        job = session.get(ScanJob, job_id)
        if job is None:
            raise KeyError(f"Job not found: {job_id}")

        current = JobStatus(job.status)
        if to_status != current and to_status not in ALLOWED_TRANSITIONS[current]:
            raise InvalidJobTransitionError(
                f"Illegal job transition from {current.value} to {to_status.value}."
            )

        now = utc_now_iso()
        job.status = to_status.value
        job.current_step_message = message
        job.updated_at = now
        if progress_percent is not None:
            job.progress_percent = max(0.0, min(100.0, progress_percent))
        if video_id is not None:
            job.video_id = video_id
        if to_status == JobStatus.INITIALIZING and job.started_at is None:
            job.started_at = now
        if to_status in TERMINAL_JOB_STATUSES:
            job.completed_at = now
            if to_status == JobStatus.COMPLETED:
                job.progress_percent = 100.0
        if error_code is not None:
            job.error_code = error_code
        if error_message is not None:
            job.error_message = error_message
        if recoverable is not None:
            job.recoverable = 1 if recoverable else 0

        session.add(
            ScanJobEvent(
                job_id=job.id,
                from_status=current.value,
                to_status=to_status.value,
                level=level.value,
                message=message,
                progress_percent=job.progress_percent,
                details_json=json.dumps(details) if details else None,
                created_at=now,
            )
        )
        session.commit()
        return job

    def cancel_job(
        self, session: Session, job_id: str, reason: str = "Cancelled by user."
    ) -> ScanJob:
        with self._lock:
            flag = self._cancel_flags.get(job_id)
            if flag is not None:
                flag.set()

        job = session.get(ScanJob, job_id)
        if job is None:
            raise KeyError(f"Job not found: {job_id}")

        current = JobStatus(job.status)
        if current in TERMINAL_JOB_STATUSES:
            return job

        return self.transition(
            session,
            job_id,
            JobStatus.CANCELLED,
            message=reason,
            level=EventLevel.WARNING,
            error_code="JOB_CANCELLED",
            error_message=reason,
            recoverable=True,
        )

    def cancel_all_active_jobs(self, reason: str = "Engine shutdown requested.") -> int:
        with self._lock:
            active_ids = list(self._cancel_flags.keys())
            for flag in self._cancel_flags.values():
                flag.set()

        cancelled_count = 0
        with self._session_factory() as session:
            terminal_values = [s.value for s in TERMINAL_JOB_STATUSES]
            in_flight = list(
                session.scalars(
                    select(ScanJob).where(ScanJob.status.notin_(terminal_values))
                ).all()
            )
            for job in in_flight:
                if job.id in active_ids or JobStatus(job.status) not in TERMINAL_JOB_STATUSES:
                    self.transition(
                        session,
                        job.id,
                        JobStatus.CANCELLED,
                        message=reason,
                        level=EventLevel.WARNING,
                        error_code="ENGINE_SHUTDOWN",
                        error_message=reason,
                        recoverable=True,
                    )
                    cancelled_count += 1
        return cancelled_count

    def recover_interrupted_jobs(self) -> int:
        """Detect non-terminal jobs left behind after an unclean crash and mark them recoverable."""
        recovered = 0
        terminal_values = [s.value for s in TERMINAL_JOB_STATUSES]
        with self._session_factory() as session:
            interrupted = list(
                session.scalars(
                    select(ScanJob).where(ScanJob.status.notin_(terminal_values))
                ).all()
            )
            for job in interrupted:
                previous_status = job.status
                self.transition(
                    session,
                    job.id,
                    JobStatus.FAILED,
                    message=(
                        f"Job was interrupted during {previous_status} by an unexpected engine "
                        "exit and marked recoverable for retry."
                    ),
                    level=EventLevel.WARNING,
                    error_code="SIDECAR_INTERRUPTED",
                    error_message="Processing was interrupted before completion. Safe to retry.",
                    recoverable=True,
                    details={"interrupted_from_status": previous_status},
                )
                recovered += 1
        return recovered
