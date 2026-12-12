"""Evidence and component labelling for a redis outage (S6; Decisions 1–2).

Hidden simulation logic: it turns a sealed evidence store plus the hidden run
records (resolved configuration, propagation record) into the role mappings a
``GroundTruth`` holds. Investigator-facing code must never import it (T1,
ADR-003); only ``simulation`` modules do.

**Fault-affected components** are derived from the propagation record, not from
the topology:

- *affected callers*: sources of ``cache`` edges to the root-cause component
  whose propagation entry has a non-zero fallback volume or added database
  load;
- *affected databases*: when the record's total added database load is
  non-zero, the targets of the ``database`` edges of affected callers that
  themselves add database load.

A dependency alone never makes a component affected.

**Component roles (Decision 2).** The root-cause component is ``root_cause``;
affected callers and databases are ``propagated`` (a non-zero
fault-attributable metric effect, not "unhealthy"); every other topology
service is ``unaffected``.

**Evidence roles (Decision 1).** A role applies to a whole evidence item, from
its type, content, timestamp and owning service:

1. a health check of the root-cause component, liveness or readiness, status
   ``unhealthy`` → ``root_cause_signal``;
2. a dependency health check targeting the root-cause component, status
   ``unhealthy`` → ``root_cause_signal``;
3. a ``warning`` log event with error type ``CacheUnavailableError`` →
   ``root_cause_signal``;
4. a metric snapshot of an affected caller, taken while the fault is active →
   ``root_cause_signal``;
5. a metric snapshot of an affected database, taken while the fault is active
   → ``propagated_symptom``;
6. anything else → ``background_noise``.

An item matching more than one rule is a contradiction and raises
``LabellingError``. The fault is active over ``[start_at, end_at)``, as for
metric effects (``metrics.effects``); a fault without ``end_at`` or ending at
the window end lasts through the inclusive window end.

Only ``redis_outage`` is supported, like ``PropagationRecord``; other
categories raise ``LabellingError``. Evidence IDs and their order play no part
in any rule.
"""

from collections.abc import Callable
from datetime import datetime

from sentinelops.domain.enums import DependencyKind, HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.identifiers import EvidenceId, ServiceId
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.simulation.ground_truth import ComponentRole, EvidenceRole, PropagationRecord
from sentinelops.simulation.log_specs.planner import CACHE_ERROR_TYPE
from sentinelops.simulation.scenarios.models import FaultCategory
from sentinelops.simulation.scenarios.resolver import ResolvedScenarioConfig

__all__ = [
    "LabellingError",
    "label_components",
    "label_evidence",
    "redis_outage_root_cause",
]


class LabellingError(Exception):
    """The run cannot be labelled: unsupported category, inconsistent records or a
    contradictory evidence item."""


def redis_outage_root_cause(config: ResolvedScenarioConfig) -> RootCause:
    """The root cause of a redis outage: the single target of the ``cache`` edges."""

    _require_type("config", config, ResolvedScenarioConfig)
    _require_redis_outage(config)

    targets = sorted(
        {edge.target_id for edge in config.edges.values() if edge.kind is DependencyKind.CACHE}
    )
    if len(targets) != 1:
        raise LabellingError(f"expected exactly one cache component, got {targets}")

    return RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id=targets[0])


def label_components(
    *,
    root_cause: RootCause,
    config: ResolvedScenarioConfig,
    propagation: PropagationRecord,
    topology: ServiceTopology,
) -> dict[ServiceId, ComponentRole]:
    """One role for every topology service, sorted by service ID (Decision 2)."""

    _require_type("topology", topology, ServiceTopology)
    callers, databases = _affected(root_cause, config, propagation)
    propagated = callers | databases

    if root_cause.component_id in propagated:
        raise LabellingError(
            f"root-cause component {root_cause.component_id} cannot also be propagated"
        )

    services = {service.id for service in topology.services}
    unknown = sorted((propagated | {root_cause.component_id}) - services)
    if unknown:
        raise LabellingError(f"labelled components are not in the topology: {unknown}")

    roles: dict[ServiceId, ComponentRole] = {}
    for service_id in sorted(services):
        if service_id == root_cause.component_id:
            roles[service_id] = ComponentRole.ROOT_CAUSE
        elif service_id in propagated:
            roles[service_id] = ComponentRole.PROPAGATED
        else:
            roles[service_id] = ComponentRole.UNAFFECTED

    return roles


def label_evidence(
    *,
    store: SealedEvidenceStore,
    root_cause: RootCause,
    config: ResolvedScenarioConfig,
    propagation: PropagationRecord,
) -> dict[EvidenceId, EvidenceRole]:
    """Exactly one role for every item in ``store``, sorted by evidence ID (Decision 1)."""

    _require_type("store", store, SealedEvidenceStore)
    callers, databases = _affected(root_cause, config, propagation)
    root = root_cause.component_id

    def fault_active(timestamp: datetime) -> bool:
        return _fault_active(timestamp, config)

    rules: tuple[tuple[str, Callable[[Evidence], bool], EvidenceRole], ...] = (
        (
            "unhealthy root-cause liveness/readiness check",
            lambda item: (
                type(item) is HealthCheckResult
                and item.service_id == root
                and item.check_type in (HealthCheckType.LIVENESS, HealthCheckType.READINESS)
                and item.status is HealthStatus.UNHEALTHY
            ),
            EvidenceRole.ROOT_CAUSE_SIGNAL,
        ),
        (
            "unhealthy dependency check on the root-cause component",
            lambda item: (
                type(item) is HealthCheckResult
                and item.check_type is HealthCheckType.DEPENDENCY
                and item.target_service_id == root
                and item.status is HealthStatus.UNHEALTHY
            ),
            EvidenceRole.ROOT_CAUSE_SIGNAL,
        ),
        (
            f"{CACHE_ERROR_TYPE} warning",
            lambda item: (
                type(item) is LogEvent
                and item.level is LogLevel.WARNING
                and item.error_type == CACHE_ERROR_TYPE
            ),
            EvidenceRole.ROOT_CAUSE_SIGNAL,
        ),
        (
            "affected caller snapshot during the fault",
            lambda item: (
                type(item) is MetricSnapshot
                and item.service_id in callers
                and fault_active(item.timestamp)
            ),
            EvidenceRole.ROOT_CAUSE_SIGNAL,
        ),
        (
            "affected database snapshot during the fault",
            lambda item: (
                type(item) is MetricSnapshot
                and item.service_id in databases
                and fault_active(item.timestamp)
            ),
            EvidenceRole.PROPAGATED_SYMPTOM,
        ),
    )

    roles: dict[EvidenceId, EvidenceRole] = {}
    for evidence_id in sorted(store.evidence_ids):
        item = store.get(evidence_id)
        matched = [(name, role) for name, predicate, role in rules if predicate(item)]

        if len(matched) > 1:
            raise LabellingError(
                f"{evidence_id} matches more than one rule: {[name for name, _ in matched]}"
            )

        roles[evidence_id] = matched[0][1] if matched else EvidenceRole.BACKGROUND_NOISE

    return roles


# --- Helpers ----------------------------------------------------------------------------


def _require_type(name: str, value: object, expected: type) -> None:
    if type(value) is not expected:
        raise TypeError(f"{name} must be a {expected.__name__}, got {type(value).__name__}")


def _require_redis_outage(config: ResolvedScenarioConfig) -> None:
    if config.fault_category is not FaultCategory.REDIS_OUTAGE:
        raise LabellingError(
            f"labelling is defined only for redis_outage so far, not "
            f"'{config.fault_category.value}'"
        )

    if config.fault is None:
        raise LabellingError("a redis_outage run needs fault parameters to be labelled")


def _affected(
    root_cause: RootCause, config: ResolvedScenarioConfig, propagation: PropagationRecord
) -> tuple[frozenset[ServiceId], frozenset[ServiceId]]:
    """(affected callers, affected databases), from the propagation record."""

    _require_type("root_cause", root_cause, RootCause)
    _require_type("config", config, ResolvedScenarioConfig)
    _require_type("propagation", propagation, PropagationRecord)
    _require_redis_outage(config)

    if root_cause.category is not RootCauseCategory.REDIS_OUTAGE:
        raise LabellingError(
            f"root cause {root_cause.category.value} does not match the redis_outage run"
        )

    callers: set[ServiceId] = set()
    loading_callers: set[ServiceId] = set()

    for edge_id, effect in propagation.edges.items():
        edge = config.edges.get(edge_id)
        if (
            edge is None
            or edge.kind is not DependencyKind.CACHE
            or edge.target_id != root_cause.component_id
        ):
            raise LabellingError(
                f"propagation edge {edge_id.value} is not a cache edge to "
                f"{root_cause.component_id} in the resolved configuration"
            )

        if effect.fallback_requests_per_s > 0 or effect.added_db_queries_per_s > 0:
            callers.add(edge.source_id)
        if effect.added_db_queries_per_s > 0:
            loading_callers.add(edge.source_id)

    databases: set[ServiceId] = set()
    if propagation.added_db_queries_per_s > 0:
        databases = {
            edge.target_id
            for edge in config.edges.values()
            if edge.kind is DependencyKind.DATABASE and edge.source_id in loading_callers
        }
        if not databases:
            raise LabellingError("added database load has no database edge from a caller")

    return frozenset(callers), frozenset(databases)


def _fault_active(timestamp: datetime, config: ResolvedScenarioConfig) -> bool:
    fault = config.fault
    if fault is None:  # already rejected by _require_redis_outage
        raise LabellingError("a redis_outage run needs fault parameters to be labelled")

    if timestamp < fault.start_at:
        return False

    if fault.end_at is None or fault.end_at == config.window_end:
        return timestamp <= config.window_end

    return timestamp < fault.end_at
