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
