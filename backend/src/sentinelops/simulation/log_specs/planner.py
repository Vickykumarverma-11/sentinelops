"""Plan observable log specs for a cache outage (M8.2, redis outage only).

``plan_cache_outage_logs`` turns *observable* inputs into ``LogEventSpec``s for
the generic M8.1 log generator:

- the metric effects produced by redis outage propagation (the only source of
  fault rates and timing, decision L4);
- the healthy baseline (the only source of background rates);
- the topology (which caller uses which cache and which database);
- a named ``LogProfile`` and the metric sampling interval.

It never receives the scenario, its resolved configuration, the fault, the
failing fraction or the hidden ``PropagationRecord``. The failing fraction is
already part of every effect value (``propagation.compute_redis_outage_propagation``)
and is never applied here.

**Cache fallback streams.** One stream per application service whose
``cache_fallback_requests_per_s`` has an effect. One occurrence is one failed
cache read that fell back to the database. The occurrence count comes from that
effect only; the caller's ``cache_connection_errors_per_s`` effect must be
identical (value, start, end) and is a precondition, not a second count. The
first ``first_n_individual`` occurrences become individual WARNING events with
a trace ID; every summary interval then reports only the occurrences not already
logged individually. If the effect ends before ``window_end`` (decision L8), one
INFO recovery line is logged at its end.

**Background summaries.** One INFO line per application service per background
interval, with aggregate ``requests`` (from ``request_rate_rps``) and ``errors``
(from ``request_rate_rps × error_rate``) counts. There are no individual
background error events, no error type and no trace ID: the baseline says how
many requests fail, not how or why.

Counts use the cumulative accounting in ``accounting`` (``N(t) = ceil(v·(t−s))``
over half-open intervals). Nothing is clamped: unsupported or inconsistent
inputs raise ``LogPlanningError``. No log lines are planned for the database or
the cache itself (decision L12), and no configuration value appears in any line
(decision L7). The whole LOG evidence ID budget is checked before any
``LogEventSpec`` is constructed.
"""

from datetime import datetime, timedelta
from fractions import Fraction
from typing import NamedTuple

from pydantic import TypeAdapter

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import DependencyKind, LogLevel, ServiceKind
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE, IncidentId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.log_specs.accounting import (
    exact_rate,
    occurrence_offset,
    occurrences_before,
    require_supported_rate,
    summary_intervals,
)
from sentinelops.simulation.log_specs.errors import LogPlanningError
from sentinelops.simulation.log_specs.profile import LogProfile, validate_profile_intervals
from sentinelops.simulation.log_specs.trace import (
    RequestIdentity,
    require_unique_trace_ids,
    trace_id_for,
)
from sentinelops.simulation.logs.generator import LogEventSpec
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect, validate_metric_effects

CACHE_ERROR_TYPE = "CacheUnavailableError"
FALLBACK_MESSAGE = "Cache read failed; request served by the database fallback"
FALLBACK_SUMMARY_MESSAGE = "Cache read failures continuing; further fallback occurrences aggregated"
RECOVERY_MESSAGE = "Cache reads succeeding again"
BACKGROUND_MESSAGE = "Periodic request summary"

_FALLBACK = MetricName.CACHE_FALLBACK_REQUESTS_PER_S
_CACHE_ERRORS = MetricName.CACHE_CONNECTION_ERRORS_PER_S
_STREAM_METRICS = (_FALLBACK, _CACHE_ERRORS)
# Background sources; an effect on either could vary inside an interval, so
# effects on them are not supported in M8.2 and are rejected.
_BACKGROUND_METRICS = (MetricName.REQUEST_RATE_RPS, MetricName.ERROR_RATE)

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)


class _Stream(NamedTuple):
    service_id: str
    cache_id: str
    database_id: str
    rate: Fraction
    start: datetime
    end: datetime
    recovers: bool


class _Individual(NamedTuple):
    stream: _Stream
    ordinal: int
    timestamp: datetime
    trace_id: str


class _Summary(NamedTuple):
    stream: _Stream
    interval_start: datetime
    interval_end: datetime
    occurrences: int


class _Background(NamedTuple):
    service_id: str
    interval_start: datetime
    interval_end: datetime
    requests: int
    errors: int


def _timestamp_text(value: datetime) -> str:
    """UTC timestamp with six microsecond digits and ``Z`` (DOMAIN_MODEL.md §6.5)."""

    return value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _validate_window(window_start: datetime, window_end: datetime) -> tuple[datetime, datetime]:
    start = _UTC_DATETIME_ADAPTER.validate_python(window_start)
    end = _UTC_DATETIME_ADAPTER.validate_python(window_end)

    if start >= end:
        raise LogPlanningError("window_start must be before window_end")

    if end - start > MAX_INCIDENT_WINDOW:
        raise LogPlanningError(f"incident window must not exceed {MAX_INCIDENT_WINDOW}")

    return start, end


def _baseline_rate(baseline: HealthyBaseline, service_id: str, name: MetricName) -> Fraction:
    try:
        return exact_rate(baseline.metrics_for(service_id)[name])
    except KeyError:
        raise LogPlanningError(
            f"healthy baseline '{baseline.profile}' has no '{name.value}' for '{service_id}'"
        ) from None


def _single_dependency(topology: ServiceTopology, service_id: str, kind: DependencyKind) -> str:
    targets = sorted(
        dependency.target_id
        for dependency in topology.dependencies_of(service_id)
        if dependency.kind is kind
    )

    if len(targets) != 1:
        raise LogPlanningError(
            f"'{service_id}' needs exactly one {kind.value} dependency for cache fallback "
            f"logs, found {targets}"
        )

    return targets[0]


def _reject_unsupported_effects(effects: tuple[MetricEffect, ...]) -> None:
    for effect in effects:
        if effect.metric_name in _BACKGROUND_METRICS:
            raise LogPlanningError(
                f"effects on '{effect.metric_name.value}' ('{effect.service_id}') are not "
                "supported by the cache outage log planner"
            )


def _cache_streams(
    effects: tuple[MetricEffect, ...],
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    window_start: datetime,
    window_end: datetime,
) -> tuple[_Stream, ...]:
    by_key: dict[tuple[str, MetricName], MetricEffect] = {}

    for effect in effects:
        if effect.metric_name not in _STREAM_METRICS:
            continue

        key = (effect.service_id, effect.metric_name)

        if key in by_key:
            raise LogPlanningError(
                f"more than one '{effect.metric_name.value}' effect for '{effect.service_id}'"
            )

        by_key[key] = effect

    services = {service.id: service for service in topology.services}
    streams: list[_Stream] = []

    for service_id in sorted({service_id for service_id, _ in by_key}):
        fallback = by_key.get((service_id, _FALLBACK))
        errors = by_key.get((service_id, _CACHE_ERRORS))

        if fallback is None or errors is None:
            raise LogPlanningError(
                f"'{service_id}' needs matching '{_FALLBACK.value}' and "
                f"'{_CACHE_ERRORS.value}' effects"
            )

        if (fallback.value, fallback.start_at, fallback.end_at) != (
            errors.value,
            errors.start_at,
            errors.end_at,
        ):
            raise LogPlanningError(
                f"'{service_id}': '{_CACHE_ERRORS.value}' effect does not match its "
                f"'{_FALLBACK.value}' effect"
            )

        service = services.get(service_id)
        if service is None or service.kind is not ServiceKind.APPLICATION:
            raise LogPlanningError(
                f"cache fallback effects need an application service in the topology, "
                f"got '{service_id}'"
            )

        cache_id = _single_dependency(topology, service_id, DependencyKind.CACHE)
        database_id = _single_dependency(topology, service_id, DependencyKind.DATABASE)

        for name in _STREAM_METRICS:
            if _baseline_rate(baseline, service_id, name) != 0:
                raise LogPlanningError(
                    f"healthy baseline '{name.value}' for '{service_id}' must be 0"
                )

        if not window_start <= fallback.start_at < window_end:
            raise LogPlanningError(f"'{service_id}' fallback effect starts outside the window")

        if fallback.end_at is not None and fallback.end_at > window_end:
            raise LogPlanningError(f"'{service_id}' fallback effect ends after the window")

        rate = exact_rate(fallback.value)
        require_supported_rate(rate, f"'{service_id}' {_FALLBACK.value}")
        end = window_end if fallback.end_at is None else fallback.end_at

        streams.append(
            _Stream(
                service_id=service_id,
                cache_id=cache_id,
                database_id=database_id,
                rate=rate,
                start=fallback.start_at,
                end=end,
                recovers=fallback.end_at is not None and fallback.end_at < window_end,
            )
        )

    return tuple(streams)


def _plan_stream(
    stream: _Stream,
    incident_id: str,
    window_start: datetime,
    profile: LogProfile,
) -> tuple[tuple[_Individual, ...], tuple[_Summary, ...]]:
    total = occurrences_before(stream.rate, stream.start, stream.end)
    individual_count = min(profile.first_n_individual, total)

    individuals = tuple(
        _Individual(
            stream=stream,
            ordinal=ordinal,
            timestamp=stream.start + occurrence_offset(stream.rate, ordinal),
            trace_id=trace_id_for(
                RequestIdentity(
                    incident_id=incident_id,
                    origin_service_id=stream.service_id,
                    target_service_id=stream.cache_id,
                    ordinal=ordinal,
                )
            ),
        )
        for ordinal in range(1, individual_count + 1)
    )

    summaries: list[_Summary] = []
    step = timedelta(seconds=profile.summary_interval_s)

    for lower, upper in summary_intervals(window_start, stream.start, stream.end, step):
        before = occurrences_before(stream.rate, stream.start, lower)
        through = occurrences_before(stream.rate, stream.start, upper)
        # Ordinals before + 1 .. through happen in [lower, upper); the first
        # individual_count of all ordinals are already logged individually.
        logged = max(0, min(through, individual_count) - before)
        remaining = through - before - logged

        if remaining > 0:
            summaries.append(_Summary(stream, lower, upper, remaining))

    return individuals, tuple(summaries)


def _plan_background(
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    window_start: datetime,
    window_end: datetime,
    profile: LogProfile,
) -> tuple[_Background, ...]:
    step = timedelta(seconds=profile.background_interval_s)
    intervals = summary_intervals(window_start, window_start, window_end, step)
    lines: list[_Background] = []

    for service_id in sorted(
        service.id for service in topology.services if service.kind is ServiceKind.APPLICATION
    ):
        request_rate = _baseline_rate(baseline, service_id, MetricName.REQUEST_RATE_RPS)
        error_rate = request_rate * _baseline_rate(baseline, service_id, MetricName.ERROR_RATE)
        require_supported_rate(request_rate, f"'{service_id}' request")

        for lower, upper in intervals:
            requests = occurrences_before(request_rate, window_start, upper) - (
                occurrences_before(request_rate, window_start, lower)
            )
            errors = occurrences_before(error_rate, window_start, upper) - (
                occurrences_before(error_rate, window_start, lower)
            )

            if errors > requests:
                raise LogPlanningError(
                    f"'{service_id}' background interval at {_timestamp_text(lower)} would "
                    f"report {errors} errors for {requests} requests"
                )

            if requests or errors:
                lines.append(_Background(service_id, lower, upper, requests, errors))

    return tuple(lines)


def _individual_spec(line: _Individual) -> LogEventSpec:
    return LogEventSpec(
        service_id=line.stream.service_id,
        timestamp=line.timestamp,
        level=LogLevel.WARNING,
        message=FALLBACK_MESSAGE,
        error_type=CACHE_ERROR_TYPE,
        trace_id=line.trace_id,
        attributes={"dependency": line.stream.cache_id, "fallback": line.stream.database_id},
    )


def _summary_spec(line: _Summary) -> LogEventSpec:
    return LogEventSpec(
        service_id=line.stream.service_id,
        timestamp=line.interval_end,
        level=LogLevel.WARNING,
        message=FALLBACK_SUMMARY_MESSAGE,
        error_type=CACHE_ERROR_TYPE,
        attributes={
            "dependency": line.stream.cache_id,
            "fallback": line.stream.database_id,
            "occurrences": line.occurrences,
            "interval_start": _timestamp_text(line.interval_start),
        },
    )


def _recovery_spec(stream: _Stream) -> LogEventSpec:
    return LogEventSpec(
        service_id=stream.service_id,
        timestamp=stream.end,
        level=LogLevel.INFO,
        message=RECOVERY_MESSAGE,
        attributes={"dependency": stream.cache_id},
    )


def _background_spec(line: _Background) -> LogEventSpec:
    return LogEventSpec(
        service_id=line.service_id,
        timestamp=line.interval_end,
        level=LogLevel.INFO,
        message=BACKGROUND_MESSAGE,
        attributes={
            "requests": line.requests,
            "errors": line.errors,
            "interval_start": _timestamp_text(line.interval_start),
        },
    )


def plan_cache_outage_logs(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    effects: tuple[MetricEffect, ...],
    profile: LogProfile,
    sampling_interval: timedelta,
) -> tuple[LogEventSpec, ...]:
    """Plan the observable log specs of a cache outage run.

    Returns specs in a deterministic order (streams by service ID, then
    individual events, summaries and recovery; then background lines by service
    and time). The M8.1 generator re-sorts them by content and assigns LOG IDs.

    Raises ``TypeError`` for wrong argument types and ``LogPlanningError`` for
    unsupported or inconsistent inputs, a rate above the supported maximum, a
    duplicate trace ID or a LOG ID budget above ``MAX_EVIDENCE_SEQUENCE``.
    """

    validated_incident_id = _INCIDENT_ID_ADAPTER.validate_python(incident_id)

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")

    if not isinstance(profile, LogProfile):
        raise TypeError("profile must be a LogProfile")

    start, end = _validate_window(window_start, window_end)
    validate_profile_intervals(profile, sampling_interval)
    validate_metric_effects(effects)
    _reject_unsupported_effects(effects)

    streams = _cache_streams(effects, topology, baseline, start, end)
    planned = [_plan_stream(stream, validated_incident_id, start, profile) for stream in streams]
    individuals = tuple(line for stream_lines, _ in planned for line in stream_lines)
    summaries = tuple(line for _, stream_summaries in planned for line in stream_summaries)
    recoveries = tuple(stream for stream in streams if stream.recovers)
    background = _plan_background(topology, baseline, start, end, profile)

    count = len(individuals) + len(summaries) + len(recoveries) + len(background)
    if count > MAX_EVIDENCE_SEQUENCE:
        raise LogPlanningError(
            f"the run needs {count} LOG evidence IDs; the limit is {MAX_EVIDENCE_SEQUENCE}"
        )

    require_unique_trace_ids(line.trace_id for line in individuals)

    return (
        *(_individual_spec(line) for line in individuals),
        *(_summary_spec(line) for line in summaries),
        *(_recovery_spec(stream) for stream in recoveries),
        *(_background_spec(line) for line in background),
    )
