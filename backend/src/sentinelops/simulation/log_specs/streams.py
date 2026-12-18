"""Plan observable log specs from occurrence streams (S11, ADR-019).

The category-neutral counterpart of ``planner.plan_cache_outage_logs``, used
by the database exhaustion, latency regression and payment failure scenarios.
Its inputs are observable descriptions only:

- ``LogStream``s: *what* one service logs for each occurrence (level, error
  type, message, string attributes) and *how often* (a constant rate over a
  span). A stream names no scenario, category, fault or evidence role;
  choosing streams is the job of ``simulation.fault_propagation``;
- one-off ``LogEventSpec``s (for example a change marker);
- the metric effects and the healthy baseline, for background summaries;
- the topology, a named ``LogProfile`` and the metric sampling interval.

**Streams.** As in M8.2: the first ``first_n_individual`` occurrences are
individual events with a deterministic trace ID (``RequestIdentity`` with the
logging service as origin and the stream's ``trace_target_id``); every summary
interval then reports only the occurrences not logged individually; a stream
that ends before the window end logs one INFO recovery line. Counts use the
cumulative accounting ``N(t) = ceil(v·(t − s))``.

**Background summaries.** One INFO line per application service per
background interval with aggregate ``requests`` (baseline ``request_rate_rps``)
and ``errors`` (``request_rate_rps × error_rate``, where the error rate is the
**observed** value: the active ``error_rate`` effect, else the baseline). So
logs and metrics agree while a fault raises the error rate. The error rate is
piecewise constant; each piece is counted with its own cumulative accounting
from the piece start, and an effect boundary inside a background interval is
rejected (effects must start and end on the interval grid). Effects on
``request_rate_rps`` are rejected: no scenario changes the offered load.

Nothing is clamped; unsupported or inconsistent inputs raise
``LogPlanningError``. The whole LOG ID budget is checked before any spec is
built. No line is planned for databases or caches (decision L12).
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from fractions import Fraction
from types import MappingProxyType
from typing import Annotated, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import LogLevel, ServiceKind
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE, IncidentId, ServiceId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.log_event import (
    ATTRIBUTE_STRING_VALUE_MAX_LENGTH,
    ERROR_TYPE_PATTERN,
    MESSAGE_MAX_LENGTH,
)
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

BACKGROUND_MESSAGE = "Periodic request summary"
RECOVERY_MESSAGE = "No further occurrences"

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)

_Text = Annotated[str, Strict(), StringConstraints(min_length=1, max_length=MESSAGE_MAX_LENGTH)]
_AttributeValue = Annotated[
    str, Strict(), StringConstraints(min_length=1, max_length=ATTRIBUTE_STRING_VALUE_MAX_LENGTH)
]
_RESERVED_ATTRIBUTES = frozenset({"occurrences", "interval_start"})


def _positive_rate(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("rate must be an integer or float")
    number = float(value)
    if not number > 0 or number == float("inf"):
        raise ValueError("rate must be positive and finite")
    return number


def _frozen_attributes(value: Mapping[str, str]) -> Mapping[str, str]:
    reserved = sorted(_RESERVED_ATTRIBUTES & set(value))
    if reserved:
        raise ValueError(f"stream attributes must not use the reserved keys {reserved}")
    return MappingProxyType({key: value[key] for key in sorted(value)})


class LogStream(BaseModel):
    """One observable occurrence stream: what a service logs, how often, from when.

    ``end_at`` ``None`` means the stream lasts through the window end.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    service_id: ServiceId
    level: Annotated[LogLevel, Strict()]
    error_type: Annotated[str, Strict(), StringConstraints(pattern=ERROR_TYPE_PATTERN)]
    message: _Text
    summary_message: _Text
    attributes: Annotated[Mapping[str, _AttributeValue], AfterValidator(_frozen_attributes)]
    trace_target_id: ServiceId
    rate: Annotated[float, BeforeValidator(_positive_rate)]
    start_at: UtcDatetime
    end_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end_at is not None and self.end_at <= self.start_at:
            raise ValueError("end_at must be after start_at")
        return self


LOG_STREAMS_MAX = 64
LogStreams = Annotated[tuple[LogStream, ...], Field(max_length=LOG_STREAMS_MAX)]


class _Individual(NamedTuple):
    stream: LogStream
    timestamp: datetime
    trace_id: str


class _Summary(NamedTuple):
    stream: LogStream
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


def _check_streams(
    streams: tuple[LogStream, ...],
    topology: ServiceTopology,
    window_start: datetime,
    window_end: datetime,
) -> None:
    services = {service.id: service for service in topology.services}
    keys: set[tuple] = set()
    for stream in streams:
        if type(stream) is not LogStream:
            raise TypeError("every stream must be a LogStream")
        service = services.get(stream.service_id)
        if service is None or service.kind is not ServiceKind.APPLICATION:
            raise LogPlanningError(
                f"log streams need an application service in the topology, "
                f"got '{stream.service_id}'"
            )
        if stream.trace_target_id not in services:
            raise LogPlanningError(f"unknown trace target '{stream.trace_target_id}'")
        if not window_start <= stream.start_at < window_end:
            raise LogPlanningError(f"'{stream.service_id}' stream starts outside the window")
        if stream.end_at is not None and stream.end_at > window_end:
            raise LogPlanningError(f"'{stream.service_id}' stream ends after the window")
        require_supported_rate(exact_rate(stream.rate), f"'{stream.service_id}' stream")
        key = (stream.service_id, stream.trace_target_id)
        if key in keys:
            raise LogPlanningError(
                f"two streams of '{stream.service_id}' share the trace target "
                f"'{stream.trace_target_id}'; their trace IDs would collide"
            )
        keys.add(key)


def _plan_stream(
    stream: LogStream, incident_id: str, window_start: datetime, window_end: datetime, profile
) -> tuple[tuple[_Individual, ...], tuple[_Summary, ...]]:
    rate = exact_rate(stream.rate)
    end = window_end if stream.end_at is None else stream.end_at
    total = occurrences_before(rate, stream.start_at, end)
    individual_count = min(profile.first_n_individual, total)

    individuals = tuple(
        _Individual(
            stream=stream,
            timestamp=stream.start_at + occurrence_offset(rate, ordinal),
            trace_id=trace_id_for(
                RequestIdentity(
                    incident_id=incident_id,
                    origin_service_id=stream.service_id,
                    target_service_id=stream.trace_target_id,
                    ordinal=ordinal,
                )
            ),
        )
        for ordinal in range(1, individual_count + 1)
    )

    summaries: list[_Summary] = []
    step = timedelta(seconds=profile.summary_interval_s)
    for lower, upper in summary_intervals(window_start, stream.start_at, end, step):
        before = occurrences_before(rate, stream.start_at, lower)
        through = occurrences_before(rate, stream.start_at, upper)
        logged = max(0, min(through, individual_count) - before)
        remaining = through - before - logged
        if remaining > 0:
            summaries.append(_Summary(stream, lower, upper, remaining))

    return individuals, tuple(summaries)


def _error_rate_pieces(
    service_id: str,
    effects: tuple[MetricEffect, ...],
    baseline: HealthyBaseline,
    window_start: datetime,
    window_end: datetime,
) -> tuple[tuple[datetime, datetime, Fraction], ...]:
    """The observed error rate of a service as constant pieces covering the window."""

    base = _baseline_rate(baseline, service_id, MetricName.ERROR_RATE)
    spans = sorted(
        (
            effect.start_at,
            window_end if effect.end_at is None else min(effect.end_at, window_end),
            exact_rate(effect.value),
        )
        for effect in effects
        if effect.service_id == service_id and effect.metric_name is MetricName.ERROR_RATE
    )
    pieces: list[tuple[datetime, datetime, Fraction]] = []
    cursor = window_start
    for start, end, value in spans:
        if start < cursor:
            raise LogPlanningError(f"'{service_id}' error_rate effects overlap or start early")
        if cursor < start:
            pieces.append((cursor, start, base))
        pieces.append((start, end, value))
        cursor = end
    if cursor < window_end:
        pieces.append((cursor, window_end, base))
    return tuple(pieces)


def _plan_background(
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    effects: tuple[MetricEffect, ...],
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
        require_supported_rate(request_rate, f"'{service_id}' request")
        pieces = _error_rate_pieces(service_id, effects, baseline, window_start, window_end)

        for lower, upper in intervals:
            piece = next((p for p in pieces if p[0] <= lower < p[1]), None)
            if piece is None or upper > piece[1]:
                raise LogPlanningError(
                    f"'{service_id}' error_rate changes inside the background interval "
                    f"starting {_timestamp_text(lower)}; effects must lie on the interval grid"
                )
            piece_start, _, error_share = piece
            error_rate = request_rate * error_share
            requests = occurrences_before(request_rate, window_start, upper) - (
                occurrences_before(request_rate, window_start, lower)
            )
            errors = occurrences_before(error_rate, piece_start, upper) - (
                occurrences_before(error_rate, piece_start, lower)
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
    stream = line.stream
    return LogEventSpec(
        service_id=stream.service_id,
        timestamp=line.timestamp,
        level=stream.level,
        message=stream.message,
        error_type=stream.error_type,
        trace_id=line.trace_id,
        attributes=dict(stream.attributes),
    )


def _summary_spec(line: _Summary) -> LogEventSpec:
    stream = line.stream
    return LogEventSpec(
        service_id=stream.service_id,
        timestamp=line.interval_end,
        level=stream.level,
        message=stream.summary_message,
        error_type=stream.error_type,
        attributes={
            **stream.attributes,
            "occurrences": line.occurrences,
            "interval_start": _timestamp_text(line.interval_start),
        },
    )


def _recovery_spec(stream: LogStream) -> LogEventSpec:
    return LogEventSpec(
        service_id=stream.service_id,
        timestamp=stream.end_at,
        level=LogLevel.INFO,
        message=f"{RECOVERY_MESSAGE} of {stream.error_type}",
        attributes=dict(stream.attributes),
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


def plan_stream_logs(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    effects: tuple[MetricEffect, ...],
    streams: tuple[LogStream, ...],
    events: tuple[LogEventSpec, ...],
    profile: LogProfile,
    sampling_interval: timedelta,
) -> tuple[LogEventSpec, ...]:
    """Plan the observable log specs of a run from streams, events and effects.

    Raises ``TypeError`` for wrong argument types and ``LogPlanningError`` for
    unsupported or inconsistent inputs, a duplicate trace ID or a LOG ID
    budget above ``MAX_EVIDENCE_SEQUENCE``.
    """

    validated_incident_id = _INCIDENT_ID_ADAPTER.validate_python(incident_id)
    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")
    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")
    if not isinstance(profile, LogProfile):
        raise TypeError("profile must be a LogProfile")
    if not isinstance(streams, tuple) or not isinstance(events, tuple):
        raise TypeError("streams and events must be tuples")
    if len(streams) > LOG_STREAMS_MAX:
        raise LogPlanningError(f"at most {LOG_STREAMS_MAX} streams are supported")

    start, end = _validate_window(window_start, window_end)
    validate_profile_intervals(profile, sampling_interval)
    validate_metric_effects(effects)
    for effect in effects:
        if effect.metric_name is MetricName.REQUEST_RATE_RPS:
            raise LogPlanningError(
                f"effects on 'request_rate_rps' ('{effect.service_id}') are not supported"
            )
    _check_streams(streams, topology, start, end)
    for event in events:
        if type(event) is not LogEventSpec:
            raise TypeError("every event must be a LogEventSpec")
        if not start <= event.timestamp <= end:
            raise LogPlanningError(f"'{event.service_id}' event lies outside the window")

    planned = [
        _plan_stream(stream, validated_incident_id, start, end, profile) for stream in streams
    ]
    individuals = tuple(line for lines, _ in planned for line in lines)
    summaries = tuple(line for _, lines in planned for line in lines)
    recoveries = tuple(s for s in streams if s.end_at is not None and s.end_at < end)
    background = _plan_background(topology, baseline, effects, start, end, profile)

    count = len(individuals) + len(summaries) + len(recoveries) + len(background) + len(events)
    if count > MAX_EVIDENCE_SEQUENCE:
        raise LogPlanningError(
            f"the run needs {count} LOG evidence IDs; the limit is {MAX_EVIDENCE_SEQUENCE}"
        )
    require_unique_trace_ids(line.trace_id for line in individuals)

    return (
        *(_individual_spec(line) for line in individuals),
        *(_summary_spec(line) for line in summaries),
        *(_recovery_spec(stream) for stream in recoveries),
        *events,
        *(_background_spec(line) for line in background),
    )
