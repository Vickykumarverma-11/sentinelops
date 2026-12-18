"""``/api/v1`` routes. Handlers validate, delegate to the services, and map to views.

The handlers are plain ``def`` functions run in FastAPI's thread pool. Since
S10.1 none of them waits for an investigation: ``POST /investigations``
persists a queued run and returns 202; the work happens in the service's
worker threads, and clients poll ``GET /investigations/{run_id}``.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from sentinelops.api import schemas as s
from sentinelops.api import views
from sentinelops.api.catalog import IncidentCatalog, UnknownIncidentError
from sentinelops.api.errors import ApiError
from sentinelops.api.repository import (
    CorruptedRunError,
    InvestigationRepository,
    RunNotFoundError,
)
from sentinelops.api.service import (
    IdempotencyConflictError,
    InvestigationBusyError,
    InvestigationService,
    ServiceClosedError,
)
from sentinelops.investigation import ChatModel, ModelError

_RUN_ID = re.compile(s.RUN_ID_PATTERN)
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
_INCIDENT_ID = re.compile(s.INCIDENT_ID_PATTERN)


@dataclass(frozen=True, slots=True)
class Services:
    """Everything a request needs, built once per application in the lifespan."""

    catalog: IncidentCatalog
    repository: InvestigationRepository
    investigations: InvestigationService
    model_probe: Callable[[], ChatModel]
    model_name: str


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]
router = APIRouter(prefix="/api/v1")

_ERRORS = {
    404: {"model": s.ErrorResponse},
    422: {"model": s.ErrorResponse},
}


def _store(services: Services, incident_id: str):
    if not _INCIDENT_ID.fullmatch(incident_id):
        raise ApiError(404, "incident_not_found", "No incident with this ID.")
    try:
        return services.catalog.get(incident_id)
    except UnknownIncidentError:
        raise ApiError(404, "incident_not_found", "No incident with this ID.") from None


def _stored_run(services: Services, run_id: str):
    if not _RUN_ID.fullmatch(run_id):
        raise ApiError(404, "investigation_not_found", "No investigation with this ID.")
    try:
        return services.repository.get(run_id)
    except RunNotFoundError:
        raise ApiError(404, "investigation_not_found", "No investigation with this ID.") from None
    except CorruptedRunError:
        raise ApiError(
            500,
            "record_corrupted",
            "The stored investigation record is corrupted and cannot be shown.",
        ) from None


@router.get("/health", response_model=s.HealthResponse)
def health(services: ServicesDep) -> s.HealthResponse:
    model = services.model_probe()
    try:
        model.check_available()
        available, detail = True, "the local model is installed and Ollama is reachable"
    except ModelError:
        available, detail = False, "Ollama is not running or the model is not installed"
    database_ok = services.repository.ping()
    return s.HealthResponse(
        # The model is optional: rules investigations work without it.
        status="ok" if database_ok else "degraded",
        version=views.API_VERSION,
        incidents_loaded=len(services.catalog),
        database="ok" if database_ok else "unavailable",
        model=s.ModelHealth(
            runtime=model.identity.runtime,
            name=model.identity.name,
            available=available,
            detail=detail,
        ),
    )


@router.get("/incidents", response_model=s.IncidentList)
def list_incidents(services: ServicesDep) -> s.IncidentList:
    incidents = []
    for store in services.catalog.stores():
        latest = services.repository.list_recent(limit=1, incident_id=store.incident.id)
        incidents.append(views.incident_summary(store, latest[0] if latest else None))
    return s.IncidentList(incidents=incidents, strategies=views.strategies(services.model_name))


@router.get("/incidents/{incident_id}", response_model=s.IncidentDetail, responses=_ERRORS)
def get_incident(incident_id: str, services: ServicesDep) -> s.IncidentDetail:
    store = _store(services, incident_id)
    runs = services.repository.list_recent(limit=20, incident_id=incident_id)
    return views.incident_detail(store, services.catalog.topology, runs, services.model_name)


@router.get("/investigations", response_model=s.RunList)
def list_investigations(
    services: ServicesDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    incident_id: Annotated[str | None, Query(pattern=s.INCIDENT_ID_PATTERN)] = None,
) -> s.RunList:
    runs = services.repository.list_recent(limit=limit, incident_id=incident_id)
    return s.RunList(runs=[views.run_list_item(run) for run in runs])


@router.post(
    "/investigations",
    response_model=s.InvestigationView,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        **_ERRORS,
        200: {"model": s.InvestigationView, "description": "Repeated idempotency key"},
        409: {"model": s.ErrorResponse},
        503: {"model": s.ErrorResponse},
    },
)
def start_investigation(
    body: s.InvestigationRequest,
    services: ServicesDep,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", pattern=IDEMPOTENCY_KEY_PATTERN)
    ] = None,
) -> s.InvestigationView:
    """Accept an investigation and return the queued run at once (202).

    The run is persisted before this returns; poll ``GET
    /investigations/{run_id}`` until ``terminal``. With an ``Idempotency-Key``
    header, repeating the request returns the original run (200) instead of
    starting another one.
    """

    _store(services, body.incident_id)
    try:
        submission = services.investigations.submit(
            body.incident_id, body.strategy, request_key=idempotency_key
        )
    except UnknownIncidentError:
        raise ApiError(404, "incident_not_found", "No incident with this ID.") from None
    except IdempotencyConflictError:
        raise ApiError(
            409,
            "idempotency_key_reused",
            "This Idempotency-Key was already used for a different investigation request.",
        ) from None
    except InvestigationBusyError as busy:
        message = (
            "An AI investigation is already queued or running. Wait for it to finish."
            if busy.strategy == "ai"
            else "Too many rules investigations are queued. Try again shortly."
        )
        raise ApiError(409, "investigation_in_progress", message) from None
    except ServiceClosedError:
        raise ApiError(
            503, "shutting_down", "The API is shutting down and accepts no new runs."
        ) from None
    if not submission.created:
        response.status_code = status.HTTP_200_OK
    return views.investigation_view(submission.run)


@router.get(
    "/investigations/{run_id}",
    response_model=s.InvestigationView,
    responses={**_ERRORS, 500: {"model": s.ErrorResponse}},
)
def get_investigation(run_id: str, services: ServicesDep) -> s.InvestigationView:
    return views.investigation_view(_stored_run(services, run_id))


@router.get(
    "/investigations/{run_id}/trace",
    response_model=s.TraceView,
    responses={**_ERRORS, 500: {"model": s.ErrorResponse}},
)
def get_trace(run_id: str, services: ServicesDep) -> s.TraceView:
    stored = _stored_run(services, run_id)
    if not views.has_trace(stored):
        raise ApiError(
            404,
            "trace_not_available",
            "This run ended before any investigation step was recorded.",
        )
    return views.trace_view(stored)
