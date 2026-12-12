"""Observable evidence of one simulated incident (M8.2).

``ObservableEvidence`` is the only part of a simulation run meant for future
investigator-facing components (diagnostic tools, the rules engine, the LLM
investigator). It lives in ``evidence/``, which may import only ``domain``
(DOMAIN_MODEL.md §2.2, enforced by T1), so it cannot hold or even name a hidden
simulation type such as ``ResolvedScenarioConfig`` or ``PropagationRecord``.
Every field is a domain type, and extra fields are rejected.

It is a plain, validated bundle, not the sealed ``EvidenceStore`` of
DOMAIN_MODEL.md §6.3: there is no seal or fingerprint yet.
"""

from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.identifiers import IncidentId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot


class ObservableEvidence(BaseModel):
    """Metric snapshots, log events and health checks of one incident, in ID order.

    Validation: the window is non-empty and at most six hours; every item
    belongs to ``incident_id`` and lies inside the inclusive window; evidence
    IDs are unique across all three tuples; each tuple is in strictly
    increasing evidence ID order, so equal content always has one
    representation. ``health_checks`` (M8.3) is required, like the other
    tuples, so a producer cannot omit it by accident; it may be empty.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: IncidentId
    window_start: UtcDatetime
    window_end: UtcDatetime
    metric_snapshots: tuple[MetricSnapshot, ...]
    log_events: tuple[LogEvent, ...]
    health_checks: tuple[HealthCheckResult, ...]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.window_start >= self.window_end:
            raise ValueError("window_start must be before window_end")

        if self.window_end - self.window_start > MAX_INCIDENT_WINDOW:
            raise ValueError(f"incident window must not exceed {MAX_INCIDENT_WINDOW}")

        seen: set[str] = set()

        for name, items in (
            ("metric_snapshots", self.metric_snapshots),
            ("log_events", self.log_events),
            ("health_checks", self.health_checks),
        ):
            _check_items(name, items, self, seen)

        return self


def _check_items(
    name: str,
    items: tuple[Evidence, ...],
    bundle: ObservableEvidence,
    seen: set[str],
) -> None:
    previous: str | None = None

    for item in items:
        if item.incident_id != bundle.incident_id:
            raise ValueError(f"{name}: {item.id} belongs to another incident")

        if not bundle.window_start <= item.timestamp <= bundle.window_end:
            raise ValueError(f"{name}: {item.id} is outside the incident window")

        if item.id in seen:
            raise ValueError(f"{name}: duplicate evidence ID {item.id}")

        if previous is not None and item.id <= previous:
            raise ValueError(f"{name} must be in strictly increasing evidence ID order")

        seen.add(item.id)
        previous = item.id
