"""Evidence and component labelling for the S11 fault categories (ADR-019).

Hidden simulation logic, the counterpart of ``labelling`` (which keeps
serving the redis outage, unchanged). It combines the sealed store with the
hidden run records: the resolved configuration, the category's propagation
record and the observable log streams and events the propagation emitted.
Investigator-facing code must never import it (T1, ADR-003).

**Component roles.** The record's root component is ``root_cause``; the
record's impacted services are ``propagated``; every other topology service is
``unaffected``.

**Evidence roles** (docs/architecture/MULTI_FAULT_SIMULATION.md §5), one per
whole item; an item matching two rules is a ``LabellingError``:

1. liveness/readiness of the root, not ``healthy`` → ``root_cause_signal``;
2. dependency check targeting the root, not ``healthy`` → ``root_cause_signal``;
3. dependency check from a propagated service on another propagated service,
   not ``healthy`` → ``propagated_symptom``;
4. a log event of a fault stream or event at the root, or at a propagated
   service whose ``dependency`` attribute names the root →
   ``root_cause_signal``;
5. a fault-stream log event at a propagated service whose ``dependency``
   names another propagated service → ``propagated_symptom``;
6. a metric snapshot of the root while the fault is active →
   ``root_cause_signal``;
7. a metric snapshot of a propagated service while the fault is active →
   ``propagated_symptom``;
8. anything else → ``background_noise``.

A log event belongs to a stream when service, level and error type are equal
and its attributes contain the stream's attributes (individual events and
summaries alike); a one-off event when service, timestamp, level and message
are equal. INFO recovery and background summary lines belong to no stream.
"""

from collections.abc import Callable
from datetime import datetime

from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.identifiers import EvidenceId, ServiceId
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.simulation.fault_propagation import DEPENDENCY_ATTRIBUTE, FaultPropagation
from sentinelops.simulation.ground_truth import ComponentRole, EvidenceRole
from sentinelops.simulation.labelling import LabellingError
from sentinelops.simulation.scenarios.resolver import ResolvedScenarioConfig

__all__ = ["fault_root_cause", "label_fault_components", "label_fault_evidence"]


def fault_root_cause(config: ResolvedScenarioConfig, propagation: FaultPropagation) -> RootCause:
    """The category from the configuration, the component from the hidden record."""

    _require(config, propagation)
    return RootCause(
        category=RootCauseCategory(config.fault_category.value),
        component_id=propagation.record.root_component(),
    )


def label_fault_components(
    *, root_cause: RootCause, propagation: FaultPropagation, topology: ServiceTopology
) -> dict[ServiceId, ComponentRole]:
    if type(topology) is not ServiceTopology:
        raise TypeError("topology must be a ServiceTopology")
    root, propagated = _roles(root_cause, propagation)
    services = {service.id for service in topology.services}
    unknown = sorted((propagated | {root}) - services)
    if unknown:
        raise LabellingError(f"labelled components are not in the topology: {unknown}")
    return {
        service_id: ComponentRole.ROOT_CAUSE
        if service_id == root
        else ComponentRole.PROPAGATED
        if service_id in propagated
        else ComponentRole.UNAFFECTED
        for service_id in sorted(services)
    }


def label_fault_evidence(
    *,
    store: SealedEvidenceStore,
    root_cause: RootCause,
    config: ResolvedScenarioConfig,
    propagation: FaultPropagation,
) -> dict[EvidenceId, EvidenceRole]:
    if type(store) is not SealedEvidenceStore:
        raise TypeError("store must be a SealedEvidenceStore")
    _require(config, propagation)
    root, propagated = _roles(root_cause, propagation)
    fault = config.fault
    if fault is None:
        raise LabellingError("the run needs fault parameters to be labelled")

    def active(timestamp: datetime) -> bool:
        if timestamp < fault.start_at:
            return False
        if fault.end_at is None or fault.end_at == config.window_end:
            return timestamp <= config.window_end
        return timestamp < fault.end_at

    def fault_log(item: LogEvent) -> bool:
        for stream in propagation.streams:
            if (
                item.service_id == stream.service_id
                and item.level is stream.level
                and item.error_type == stream.error_type
                and all(item.attributes.get(k) == v for k, v in stream.attributes.items())
            ):
                return True
        return any(
            item.service_id == event.service_id
            and item.timestamp == event.timestamp
            and item.level is event.level
            and item.message == event.message
            for event in propagation.events
        )

    def unhealthy(item: HealthCheckResult) -> bool:
        return item.status is not HealthStatus.HEALTHY

    def dependency(item: LogEvent) -> object:
        return item.attributes.get(DEPENDENCY_ATTRIBUTE)

    signal, symptom = EvidenceRole.ROOT_CAUSE_SIGNAL, EvidenceRole.PROPAGATED_SYMPTOM
    rules: tuple[tuple[str, Callable[[Evidence], bool], EvidenceRole], ...] = (
        (
            "root liveness/readiness not healthy",
            lambda i: (
                type(i) is HealthCheckResult
                and i.service_id == root
                and i.check_type is not HealthCheckType.DEPENDENCY
                and unhealthy(i)
            ),
            signal,
        ),
        (
            "dependency check on the root not healthy",
            lambda i: (
                type(i) is HealthCheckResult
                and i.check_type is HealthCheckType.DEPENDENCY
                and i.target_service_id == root
                and unhealthy(i)
            ),
            signal,
        ),
        (
            "dependency check between propagated services not healthy",
            lambda i: (
                type(i) is HealthCheckResult
                and i.check_type is HealthCheckType.DEPENDENCY
                and i.service_id in propagated
                and i.target_service_id in propagated
                and unhealthy(i)
            ),
            symptom,
        ),
        (
            "fault log at the root or naming the root",
            lambda i: (
                type(i) is LogEvent
                and fault_log(i)
                and (i.service_id == root or (i.service_id in propagated and dependency(i) == root))
            ),
            signal,
        ),
        (
            "fault log naming a propagated service",
            lambda i: (
                type(i) is LogEvent
                and fault_log(i)
                and i.service_id in propagated
                and dependency(i) in propagated
            ),
            symptom,
        ),
        (
            "root snapshot during the fault",
            lambda i: type(i) is MetricSnapshot and i.service_id == root and active(i.timestamp),
            signal,
        ),
        (
            "propagated snapshot during the fault",
            lambda i: (
                type(i) is MetricSnapshot and i.service_id in propagated and active(i.timestamp)
            ),
            symptom,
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


def _require(config: ResolvedScenarioConfig, propagation: FaultPropagation) -> None:
    if type(config) is not ResolvedScenarioConfig:
        raise TypeError("config must be a ResolvedScenarioConfig")
    if type(propagation) is not FaultPropagation:
        raise TypeError("propagation must be a FaultPropagation")


def _roles(root_cause: RootCause, propagation: FaultPropagation) -> tuple[str, frozenset[str]]:
    if type(root_cause) is not RootCause:
        raise TypeError("root_cause must be a RootCause")
    root = propagation.record.root_component()
    if root_cause.component_id != root:
        raise LabellingError(f"root cause {root_cause.component_id} does not match the record")
    propagated = frozenset(propagation.record.impacts)
    if root in propagated:
        raise LabellingError(f"root-cause component {root} cannot also be propagated")
    return root, propagated
