"""Domain-level exceptions.

Every rule violation raised by domain logic (as opposed to field validation,
which surfaces as a Pydantic ``ValidationError``) derives from ``DomainError``
so callers can handle domain failures without catching unrelated exceptions.
"""

from sentinelops.domain.enums import IncidentStatus


class DomainError(Exception):
    """Base class for all domain rule violations."""


class InvalidIncidentTransitionError(DomainError):
    """Raised when an incident status change is not permitted by the lifecycle."""

    def __init__(self, current: IncidentStatus, requested: IncidentStatus) -> None:
        self.current = current
        self.requested = requested
        super().__init__(
            f"Illegal incident status transition: {current.value} -> {requested.value}"
        )


class HealthCheckTopologyError(DomainError):
    """Raised when a health-check result is inconsistent with the service topology.

    Carries the checking service and, for dependency checks, the target, so
    callers can report the offending observation without parsing the message.
    """

    def __init__(self, message: str, service_id: str, target_service_id: str | None = None) -> None:
        self.service_id = service_id
        self.target_service_id = target_service_id
        super().__init__(message)


class UnknownHealthCheckServiceError(HealthCheckTopologyError):
    """The service performing the check is not part of the topology."""

    def __init__(self, service_id: str, target_service_id: str | None = None) -> None:
        super().__init__(
            f"Health-check service does not exist in topology: {service_id}",
            service_id,
            target_service_id,
        )


class InvalidDependencyCheckCallerError(HealthCheckTopologyError):
    """A non-application service performed a dependency check (DOMAIN_MODEL.md §5.7)."""

    def __init__(self, service_id: str, target_service_id: str | None) -> None:
        super().__init__(
            "Only application services can perform dependency checks",
            service_id,
            target_service_id,
        )


class UnknownDependencyEdgeError(HealthCheckTopologyError):
    """A dependency check names a target that is not a topology edge of the caller."""

    def __init__(self, service_id: str, target_service_id: str | None) -> None:
        super().__init__(
            f"Dependency edge does not exist: {service_id} -> {target_service_id}",
            service_id,
            target_service_id,
        )


class MetricApplicabilityError(DomainError):
    """Raised when metric names do not match what the topology says a service reports.

    Carries the service and the offending metric names (string values, in
    ``MetricName`` declaration order, unknown names last and sorted), so callers
    can report the problem without parsing the message (ADR-013 D10, D17).
    """

    def __init__(self, message: str, service_id: str, metric_names: tuple[str, ...]) -> None:
        self.service_id = service_id
        self.metric_names = metric_names
        super().__init__(message)


class UnknownMetricServiceError(MetricApplicabilityError):
    """The service a metric snapshot belongs to is not part of the topology."""

    def __init__(self, service_id: str) -> None:
        super().__init__(f"Metric service does not exist in topology: {service_id}", service_id, ())


class UnexpectedMetricsError(MetricApplicabilityError):
    """Metrics that are not documented as applicable to the service (including TBD)."""

    def __init__(self, service_id: str, metric_names: tuple[str, ...]) -> None:
        super().__init__(
            f"Metrics not applicable to service '{service_id}': {list(metric_names)}",
            service_id,
            metric_names,
        )


class MissingApplicableMetricsError(MetricApplicabilityError):
    """Applicable metrics that the service did not report."""

    def __init__(self, service_id: str, metric_names: tuple[str, ...]) -> None:
        super().__init__(
            f"Missing applicable metrics for service '{service_id}': {list(metric_names)}",
            service_id,
            metric_names,
        )


class RootCauseTopologyError(DomainError):
    """Raised when a root cause does not fit the service topology (DOMAIN_MODEL.md §5.4).

    Carries the category (a ``RootCauseCategory``, which is a ``str``) and the
    component, so callers can report the claim without parsing the message.
    """

    def __init__(self, message: str, category: str, component_id: str) -> None:
        self.category = category
        self.component_id = component_id
        super().__init__(message)


class UnknownRootCauseComponentError(RootCauseTopologyError):
    """The root-cause component is not part of the topology."""

    def __init__(self, category: str, component_id: str) -> None:
        super().__init__(
            f"Root-cause component does not exist in topology: {component_id}",
            category,
            component_id,
        )


class IncompatibleRootCauseComponentError(RootCauseTopologyError):
    """The component is not one the root-cause category permits (§5.4)."""

    def __init__(self, category: str, component_id: str, requirement: str) -> None:
        super().__init__(
            f"Root-cause component '{component_id}' is not permitted for category "
            f"'{category}': {requirement}",
            category,
            component_id,
        )


class UnknownLogEventServiceError(DomainError):
    """The service a log event belongs to is not part of the topology."""

    def __init__(self, service_id: str) -> None:
        self.service_id = service_id
        super().__init__(f"Log-event service does not exist in topology: {service_id}")
