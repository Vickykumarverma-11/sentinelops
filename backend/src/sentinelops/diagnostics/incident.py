"""Tool 1: ``get_incident_details`` (AI_INVESTIGATOR.md §5.2).

Returns what an on-call engineer sees when paged: the ``Incident`` fields and
how much evidence of each type the store holds. ``Incident`` has no scenario,
category or root cause (DOMAIN_MODEL.md §5.3), and the store fingerprint is an
integrity value for evaluation, not investigation data, so neither can appear.
"""

from pydantic import NonNegativeInt

from sentinelops.diagnostics.context import require_store
from sentinelops.diagnostics.models import DiagnosticModel, DiagnosticRequest, TimeRange
from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import IncidentStatus, Severity
from sentinelops.domain.identifiers import IncidentId, ServiceId
from sentinelops.evidence.store import SealedEvidenceStore


class IncidentDetailsRequest(DiagnosticRequest):
    """Only the incident ID: the tool has no other parameter."""


class EvidenceCounts(DiagnosticModel):
    metric_snapshots: NonNegativeInt
    log_events: NonNegativeInt
    health_checks: NonNegativeInt
    total: NonNegativeInt


class IncidentDetails(DiagnosticModel):
    incident_id: IncidentId
    title: str
    severity: Severity
    status: IncidentStatus
    reported_service_id: ServiceId
    detected_at: UtcDatetime
    window: TimeRange
    evidence_counts: EvidenceCounts


def get_incident_details(
    request: IncidentDetailsRequest, *, store: SealedEvidenceStore
) -> IncidentDetails:
    """Return the incident's observable details and evidence counts by type.

    Raises ``TypeError`` for a non-allow-listed argument type and
    ``IncidentMismatchError`` when the request names another incident.
    """

    require_store(request, IncidentDetailsRequest, store)

    incident = store.incident
    metrics = len(store.metric_snapshots)
    logs = len(store.log_events)
    checks = len(store.health_checks)

    return IncidentDetails(
        incident_id=incident.id,
        title=incident.title,
        severity=incident.severity,
        status=incident.status,
        reported_service_id=incident.reported_service_id,
        detected_at=incident.detected_at,
        window=TimeRange(start=incident.window_start, end=incident.window_end),
        evidence_counts=EvidenceCounts(
            metric_snapshots=metrics,
            log_events=logs,
            health_checks=checks,
            total=metrics + logs + checks,
        ),
    )
