"""Types shared by the diagnostic tools.

Each tool module defines its own request and report models; this module holds
the pieces several tools use. Every model is frozen, forbids extra fields and
is strict, so a tool call parses exactly or fails (AI_INVESTIGATOR.md §5.1,
§5.3). JSON input (the form a model's tool call arrives in) still accepts ISO
8601 datetimes and enum values.

Field names avoid the T2 label vocabulary (DOMAIN_MODEL.md §6.2), and the
shapes have no place for a scenario, category or role: a report can only carry
what the sealed store and the topology already show.
"""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, NonNegativeInt, model_validator

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId

MODEL_CONFIG = ConfigDict(frozen=True, extra="forbid", strict=True)


class DiagnosticModel(BaseModel):
    """Base for every diagnostic request and report model."""

    model_config = MODEL_CONFIG


class DiagnosticRequest(DiagnosticModel):
    """Base for tool requests: every call is scoped to one incident (§5.1)."""

    incident_id: IncidentId


class TimeRange(DiagnosticModel):
    """An inclusive time range. ``start == end`` selects a single instant."""

    start: UtcDatetime
    end: UtcDatetime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("time range start must not be after its end")
        return self


class ObservedHealth(StrEnum):
    """What the evidence shows about one health signal in a time range.

    The first four are ``HealthStatus`` values as reported. ``NO_OBSERVATION``
    means no check of that kind exists in the range; it is never reported as
    healthy.
    """

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"
    NO_OBSERVATION = "no_observation"


def observed(status: HealthStatus) -> ObservedHealth:
    return ObservedHealth(status.value)


class StatusCounts(DiagnosticModel):
    """Number of checks per reported status."""

    healthy: NonNegativeInt
    degraded: NonNegativeInt
    unhealthy: NonNegativeInt
    unknown: NonNegativeInt


class CheckSummary(DiagnosticModel):
    """One health signal (a check type, and the target for dependency checks) in a range.

    ``latest_state`` is the status of the latest check in the range, or
    ``no_observation`` when there is none; the ``first_*``/``latest_*`` fields
    are then ``None``.
    """

    check_type: HealthCheckType
    target_service_id: ServiceId | None
    latest_state: ObservedHealth
    observation_count: NonNegativeInt
    status_counts: StatusCounts
    first_observed_at: UtcDatetime | None
    latest_observed_at: UtcDatetime | None
    first_evidence_id: EvidenceId | None
    latest_evidence_id: EvidenceId | None
