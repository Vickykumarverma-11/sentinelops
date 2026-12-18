"""FastAPI application factory.

``create_app(settings=None, model_factory=None)`` builds one independent
application. Its lifespan loads the incident catalog, opens (or migrates)
the SQLite database and builds the services, and keeps them on
``app.state.services`` for that application only: there is no module-level
mutable state, so tests can build as many isolated apps as they need.

``model_factory`` returns the ``ChatModel`` for AI investigations and the
health probe. The default is the local ``OllamaChatModel`` from settings;
tests inject deterministic doubles.

Start (from ``backend/``)::

    ../.venv/bin/uvicorn sentinelops.api.app:create_app --factory --port 8000
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sentinelops.api.catalog import IncidentCatalog
from sentinelops.api.errors import install_error_handlers
from sentinelops.api.repository import InvestigationRepository
from sentinelops.api.routes import Services, router
from sentinelops.api.service import InvestigationService
from sentinelops.api.settings import Settings
from sentinelops.api.views import API_VERSION
from sentinelops.investigation import ChatModel, OllamaChatModel, OllamaConfig

log = logging.getLogger("sentinelops.api")


def ollama_factory(settings: Settings) -> Callable[[], ChatModel]:
    def build() -> ChatModel:
        return OllamaChatModel(
            OllamaConfig(
                model=settings.ollama_model,
                base_url=settings.ollama_base_url,
                request_timeout_s=settings.ollama_request_timeout_s,
            )
        )

    return build


def create_app(
    settings: Settings | None = None,
    model_factory: Callable[[], ChatModel] | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    model_factory = model_factory or ollama_factory(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        catalog = IncidentCatalog.load(settings.incidents_dir)
        repository = InvestigationRepository(settings.database_path)
        interrupted = repository.initialise()
        if interrupted:
            log.warning("marked %d unfinished investigation(s) as interrupted", interrupted)
        app.state.services = Services(
            catalog=catalog,
            repository=repository,
            investigations=InvestigationService(
                catalog=catalog,
                repository=repository,
                model_factory=model_factory,
                model_name=settings.ollama_model,
            ),
            model_probe=model_factory,
            model_name=settings.ollama_model,
        )
        log.info("SentinelOps API ready: %d incident(s)", len(catalog))
        yield
        # Not durable: worker threads die with the process, so unfinished runs
        # are recorded as interrupted now (and again at the next startup).
        app.state.services.investigations.shutdown()

    app = FastAPI(
        title="SentinelOps API",
        version=API_VERSION,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Idempotency-Key"],
        allow_credentials=False,
    )
    install_error_handlers(app)
    app.include_router(router)
    return app
