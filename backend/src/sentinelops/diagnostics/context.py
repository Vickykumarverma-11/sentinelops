"""Entry-point checks and read helpers shared by the diagnostic tools.

Every tool starts with ``require_context`` (or ``require_store``), which:

1. Accepts exactly the allow-listed types (DOMAIN_MODEL.md §6.2): the tool's
   own request model, a ``SealedEvidenceStore`` and, for service tools, a
   ``ServiceTopology``. A ``GroundTruth``, a ``SimulationOutput``, a duck-typed
   stand-in or a subclass raises ``TypeError`` before any evidence is read.
2. Requires the request's incident to be the store's incident (§5.1).
3. Requires the topology to contain every service the store refers to, so a
   tool cannot silently answer from the wrong topology.

The helpers here only read: they return new tuples and never touch the store's
objects, so the sealed fingerprint cannot change (DOMAIN_MODEL.md §6.3).
"""

from collections.abc import Iterable

from sentinelops.diagnostics.errors import (
    IncidentMismatchError,
    TimeRangeOutsideWindowError,
    TopologyMismatchError,
    UnknownServiceError,
)
from sentinelops.diagnostics.models import (
    CheckSummary,
    DiagnosticRequest,
    ObservedHealth,
    StatusCounts,
    TimeRange,
    observed,
)
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore


def require_store(
    request: DiagnosticRequest,
    request_type: type[DiagnosticRequest],
    store: SealedEvidenceStore,
) -> None:
    """Check the request and store types, then the incident scope."""

    if type(request) is not request_type:
        raise TypeError(f"request must be a {request_type.__name__}, got {type(request).__name__}")

    if type(store) is not SealedEvidenceStore:
        raise TypeError(f"store must be a SealedEvidenceStore, got {type(store).__name__}")

    if request.incident_id != store.incident.id:
        raise IncidentMismatchError(request.incident_id, store.incident.id)


def require_context(
    request: DiagnosticRequest,
    request_type: type[DiagnosticRequest],
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> None:
    """``require_store``, plus the topology type and its agreement with the store."""

    if type(topology) is not ServiceTopology:
        raise TypeError(f"topology must be a ServiceTopology, got {type(topology).__name__}")

    require_store(request, request_type, store)
    require_topology_agreement(store, topology)


def require_store_and_topology(store: SealedEvidenceStore, topology: ServiceTopology) -> None:
    """Exact types for a store and topology, and their agreement (no request involved)."""

    if type(store) is not SealedEvidenceStore:
        raise TypeError(f"store must be a SealedEvidenceStore, got {type(store).__name__}")

    if type(topology) is not ServiceTopology:
        raise TypeError(f"topology must be a ServiceTopology, got {type(topology).__name__}")

    require_topology_agreement(store, topology)


def require_topology_agreement(store: SealedEvidenceStore, topology: ServiceTopology) -> None:
    """The topology contains every service the store refers to; ``TopologyMismatchError``."""

    known = {service.id for service in topology.services}
    referenced = {store.incident.reported_service_id}

    for item in (*store.metric_snapshots, *store.log_events, *store.health_checks):
        referenced.add(item.service_id)
        if type(item) is HealthCheckResult and item.target_service_id is not None:
            referenced.add(item.target_service_id)

    missing = sorted(referenced - known)

    if missing:
        raise TopologyMismatchError(
            f"topology does not contain services the evidence store refers to: {missing}"
        )


def service_in(topology: ServiceTopology, service_id: str) -> Service:
    """Return the topology service with this ID; ``UnknownServiceError`` otherwise."""

    for service in topology.services:
        if service.id == service_id:
            return service

    raise UnknownServiceError(service_id)


def resolve_range(store: SealedEvidenceStore, requested: TimeRange | None) -> TimeRange:
    """The requested range, which must lie inside the incident window; else the window."""

    incident = store.incident

    if requested is None:
        return TimeRange(start=incident.window_start, end=incident.window_end)

    if requested.start < incident.window_start or requested.end > incident.window_end:
        raise TimeRangeOutsideWindowError(
            "time range must lie within the incident window "
            f"[{incident.window_start.isoformat()}, {incident.window_end.isoformat()}]"
        )

    return requested


def in_range(time_range: TimeRange, item: Evidence) -> bool:
    return time_range.start <= item.timestamp <= time_range.end


def chronological[T: Evidence](items: Iterable[T]) -> tuple[T, ...]:
    """Items ordered by timestamp, then evidence ID: a total, deterministic order."""

    return tuple(sorted(items, key=lambda item: (item.timestamp, item.id)))


def select[T: Evidence](
    items: Iterable[T], service_id: str, time_range: TimeRange
) -> tuple[T, ...]:
    """The service's items inside the range, in chronological order."""

    return chronological(
        item for item in items if item.service_id == service_id and in_range(time_range, item)
    )


def status_counts(checks: Iterable[HealthCheckResult]) -> StatusCounts:
    statuses = [check.status for check in checks]

    return StatusCounts(
        healthy=statuses.count(HealthStatus.HEALTHY),
        degraded=statuses.count(HealthStatus.DEGRADED),
        unhealthy=statuses.count(HealthStatus.UNHEALTHY),
        unknown=statuses.count(HealthStatus.UNKNOWN),
    )


def summarise_checks(
    check_type: HealthCheckType,
    target_service_id: str | None,
    checks: tuple[HealthCheckResult, ...],
) -> CheckSummary:
    """Summarise chronologically ordered checks of one signal; no checks -> no_observation."""

    first = checks[0] if checks else None
    latest = checks[-1] if checks else None

    return CheckSummary(
        check_type=check_type,
        target_service_id=target_service_id,
        latest_state=observed(latest.status) if latest else ObservedHealth.NO_OBSERVATION,
        observation_count=len(checks),
        status_counts=status_counts(checks),
        first_observed_at=first.timestamp if first else None,
        latest_observed_at=latest.timestamp if latest else None,
        first_evidence_id=first.id if first else None,
        latest_evidence_id=latest.id if latest else None,
    )


def checks_for(
    store: SealedEvidenceStore,
    service_id: str,
    check_type: HealthCheckType,
    target_service_id: str | None,
    time_range: TimeRange,
) -> tuple[HealthCheckResult, ...]:
    """Checks of one signal for ``service_id`` inside the range, chronologically."""

    return tuple(
        check
        for check in select(store.health_checks, service_id, time_range)
        if check.check_type is check_type and check.target_service_id == target_service_id
    )
