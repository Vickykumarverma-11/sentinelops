"""Tool 2: ``get_service_health`` (AI_INVESTIGATOR.md §5.2).

Reports every health signal of one service in a time range: liveness,
readiness and, for an application service, one dependency check per outgoing
topology edge (DOMAIN_MODEL.md §5.7). Each signal is listed even when no check
was observed, with ``latest_state = no_observation``. Missing data is never
turned into ``healthy``.

Per signal the report gives a summary (counts per status, first and latest
check), the chronological observations, the status changes between
consecutive checks, and response-time figures over the checks that carry one.
Observations and status changes are capped at ``max_observations`` each,
earliest first; the number left out is reported. Summaries and response-time
figures always cover every check in the range.

``detail`` is reproduced verbatim. It is untrusted text (ADR-006,
AI_INVESTIGATOR.md §7.2), never interpreted here.
"""

import math
from typing import Annotated

from pydantic import Field, NonNegativeFloat, NonNegativeInt

from sentinelops.diagnostics.context import (
    checks_for,
    require_context,
    resolve_range,
    select,
    service_in,
    summarise_checks,
)
from sentinelops.diagnostics.errors import TopologyMismatchError
from sentinelops.diagnostics.models import (
    CheckSummary,
    DiagnosticModel,
    DiagnosticRequest,
    TimeRange,
)
from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import HealthCheckType, HealthStatus, ServiceKind
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

DEFAULT_MAX_OBSERVATIONS = 50
MAX_OBSERVATIONS_LIMIT = 200


class ServiceHealthRequest(DiagnosticRequest):
    service_id: ServiceId
    time_range: TimeRange | None = None  # None: the whole incident window
    max_observations: Annotated[int, Field(ge=1, le=MAX_OBSERVATIONS_LIMIT)] = (
        DEFAULT_MAX_OBSERVATIONS
    )


class HealthObservation(DiagnosticModel):
    """One check exactly as recorded."""

    evidence_id: EvidenceId
    timestamp: UtcDatetime
    status: HealthStatus
    response_time_ms: NonNegativeFloat | None
    detail: str | None  # untrusted


class StatusChange(DiagnosticModel):
    """A check whose status differs from the previous check of the same signal."""

    evidence_id: EvidenceId
    timestamp: UtcDatetime
    previous_status: HealthStatus
    status: HealthStatus


class ResponseTimeSummary(DiagnosticModel):
    """Calculated over the checks that report a response time (others are counted)."""

    observed_count: NonNegativeInt
    missing_count: NonNegativeInt
    min_ms: NonNegativeFloat | None
    max_ms: NonNegativeFloat | None
    mean_ms: NonNegativeFloat | None


class HealthSignal(DiagnosticModel):
    summary: CheckSummary
    observations: tuple[HealthObservation, ...]
    omitted_observations: NonNegativeInt
    status_changes: tuple[StatusChange, ...]
    omitted_status_changes: NonNegativeInt
    response_time: ResponseTimeSummary


class ServiceHealthReport(DiagnosticModel):
    incident_id: IncidentId
    service_id: ServiceId
    service_kind: ServiceKind
    time_range: TimeRange
    liveness: HealthSignal
    readiness: HealthSignal
    dependency_checks: tuple[HealthSignal, ...]  # one per outgoing edge, by target ID
    signals_without_observation: NonNegativeInt


def get_service_health(
    request: ServiceHealthRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> ServiceHealthReport:
    """Return the service's health signals in the requested range (default: the window).

    Raises ``TypeError`` for a non-allow-listed argument type,
    ``IncidentMismatchError``, ``UnknownServiceError`` or
    ``TimeRangeOutsideWindowError`` for a request that does not fit this
    incident, and ``TopologyMismatchError`` if the topology does not cover the
    store.
    """

    require_context(request, ServiceHealthRequest, store, topology)
    service = service_in(topology, request.service_id)
    time_range = resolve_range(store, request.time_range)
    limit = request.max_observations

    def signal(check_type: HealthCheckType, target: str | None) -> HealthSignal:
        checks = checks_for(store, service.id, check_type, target, time_range)
        return _signal(check_type, target, checks, limit)

    # Dependency checks follow the topology edges (only application services
    # perform them, §5.7), so an edge with no check is reported, not skipped.
    targets = (
        sorted(dependency.target_id for dependency in topology.dependencies_of(service.id))
        if service.kind is ServiceKind.APPLICATION
        else []
    )
    unexpected = sorted(
        {
            check.target_service_id
            for check in select(store.health_checks, service.id, time_range)
            if check.check_type is HealthCheckType.DEPENDENCY
        }
        - set(targets)
    )
    if unexpected:
        # A store sealed against this topology cannot hold such a check.
        raise TopologyMismatchError(
            f"store holds dependency checks from {service.id} to {unexpected}, "
            "which are not edges of this topology"
        )

    liveness = signal(HealthCheckType.LIVENESS, None)
    readiness = signal(HealthCheckType.READINESS, None)
    dependency_checks = tuple(signal(HealthCheckType.DEPENDENCY, target) for target in targets)

    return ServiceHealthReport(
        incident_id=store.incident.id,
        service_id=service.id,
        service_kind=service.kind,
        time_range=time_range,
        liveness=liveness,
        readiness=readiness,
        dependency_checks=dependency_checks,
        signals_without_observation=sum(
            1
            for item in (liveness, readiness, *dependency_checks)
            if item.summary.observation_count == 0
        ),
    )


def _signal(
    check_type: HealthCheckType,
    target: str | None,
    checks: tuple[HealthCheckResult, ...],
    limit: int,
) -> HealthSignal:
    changes = tuple(
        StatusChange(
            evidence_id=current.id,
            timestamp=current.timestamp,
            previous_status=previous.status,
            status=current.status,
        )
        for previous, current in zip(checks, checks[1:], strict=False)
        if current.status is not previous.status
    )

    return HealthSignal(
        summary=summarise_checks(check_type, target, checks),
        observations=tuple(
            HealthObservation(
                evidence_id=check.id,
                timestamp=check.timestamp,
                status=check.status,
                response_time_ms=check.response_time_ms,
                detail=check.detail,
            )
            for check in checks[:limit]
        ),
        omitted_observations=max(len(checks) - limit, 0),
        status_changes=changes[:limit],
        omitted_status_changes=max(len(changes) - limit, 0),
        response_time=_response_time(checks),
    )


def _response_time(checks: tuple[HealthCheckResult, ...]) -> ResponseTimeSummary:
    values = [check.response_time_ms for check in checks if check.response_time_ms is not None]

    return ResponseTimeSummary(
        observed_count=len(values),
        missing_count=len(checks) - len(values),
        min_ms=min(values) if values else None,
        max_ms=max(values) if values else None,
        mean_ms=math.fsum(values) / len(values) if values else None,
    )
