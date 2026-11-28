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
