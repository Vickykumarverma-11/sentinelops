"""Incident: what an on-call engineer sees when paged (DOMAIN_MODEL.md §5.3).

An incident carries the alert, its time window and its lifecycle status. It
deliberately carries no scenario id, category or root cause: those belong to
the hidden GroundTruth and must never reach the investigator.
"""

from collections.abc import Mapping
from datetime import timedelta
from types import MappingProxyType
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Strict, StringConstraints, model_validator

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import IncidentStatus, Severity
from sentinelops.domain.errors import InvalidIncidentTransitionError
from sentinelops.domain.identifiers import IncidentId, ServiceId

MAX_INCIDENT_WINDOW = timedelta(hours=6)
TITLE_MIN_LENGTH = 1
TITLE_MAX_LENGTH = 200

# Exactly the edges of the §5.3 state diagram. Anything absent is forbidden,
# including same-state transitions; RESOLVED is terminal.
ALLOWED_INCIDENT_TRANSITIONS: Mapping[IncidentStatus, frozenset[IncidentStatus]] = MappingProxyType(
    {
        IncidentStatus.OPEN: frozenset({IncidentStatus.INVESTIGATING}),
        IncidentStatus.INVESTIGATING: frozenset(
            {
                IncidentStatus.DIAGNOSED,  # outcome DIAGNOSED
                IncidentStatus.INCONCLUSIVE,  # outcome ABSTAINED
                IncidentStatus.OPEN,  # outcome FAILED (retry allowed)
            }
        ),
        IncidentStatus.INCONCLUSIVE: frozenset(
            {IncidentStatus.INVESTIGATING, IncidentStatus.RESOLVED}
        ),
        IncidentStatus.DIAGNOSED: frozenset({IncidentStatus.RESOLVED}),
        IncidentStatus.RESOLVED: frozenset(),
    }
)


class Incident(BaseModel):
    """Immutable incident record. Status changes produce a new instance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: IncidentId
    # Strict(): lax mode would decode bytes/bytearray to str (cf. BUG-001).
    title: Annotated[
        str,
        Strict(),
        StringConstraints(min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH),
    ]
    severity: Severity
    status: IncidentStatus
    reported_service_id: ServiceId
    detected_at: UtcDatetime
    window_start: UtcDatetime
    window_end: UtcDatetime

    @model_validator(mode="after")
    def _validate_time_window(self) -> Self:
        if self.window_start >= self.window_end:
            raise ValueError("window_start must be strictly before window_end")
        if not (self.window_start <= self.detected_at <= self.window_end):
            raise ValueError("detected_at must lie within [window_start, window_end]")
        if self.window_end - self.window_start > MAX_INCIDENT_WINDOW:
            raise ValueError(f"incident window must not exceed {MAX_INCIDENT_WINDOW}")
        return self

    def transition_to(self, new_status: IncidentStatus) -> "Incident":
        """Return a copy of this incident in ``new_status``.

        Raises ``InvalidIncidentTransitionError`` if the lifecycle forbids the
        change, and ``TypeError`` if ``new_status`` is not an ``IncidentStatus``.
        """
        if not isinstance(new_status, IncidentStatus):
            raise TypeError(
                f"new_status must be an IncidentStatus, got {type(new_status).__name__}"
            )
        if new_status not in ALLOWED_INCIDENT_TRANSITIONS[self.status]:
            raise InvalidIncidentTransitionError(self.status, new_status)
        # model_copy(update=...) skips validation, so rebuild through
        # model_validate to re-check every invariant on the new instance.
        return type(self).model_validate({**self.model_dump(), "status": new_status})
