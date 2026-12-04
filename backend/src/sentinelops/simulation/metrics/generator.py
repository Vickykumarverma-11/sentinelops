"""Deterministic generation of MetricSnapshot evidence for one incident.

Inputs are observable data only: the incident ID, its time window, the service
topology, a healthy baseline and already-resolved metric effects. Metric
applicability comes from the domain contract (``METRIC_REGISTRY``, applied by
``evidence/validation.py``; ADR-013 D17, D18). The generator never receives a
``ScenarioDefinition``, fault category or GroundTruth, so it cannot copy hidden
labels into evidence.

Output order and IDs depend only on the inputs: no clock, no randomness, no
set iteration.
"""

from datetime import datetime, timedelta

from pydantic import TypeAdapter

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.identifiers import IncidentId
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.validation import (
    applicable_metric_names,
    validate_metric_names_for_service,
    validate_metric_snapshot_topology,
)
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import (
    MetricEffect,
    MetricEffectError,
    apply_metric_effects,
    validate_metric_effects,
)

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


class EvidenceIdExhaustedError(MetricGenerationError):
    """Raised when generation would need more than 9,999 MET evidence IDs."""


class UnknownEffectTargetError(MetricEffectError):
    """Raised when an effect names a service or metric the generator does not produce.

    That includes a topology service with no applicable metrics (ADR-013 D16).
    """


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
    topology_ids: frozenset[str],
    snapshot_service_ids: tuple[str, ...],
    baseline: HealthyBaseline,
    window_start: datetime,
    window_end: datetime,
) -> None:
    for effect in effects:
        if effect.service_id not in topology_ids:
            raise UnknownEffectTargetError(
                f"Effect targets service '{effect.service_id}', which is not in the topology"
            )

        if effect.service_id not in snapshot_service_ids:
            raise UnknownEffectTargetError(
                f"Effect targets service '{effect.service_id}', which has no applicable "
                "metrics and gets no metric snapshots"
            )

        if effect.metric_name not in baseline.metrics_for(effect.service_id):
            raise UnknownEffectTargetError(
                f"Effect targets metric '{effect.metric_name.value}', which service "
                f"'{effect.service_id}' does not report"
            )

        ends_before_window = effect.end_at is not None and effect.end_at <= window_start

        if effect.start_at > window_end or ends_before_window:
            raise EffectOutsideWindowError(
                f"Effect on '{effect.service_id}.{effect.metric_name.value}' "
                "does not overlap the sampling window"
            )


def generate_metric_snapshots(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
    effects: tuple[MetricEffect, ...] = (),
) -> tuple[MetricSnapshot, ...]:
    """Generate one validated MetricSnapshot per reporting service per sample time.

    A topology service reports metrics only if at least one metric is
    documented as applicable to it; a service with none gets no snapshot
    (ADR-013 D16). Snapshots are ordered by timestamp, then by service ID. They
    share one MET sequence for the incident: ``{incident_id}-MET-0001``,
    ``-0002``, ... in that order.

    Input structure is checked before any snapshot is built: argument types, the
    interval and window, effect overlaps and targets, baseline coverage and
    metric sets for the topology's services, and the 9,999 evidence ID limit.
    Baseline entries for services outside ``topology`` are ignored here, so one
    baseline can serve a smaller topology; ``HealthyBaseline.validate_against``
    is the strict whole-baseline check.

    Effect *values* are checked only when each snapshot is constructed: a value
    that breaks a snapshot rule (bounds, whole numbers, D6 consistency) raises a
    ``ValidationError`` part-way through generation. Snapshots are collected
    locally and returned only at the end, so no partial result is ever returned.

    Healthy values come from ``baseline``; ``effects`` are applied afterwards to
    a copy. Every snapshot is also checked against the topology
    (``validate_metric_snapshot_topology``).
    """

    validated_incident_id = _INCIDENT_ID_ADAPTER.validate_python(incident_id)

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")

    validate_metric_effects(effects)
    _validate_interval(interval)
    start, end = _validate_window(window_start, window_end)

    topology_ids = frozenset(service.id for service in topology.services)
    service_ids = tuple(
        service_id
        for service_id in sorted(topology_ids)
        if applicable_metric_names(service_id, topology)
    )

    for service_id in service_ids:
        if service_id not in baseline.service_metrics:
            raise MissingBaselineServiceError(
                f"No healthy baseline for topology service '{service_id}'"
            )

    # Every baseline entry for a topology service, including one with no
    # applicable metrics (D16), must have exactly the applicable metric set.
    for service_id in sorted(topology_ids):
        if service_id in baseline.service_metrics:
            validate_metric_names_for_service(
                service_id, baseline.metrics_for(service_id).keys(), topology
            )
    _validate_effect_targets(effects, topology_ids, service_ids, baseline, start, end)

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
            values = apply_metric_effects(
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
                values=values,
            )
            validate_metric_snapshot_topology(snapshot, topology)
            snapshots.append(snapshot)

    return tuple(snapshots)
