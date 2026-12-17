"""Tool 4: ``get_service_metrics`` (AI_INVESTIGATOR.md §5.2).

Returns one series per requested metric of one service in a time range.

- **Which metrics.** By default every metric the topology says the service
  reports (``evidence.validation.applicable_metric_names``, ADR-013 D5, D10);
  a service may report none (D16, e.g. a cache). Names outside ``MetricName``
  are rejected by the request model; a valid name the service does not report
  raises ``MetricNotApplicableError``.
- **Observed values** are copied from the snapshots, one point per snapshot
  that carries the metric, ordered by timestamp then evidence ID. Two
  snapshots with the same timestamp are both kept. Nothing is interpolated or
  filled in.
- **Calculated values** (``calculated``) are count, minimum, maximum and the
  arithmetic mean over *every* observed point in the range, not only the
  returned ones. Each series has one unit (``METRIC_REGISTRY``) and values are
  never combined across metrics, so no incompatible units are mixed. With no
  points, ``calculated`` is ``None``.
- **Missing data.** ``applicable_metrics`` lists what the service reports at
  all (empty for a service with no metrics by design, so that is not mistaken
  for missing data). ``snapshot_count`` counts the service's snapshots in the
  range and ``missing_count`` those without this metric. An empty range gives
  empty series, not zeros.
- **Bounds.** Points per series are capped at ``max_points`` (earliest first)
  and ``omitted_points`` reports the rest.
"""

import math
from typing import Annotated, Self

from pydantic import Field, NonNegativeInt, model_validator

from sentinelops.diagnostics.context import require_context, resolve_range, select, service_in
from sentinelops.diagnostics.errors import MetricNotApplicableError
from sentinelops.diagnostics.models import DiagnosticModel, DiagnosticRequest, TimeRange
from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_registry import METRIC_REGISTRY
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.evidence.validation import applicable_metric_names

DEFAULT_MAX_POINTS = 50
MAX_POINTS_LIMIT = 500


class ServiceMetricsRequest(DiagnosticRequest):
    service_id: ServiceId
    metric_names: Annotated[tuple[MetricName, ...], Field(min_length=1)] | None = None
    time_range: TimeRange | None = None  # None: the whole incident window
    max_points: Annotated[int, Field(ge=1, le=MAX_POINTS_LIMIT)] = DEFAULT_MAX_POINTS

    @model_validator(mode="after")
    def _unique_names(self) -> Self:
        if self.metric_names is not None and len(set(self.metric_names)) != len(self.metric_names):
            raise ValueError("metric_names must not repeat a metric")
        return self


class MetricPoint(DiagnosticModel):
    """One observed value, as recorded in a snapshot."""

    evidence_id: EvidenceId
    timestamp: UtcDatetime
    value: float


class MetricStatistics(DiagnosticModel):
    """Calculated over every observed point of the series in the range."""

    count: Annotated[int, Field(ge=1)]
    min: float
    max: float
    mean: float
    min_evidence_id: EvidenceId  # earliest point with the minimum
    max_evidence_id: EvidenceId  # earliest point with the maximum


class MetricSeries(DiagnosticModel):
    metric_name: MetricName
    unit: str
    observed: tuple[MetricPoint, ...]
    omitted_points: NonNegativeInt
    missing_count: NonNegativeInt
    calculated: MetricStatistics | None


class ServiceMetricsReport(DiagnosticModel):
    incident_id: IncidentId
    service_id: ServiceId
    service_kind: ServiceKind
    applicable_metrics: tuple[MetricName, ...]  # what the service reports at all
    time_range: TimeRange
    snapshot_count: NonNegativeInt
    series: tuple[MetricSeries, ...]  # MetricName declaration order


def get_service_metrics(
    request: ServiceMetricsRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> ServiceMetricsReport:
    """Return observed series and calculated statistics for the service's metrics.

    Raises ``TypeError`` for a non-allow-listed argument type,
    ``IncidentMismatchError``, ``UnknownServiceError``,
    ``TimeRangeOutsideWindowError`` or ``MetricNotApplicableError`` for a
    request that does not fit this incident, and ``TopologyMismatchError`` if
    the topology does not cover the store.
    """

    require_context(request, ServiceMetricsRequest, store, topology)
    service = service_in(topology, request.service_id)
    time_range = resolve_range(store, request.time_range)

    applicable = applicable_metric_names(service.id, topology)

    if request.metric_names is None:
        names = applicable
    else:
        not_reported = [name for name in request.metric_names if name not in applicable]
        if not_reported:
            raise MetricNotApplicableError(
                service.id, tuple(name.value for name in MetricName if name in not_reported)
            )
        names = tuple(name for name in MetricName if name in request.metric_names)

    snapshots = select(store.metric_snapshots, service.id, time_range)

    return ServiceMetricsReport(
        incident_id=store.incident.id,
        service_id=service.id,
        service_kind=service.kind,
        applicable_metrics=applicable,
        time_range=time_range,
        snapshot_count=len(snapshots),
        series=tuple(_series(name, snapshots, request.max_points) for name in names),
    )


def _series(
    name: MetricName, snapshots: tuple[MetricSnapshot, ...], max_points: int
) -> MetricSeries:
    points = tuple(
        MetricPoint(
            evidence_id=snapshot.id, timestamp=snapshot.timestamp, value=snapshot.values[name]
        )
        for snapshot in snapshots
        if name in snapshot.values
    )
    unit = METRIC_REGISTRY.get(name).unit

    if unit is None:  # the registry test keeps every registered unit set (ADR-013 D20)
        raise ValueError(f"metric '{name.value}' has no unit")

    return MetricSeries(
        metric_name=name,
        unit=unit,
        observed=points[:max_points],
        omitted_points=max(len(points) - max_points, 0),
        missing_count=len(snapshots) - len(points),
        calculated=_statistics(points),
    )


def _statistics(points: tuple[MetricPoint, ...]) -> MetricStatistics | None:
    if not points:
        return None

    values = [point.value for point in points]
    low, high = min(values), max(values)

    return MetricStatistics(
        count=len(values),
        min=low,
        max=high,
        mean=math.fsum(values) / len(values),
        min_evidence_id=next(point.evidence_id for point in points if point.value == low),
        max_evidence_id=next(point.evidence_id for point in points if point.value == high),
    )
