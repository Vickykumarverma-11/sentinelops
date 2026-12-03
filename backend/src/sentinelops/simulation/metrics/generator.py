"""Deterministic generation of MetricSnapshot evidence for one incident.

Inputs are observable data only: the incident ID, its time window, the service
topology, the metric registry, a healthy baseline and already-resolved metric
effects. The generator never receives a ``ScenarioDefinition``, fault category
or GroundTruth, so it cannot copy hidden labels into evidence.

Output order and IDs depend only on the inputs: no clock, no randomness, no
set iteration.
"""

from datetime import datetime, timedelta

from pydantic import TypeAdapter

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.identifiers import IncidentId
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import (
    MetricEffect,
    MetricEffectError,
    apply_metric_effects,
    validate_metric_effects,
)
from sentinelops.simulation.metrics.models import MetricSnapshot
from sentinelops.simulation.metrics.registry import MetricRegistry

DEFAULT_SAMPLING_INTERVAL = timedelta(minutes=5)

# Evidence IDs end in a 4-digit sequence number (DOMAIN_MODEL.md §5.5–5.7).
MAX_EVIDENCE_SEQUENCE = 9999

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)


class MetricGenerationError(Exception):
    """Base exception for metric snapshot generation failures."""


class InvalidSamplingIntervalError(MetricGenerationError):
    """Raised when the sampling interval is not a positive whole-second duration."""


class InvalidSamplingWindowError(MetricGenerationError):
    """Raised when the sampling window is empty or reversed."""


class MissingBaselineServiceError(MetricGenerationError):
    """Raised when a topology service has no healthy baseline."""


class MissingMetricDefinitionsError(MetricGenerationError):
    """Raised when a topology service has no registered metric definitions."""


class EvidenceIdExhaustedError(MetricGenerationError):
    """Raised when generation would need more than 9,999 MET evidence IDs."""


class UnknownEffectTargetError(MetricEffectError):
    """Raised when an effect names a service or metric the generator does not produce."""


class EffectOutsideWindowError(MetricEffectError):
    """Raised when an effect cannot be active at any time in the sampling window."""


def _validate_interval(interval: timedelta) -> None:
    if not isinstance(interval, timedelta):
        raise TypeError("interval must be a timedelta")

    if interval <= timedelta(0):
        raise InvalidSamplingIntervalError("interval must be positive")

    if interval.microseconds != 0:
        raise InvalidSamplingIntervalError("interval must be a whole number of seconds")


def _validate_window(window_start: datetime, window_end: datetime) -> tuple[datetime, datetime]:
    start = _UTC_DATETIME_ADAPTER.validate_python(window_start)
    end = _UTC_DATETIME_ADAPTER.validate_python(window_end)

    if start >= end:
        raise InvalidSamplingWindowError("window_start must be before window_end")

    return start, end


def sampling_timestamps(
    window_start: datetime,
    window_end: datetime,
    interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
) -> tuple[datetime, ...]:
    """Return ``window_start, window_start + interval, ...`` while ``<= window_end``.

    ``window_end`` is included only when it falls exactly on the interval grid;
    no irregular final timestamp is added.
    """

    _validate_interval(interval)
    start, end = _validate_window(window_start, window_end)
    count = (end - start) // interval + 1

    return tuple(start + index * interval for index in range(count))


def _validate_effect_targets(
    effects: tuple[MetricEffect, ...],
    service_ids: tuple[str, ...],
    baseline: HealthyBaseline,
    window_start: datetime,
    window_end: datetime,
) -> None:
    for effect in effects:
        if effect.service_id not in service_ids:
            raise UnknownEffectTargetError(
                f"Effect targets service '{effect.service_id}', which is not in the topology"
            )

        if effect.metric_name not in baseline.metrics_for(effect.service_id):
            raise UnknownEffectTargetError(
                f"Effect targets unknown metric '{effect.metric_name}' "
                f"of service '{effect.service_id}'"
            )

        ends_before_window = effect.end_at is not None and effect.end_at <= window_start

        if effect.start_at > window_end or ends_before_window:
            raise EffectOutsideWindowError(
                f"Effect on '{effect.service_id}.{effect.metric_name}' "
                "does not overlap the sampling window"
            )


def generate_metric_snapshots(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    registry: MetricRegistry,
    baseline: HealthyBaseline,
    interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
    effects: tuple[MetricEffect, ...] = (),
) -> tuple[MetricSnapshot, ...]:
    """Generate one validated MetricSnapshot per topology service per sample time.

    Snapshots are ordered by timestamp, then by service ID. They share one MET
    sequence for the incident: ``{incident_id}-MET-0001``, ``-0002``, ... in
    that order. All inputs are checked before any snapshot is built, and the
    total count is checked against the 9,999 evidence ID limit first.

    Healthy values come from ``baseline``; ``effects`` are applied afterwards
    to a copy, and every resulting snapshot is validated by ``registry``.
    """

    validated_incident_id = _INCIDENT_ID_ADAPTER.validate_python(incident_id)

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    if not isinstance(registry, MetricRegistry):
        raise TypeError("registry must be a MetricRegistry")

    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")

    validate_metric_effects(effects)
    _validate_interval(interval)
    start, end = _validate_window(window_start, window_end)

    service_ids = tuple(sorted(service.id for service in topology.services))

    for service_id in service_ids:
        if service_id not in baseline.service_metrics:
            raise MissingBaselineServiceError(
                f"No healthy baseline for topology service '{service_id}'"
            )

        if not registry.definitions_for_service(service_id):
            raise MissingMetricDefinitionsError(
                f"No metric definitions registered for topology service '{service_id}'"
            )

        registry.validate(service_id, baseline.metrics_for(service_id))

    _validate_effect_targets(effects, service_ids, baseline, start, end)

    # Check the ID budget arithmetically, before building anything.
    timestamp_count = (end - start) // interval + 1
    snapshot_count = timestamp_count * len(service_ids)

    if snapshot_count > MAX_EVIDENCE_SEQUENCE:
        raise EvidenceIdExhaustedError(
            f"Generation needs {snapshot_count} MET evidence IDs; "
            f"the limit is {MAX_EVIDENCE_SEQUENCE}"
        )

    snapshots: list[MetricSnapshot] = []
    sequence = 0

    for timestamp in sampling_timestamps(start, end, interval):
        for service_id in service_ids:
            sequence += 1
            metrics = apply_metric_effects(
                service_id,
                timestamp,
                baseline.metrics_for(service_id),
                effects,
            )
            snapshot = MetricSnapshot(
                id=f"{validated_incident_id}-MET-{sequence:04d}",
                incident_id=validated_incident_id,
                service_id=service_id,
                timestamp=timestamp,
                metrics=metrics,
            )
            registry.validate_snapshot(snapshot)
            snapshots.append(snapshot)

    return tuple(snapshots)
