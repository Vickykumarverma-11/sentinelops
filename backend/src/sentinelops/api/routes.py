"""``/api/v1`` routes. Handlers validate, delegate to the services, and map to views.

The handlers are plain ``def`` functions: FastAPI runs them in its thread
pool, so a synchronous investigation (seconds for rules, minutes for a local
model) does not block other requests such as the health check.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status

from sentinelops.api import schemas as s
from sentinelops.api import views
from sentinelops.api.catalog import IncidentCatalog, UnknownIncidentError
from sentinelops.api.errors import ApiError
from sentinelops.api.repository import (
    CorruptedRunError,
    InvestigationRepository,
    RunNotFoundError,
)
from sentinelops.api.service import InvestigationBusyError, InvestigationService
from sentinelops.investigation import ChatModel, ModelError

_RUN_ID = re.compile(s.RUN_ID_PATTERN)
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
    status_code=status.HTTP_201_CREATED,
    responses={**_ERRORS, 409: {"model": s.ErrorResponse}},
)
def start_investigation(body: s.InvestigationRequest, services: ServicesDep) -> s.InvestigationView:
    """Run an investigation synchronously and return the recorded run.

    201 for every run that was attempted, including one that ended in an
    error (for example ``model_unavailable``): the run is recorded and its
    ``status``/``verdict``/``error`` say what happened.
    """

    _store(services, body.incident_id)
    try:
        stored = services.investigations.run(body.incident_id, body.strategy)
    except UnknownIncidentError:
        raise ApiError(404, "incident_not_found", "No incident with this ID.") from None
    except InvestigationBusyError:
        raise ApiError(
            409,
            "investigation_in_progress",
            "An AI investigation is already running. Wait for it to finish.",
        ) from None
    return views.investigation_view(stored)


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
    if stored.record is None:
        raise ApiError(
            404,
            "trace_not_available",
            "This run ended before an investigation trace was produced.",
        )
    return views.trace_view(stored)
