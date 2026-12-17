"""Tool 5: ``inspect_dependencies`` (AI_INVESTIGATOR.md §5.2).

Lists the service's direct dependencies (outgoing topology edges) and its
direct dependents (incoming edges), with the domain edge fields only: kind and
criticality (DOMAIN_MODEL.md §5.2). Request shares, timeouts, hit ratios and
other scenario configuration are hidden and cannot appear.

For every dependency it adds what the evidence shows in the time range:

- ``dependency_check``: the dependency checks the service itself ran against
  that target (§5.7), and
- ``target_liveness`` / ``target_readiness``: the target's own checks.

Each is a ``CheckSummary``. A signal without any check in the range has
``latest_state = no_observation``. Absence of a failure is never reported as
health, and nothing is said about which component is at fault.
"""

from sentinelops.diagnostics.context import (
    checks_for,
    require_context,
    resolve_range,
    service_in,
    summarise_checks,
)
from sentinelops.diagnostics.models import (
    CheckSummary,
    DiagnosticModel,
    DiagnosticRequest,
    TimeRange,
)
from sentinelops.domain.enums import Criticality, DependencyKind, HealthCheckType, ServiceKind
from sentinelops.domain.identifiers import IncidentId, ServiceId
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore


class DependencyInspectionRequest(DiagnosticRequest):
    service_id: ServiceId
    time_range: TimeRange | None = None  # None: the whole incident window


class DependencyObservation(DiagnosticModel):
    target_service_id: ServiceId
    target_kind: ServiceKind
    dependency_kind: DependencyKind
    criticality: Criticality
    dependency_check: CheckSummary
    target_liveness: CheckSummary
    target_readiness: CheckSummary


class DependentEdge(DiagnosticModel):
    source_service_id: ServiceId
    source_kind: ServiceKind
    dependency_kind: DependencyKind
    criticality: Criticality


class DependencyInspection(DiagnosticModel):
    incident_id: IncidentId
    service_id: ServiceId
    service_kind: ServiceKind
    time_range: TimeRange
    dependencies: tuple[DependencyObservation, ...]  # by target ID
    dependents: tuple[DependentEdge, ...]  # by source ID
    dependencies_without_check: tuple[ServiceId, ...]


def inspect_dependencies(
    request: DependencyInspectionRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> DependencyInspection:
    """Return the service's edges and the observed health of each direct dependency.

    Raises ``TypeError`` for a non-allow-listed argument type,
    ``IncidentMismatchError``, ``UnknownServiceError`` or
    ``TimeRangeOutsideWindowError`` for a request that does not fit this
    incident, and ``TopologyMismatchError`` if the topology does not cover the
    store.
    """

    require_context(request, DependencyInspectionRequest, store, topology)
    service = service_in(topology, request.service_id)
    time_range = resolve_range(store, request.time_range)

    def summary(owner: str, check_type: HealthCheckType, target: str | None) -> CheckSummary:
        checks = checks_for(store, owner, check_type, target, time_range)
        return summarise_checks(check_type, target, checks)

    dependencies = tuple(
        DependencyObservation(
            target_service_id=edge.target_id,
            target_kind=service_in(topology, edge.target_id).kind,
            dependency_kind=edge.kind,
            criticality=edge.criticality,
            dependency_check=summary(service.id, HealthCheckType.DEPENDENCY, edge.target_id),
            target_liveness=summary(edge.target_id, HealthCheckType.LIVENESS, None),
            target_readiness=summary(edge.target_id, HealthCheckType.READINESS, None),
        )
        for edge in sorted(topology.dependencies_of(service.id), key=lambda e: e.target_id)
    )

    dependents = tuple(
        DependentEdge(
            source_service_id=edge.source_id,
            source_kind=service_in(topology, edge.source_id).kind,
            dependency_kind=edge.kind,
            criticality=edge.criticality,
        )
        for edge in sorted(topology.dependents_of(service.id), key=lambda e: e.source_id)
    )

    return DependencyInspection(
        incident_id=store.incident.id,
        service_id=service.id,
        service_kind=service.kind,
        time_range=time_range,
        dependencies=dependencies,
        dependents=dependents,
        dependencies_without_check=tuple(
            item.target_service_id
            for item in dependencies
            if item.dependency_check.observation_count == 0
        ),
    )
