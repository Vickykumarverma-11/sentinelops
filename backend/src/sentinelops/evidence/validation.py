"""Cross-object validation for evidence against the service topology."""

from collections.abc import Iterable

from sentinelops.domain.enums import HealthCheckType, ServiceKind
from sentinelops.domain.errors import (
    InvalidDependencyCheckCallerError,
    MissingApplicableMetricsError,
    UnexpectedMetricsError,
    UnknownDependencyEdgeError,
    UnknownHealthCheckServiceError,
    UnknownLogEventServiceError,
    UnknownMetricServiceError,
)
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_registry import METRIC_REGISTRY, Applicability
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.topology import ServiceTopology


def validate_health_check_topology(
    result: HealthCheckResult,
    topology: ServiceTopology,
) -> None:
    """Validate service membership, caller kind and dependency edge.

    Raises a ``HealthCheckTopologyError`` subclass (a ``DomainError``) on the
    first violation, checked in this order:

    - ``UnknownHealthCheckServiceError``: ``service_id`` is not in the topology.
    - ``InvalidDependencyCheckCallerError``: a non-application service
      performed a dependency check.
    - ``UnknownDependencyEdgeError``: ``service_id -> target_service_id`` is
      not an edge of the topology.
    """

    service_by_id = {service.id: service for service in topology.services}

    caller = service_by_id.get(result.service_id)

    if caller is None:
        raise UnknownHealthCheckServiceError(result.service_id, result.target_service_id)

    if result.check_type != HealthCheckType.DEPENDENCY:
        return

    if caller.kind != ServiceKind.APPLICATION:
        raise InvalidDependencyCheckCallerError(result.service_id, result.target_service_id)

    dependencies = topology.dependencies_of(result.service_id)

    valid_targets = {dependency.target_id for dependency in dependencies}

    if result.target_service_id not in valid_targets:
        raise UnknownDependencyEdgeError(result.service_id, result.target_service_id)


def applicable_metric_names(service_id: str, topology: ServiceTopology) -> tuple[MetricName, ...]:
    """Return the metrics documented as applicable to ``service_id``.

    A metric applies when ``METRIC_REGISTRY`` marks it ``APPLICABLE`` for the
    service's kind and, if the spec names a ``requires_dependency_kind`` (D5),
    the service has at least one outgoing dependency of that kind. ``TBD`` and
    ``NOT_APPLICABLE`` cells never apply (ADR-013 D10). The result is in
    ``MetricName`` declaration order and may be empty (D16).

    Raises ``TypeError`` if ``service_id`` is not a ``str`` or ``topology`` is not
    a ``ServiceTopology``, and ``UnknownMetricServiceError`` if the service is not
    in the topology.
    """

    if not isinstance(service_id, str):
        raise TypeError("service_id must be a str")

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    service = next((s for s in topology.services if s.id == service_id), None)

    if service is None:
        raise UnknownMetricServiceError(service_id)

    dependency_kinds = {dependency.kind for dependency in topology.dependencies_of(service_id)}

    return tuple(
        spec.name
        for spec in METRIC_REGISTRY.specs
        if spec.applicability_for(service.kind) is Applicability.APPLICABLE
        and (
            spec.requires_dependency_kind is None
            or spec.requires_dependency_kind in dependency_kinds
        )
    )


def _metric_name_set(metric_names: object) -> set[str]:
    """Return the names as a set, requiring an iterable of ``str`` (not a bare str)."""

    if isinstance(metric_names, (str, bytes, bytearray)) or not isinstance(metric_names, Iterable):
        raise TypeError("metric_names must be an iterable of str (a single string is not accepted)")

    names = tuple(metric_names)

    if not all(isinstance(name, str) for name in names):
        raise TypeError("metric_names must be an iterable of str")

    return {str(name) for name in names}


def _ordered(names: set[str]) -> tuple[str, ...]:
    """Known names in declaration order, then unknown names sorted."""

    known = tuple(name.value for name in MetricName if name.value in names)
    unknown = tuple(sorted(names - set(known)))

    return known + unknown


def validate_metric_names_for_service(
    service_id: str,
    metric_names: Iterable[str],
    topology: ServiceTopology,
) -> None:
    """Require ``metric_names`` to be exactly the metrics applicable to the service.

    Raises, in this order:

    - ``TypeError``: ``service_id`` is not a ``str``, ``metric_names`` is not an
      iterable of ``str`` (a bare string is rejected), or ``topology`` is not a
      ``ServiceTopology``.
    - ``UnknownMetricServiceError``: the service is not in the topology.
    - ``UnexpectedMetricsError``: a name is not applicable to the service,
      including TBD cells and names outside ``MetricName``.
    - ``MissingApplicableMetricsError``: an applicable metric is absent (D10).
    """

    actual = _metric_name_set(metric_names)
    expected = {name.value for name in applicable_metric_names(service_id, topology)}

    unexpected = actual - expected

    if unexpected:
        raise UnexpectedMetricsError(service_id, _ordered(unexpected))

    missing = expected - actual

    if missing:
        raise MissingApplicableMetricsError(service_id, _ordered(missing))


def validate_metric_snapshot_topology(snapshot: MetricSnapshot, topology: ServiceTopology) -> None:
    """Validate a snapshot's metric set against the topology (ADR-013 D5, D7, D10).

    Snapshot-only rules (bounds, whole numbers, consistency) are already enforced
    when the ``MetricSnapshot`` is constructed. Raises the
    ``MetricApplicabilityError`` subclasses listed in
    ``validate_metric_names_for_service``.
    """

    if not isinstance(snapshot, MetricSnapshot):
        raise TypeError("snapshot must be a MetricSnapshot")

    validate_metric_names_for_service(snapshot.service_id, snapshot.values.keys(), topology)


def validate_log_event_topology(event: LogEvent, topology: ServiceTopology) -> None:
    """Require the log event's service to exist in the topology.

    Raises ``TypeError`` if ``event`` is not a ``LogEvent`` or ``topology`` not a
    ``ServiceTopology``, and ``UnknownLogEventServiceError`` (a ``DomainError``)
    if ``event.service_id`` is not a topology service. Log events carry no other
    topology reference (DOMAIN_MODEL.md §5.5).
    """

    if not isinstance(event, LogEvent):
        raise TypeError("event must be a LogEvent")

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    if all(service.id != event.service_id for service in topology.services):
        raise UnknownLogEventServiceError(event.service_id)
