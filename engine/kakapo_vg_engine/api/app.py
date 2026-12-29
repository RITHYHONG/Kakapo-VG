"""FastAPI application factory for the Kakapo VG local processing sidecar."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine import __version__
from kakapo_vg_engine.api.routes import create_router
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.contracts.schemas import ApiEnvelope, ApiError
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.engine import build_session_factory, create_sqlite_engine, run_migrations
from kakapo_vg_engine.discovery.http_client import DiscoveryHttpClient
from kakapo_vg_engine.indexing.manager import VisualIndexManager
from kakapo_vg_engine.jobs.lifecycle import JobManager
from kakapo_vg_engine.jobs.worker import BackgroundJobWorker
from kakapo_vg_engine.media.storage import cleanup_storage
from kakapo_vg_engine.security.auth import (
    CORRELATION_ID_HEADER,
    REQUEST_ID_HEADER,
    build_auth_middleware,
)
from kakapo_vg_engine.vision.embedder import OnnxVisualEmbedder
from kakapo_vg_engine.vision.model_manager import (
    MODEL_CATALOG,
    ModelCatalogEntry,
    ModelManager,
    seed_model_catalog,
)


@dataclass
class EngineRuntime:
    app: FastAPI
    config: EngineConfig
    db_engine: Engine
    session_factory: sessionmaker[Session]
    job_manager: JobManager
    job_worker: BackgroundJobWorker
    model_manager: ModelManager
    embedder: OnnxVisualEmbedder
    index_manager: VisualIndexManager
    schema_revision: str
    recovered_job_count: int


def create_engine_app(
    config: EngineConfig,
    *,
    bound_port_getter: Callable[[], int | None] | None = None,
    shutdown_callback: Callable[[], None] | None = None,
    model_catalog: tuple[ModelCatalogEntry, ...] = MODEL_CATALOG,
    discovery_http_transport: httpx.BaseTransport | None = None,
) -> EngineRuntime:
    """Initialize directories, run Alembic migrations, recover crashed jobs, and wire FastAPI."""
    config.ensure_directories()
    schema_revision = run_migrations(config.db_path)

    db_engine = create_sqlite_engine(config.db_path)
    session_factory = build_session_factory(db_engine)

    with session_factory() as session:
        repository.seed_default_settings(session)
        seed_model_catalog(session, config.models_dir, catalog=model_catalog)
        settings, _ = repository.get_settings(session)

    job_manager = JobManager(session_factory)
    recovered_job_count = job_manager.recover_interrupted_jobs()

    # Clean orphaned scratch directories left by any prior unclean shutdown
    if bool(settings.get("storage.auto_clean_temp", True)):
        with session_factory() as session:
            cleanup_storage(
                config,
                session,
                active_job_ids=set(),
                clean_temp=True,
                clean_previews=False,
                clean_orphan_artifacts=False,
            )

    embedder = OnnxVisualEmbedder(
        models_dir=config.models_dir,
        artifacts_dir=config.artifacts_dir,
    )
    model_manager = ModelManager(
        models_dir=config.models_dir,
        session_factory=session_factory,
        catalog=model_catalog,
        on_model_unloaded=embedder.unload,
    )
    index_manager = VisualIndexManager(
        artifacts_dir=config.artifacts_dir,
        backup_dir=config.backup_dir,
        session_factory=session_factory,
    )
    index_manager.reconcile_on_startup()

    job_worker = BackgroundJobWorker(
        config=config,
        session_factory=session_factory,
        job_manager=job_manager,
        model_manager=model_manager,
        embedder=embedder,
        index_manager=index_manager,
    )

    app = FastAPI(
        title="Kakapo VG Local Engine",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    port_getter = bound_port_getter or (lambda: config.port if config.port > 0 else None)
    app.middleware("http")(
        build_auth_middleware(
            expected_token=config.auth_token,
            bound_port_getter=port_getter,
            allow_test_client=config.allow_test_client,
        )
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = request.headers.get(REQUEST_ID_HEADER) or "unknown"
        corr_id = request.headers.get(CORRELATION_ID_HEADER) or req_id
        fields = [
            ".".join(str(part) for part in err.get("loc", []))
            for err in exc.errors()[:10]
        ]
        envelope = ApiEnvelope[None](
            ok=False,
            request_id=req_id,
            correlation_id=corr_id,
            operation="request.validation",
            error=ApiError(
                code="VALIDATION_ERROR",
                message="Request payload failed schema validation.",
                retryable=False,
                details={"invalid_fields": fields},
            ),
        )
        return JSONResponse(status_code=422, content=envelope.model_dump())

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, _exc: Exception) -> JSONResponse:
        req_id = request.headers.get(REQUEST_ID_HEADER) or "unknown"
        corr_id = request.headers.get(CORRELATION_ID_HEADER) or req_id
        envelope = ApiEnvelope[None](
            ok=False,
            request_id=req_id,
            correlation_id=corr_id,
            operation="system.error",
            error=ApiError(
                code="INTERNAL_ERROR",
                message="An unexpected local processing error occurred.",
                retryable=True,
            ),
        )
        return JSONResponse(status_code=500, content=envelope.model_dump())

    discovery_http_client = DiscoveryHttpClient(transport=discovery_http_transport)
    router = create_router(
        config=config,
        session_factory=session_factory,
        job_manager=job_manager,
        job_worker=job_worker,
        model_manager=model_manager,
        embedder=embedder,
        index_manager=index_manager,
        recovered_job_count=recovered_job_count,
        shutdown_callback=shutdown_callback,
        discovery_http_client=discovery_http_client,
    )
    app.include_router(router)

    return EngineRuntime(
        app=app,
        config=config,
        db_engine=db_engine,
        session_factory=session_factory,
        job_manager=job_manager,
        job_worker=job_worker,
        model_manager=model_manager,
        embedder=embedder,
        index_manager=index_manager,
        schema_revision=schema_revision,
        recovered_job_count=recovered_job_count,
    )
