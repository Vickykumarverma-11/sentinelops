"""Deterministic diagnostic tools over a sealed evidence store (AI_INVESTIGATOR.md §5).

Six read-only tools, each a plain function taking its own strict request
model plus the allow-listed context (``SealedEvidenceStore`` and, for service
tools, ``ServiceTopology``) and returning a strict, frozen report model:

- ``get_incident_details``: the incident and evidence counts by type.
- ``get_service_health``: liveness, readiness and dependency checks over time.
- ``query_service_logs``: filtered, paginated log events.
- ``get_service_metrics``: observed metric series and calculated statistics.
- ``inspect_dependencies``: direct edges and the observed health of each dependency.
- ``analyse_error_patterns``: counts and groupings of warning and error logs.

Built on them (S8): ``validate_diagnosis``, the deterministic evidence
validator, and ``investigate_incident``, the ``rules-v1`` baseline
investigator (cache outages only). S9.1: ``claim_construction.construct_claims``
builds claims for a model-based investigator from the stored records alone.

The tools report observations; none of them decides a root cause. This package
may import only ``domain`` and ``evidence`` (DOMAIN_MODEL.md §2.2, T1) and has
no dependency on LangGraph, FastAPI or any model provider.
"""

from sentinelops.diagnostics.dependencies import (
    DependencyInspection,
    DependencyInspectionRequest,
    inspect_dependencies,
)
from sentinelops.diagnostics.error_patterns import (
    ErrorPatternReport,
    ErrorPatternRequest,
    analyse_error_patterns,
)
from sentinelops.diagnostics.errors import (
    DiagnosticError,
    DiagnosticInputError,
    IncidentMismatchError,
    MetricNotApplicableError,
    TimeRangeOutsideWindowError,
    TopologyMismatchError,
    UnknownServiceError,
)
from sentinelops.diagnostics.health import (
    ServiceHealthReport,
    ServiceHealthRequest,
    get_service_health,
)
from sentinelops.diagnostics.incident import (
    IncidentDetails,
    IncidentDetailsRequest,
    get_incident_details,
)
from sentinelops.diagnostics.investigator import (
    RulesInvestigationRequest,
    investigate_incident,
)
from sentinelops.diagnostics.logs import LogQueryRequest, LogQueryResult, query_service_logs
from sentinelops.diagnostics.metrics import (
    ServiceMetricsReport,
    ServiceMetricsRequest,
    get_service_metrics,
)
from sentinelops.diagnostics.models import ObservedHealth, TimeRange
from sentinelops.diagnostics.validator import validate_diagnosis

__all__ = [
    "DependencyInspection",
    "DependencyInspectionRequest",
    "DiagnosticError",
    "DiagnosticInputError",
    "ErrorPatternReport",
    "ErrorPatternRequest",
    "IncidentDetails",
    "IncidentDetailsRequest",
    "IncidentMismatchError",
    "LogQueryRequest",
    "LogQueryResult",
    "MetricNotApplicableError",
    "ObservedHealth",
    "RulesInvestigationRequest",
    "ServiceHealthReport",
    "ServiceHealthRequest",
    "ServiceMetricsReport",
    "ServiceMetricsRequest",
    "TimeRange",
    "TimeRangeOutsideWindowError",
    "TopologyMismatchError",
    "UnknownServiceError",
    "analyse_error_patterns",
    "get_incident_details",
    "get_service_health",
    "get_service_metrics",
    "inspect_dependencies",
    "investigate_incident",
    "query_service_logs",
    "validate_diagnosis",
]
