"""Tool 6: ``analyse_error_patterns`` (AI_INVESTIGATOR.md §5.2).

Aggregates one service's log events in a time range. It counts and groups;
it does not diagnose. No field names a cause, a category or a component at
fault, and co-occurrence is reported as co-occurrence only (§5.2 note, R9).

*Problem events* are events at level ``warning``, ``error`` or ``critical``.

- ``level_counts``: every event in the range, by level.
- ``error_types``: problem events grouped by ``error_type`` (``None`` when the
  event has none), with level counts, first/last occurrence, example evidence
  IDs, the string attribute values that repeat within the group (e.g.
  ``dependency=redis-cache``, at least two events) and, per integer attribute
  key, how many events carry it and the sum of its values. Ordered by event
  count (descending), then error type (``None`` last).
- ``repeated_messages``: problem events grouped by ``(level, error_type,
  message)``, kept when a group occurs at least twice. Ordered by count
  (descending), then level (most severe first), error type and message.
- ``frequency``: problem-event counts in consecutive buckets of
  ``bucket_minutes`` from the range start; every bucket is listed, including
  empty ones. Buckets are half-open ``[start, end)`` except the last, which
  also includes the range end.
- ``shared_traces``: for problem events that carry a ``trace_id``, the traces
  that also appear in other log events of the incident (any service, any
  level, any time), with every evidence ID and service involved. Trace IDs are
  compared exactly. A shared trace shows that events were part of one request;
  it says nothing about which event caused which.

**Counts are log events, not underlying occurrences.** One event may summarise
many occurrences; the tool does not interpret attribute names, so such a count
is visible only as an integer attribute total (and verbatim through
``query_service_logs``).

Lists are capped (``MAX_GROUPS``, ``MAX_EXAMPLES``, ``MAX_ATTRIBUTE_VALUES``)
and the number left out is reported. Messages and attribute values are
untrusted text, reproduced verbatim.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import timedelta
from typing import Annotated

from pydantic import Field, NonNegativeInt

from sentinelops.diagnostics.context import (
    chronological,
    require_context,
    resolve_range,
    select,
    service_in,
)
from sentinelops.diagnostics.models import DiagnosticModel, DiagnosticRequest, TimeRange
from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import LogLevel
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

PROBLEM_LEVELS = (LogLevel.CRITICAL, LogLevel.ERROR, LogLevel.WARNING)  # most severe first
DEFAULT_BUCKET_MINUTES = 5
MAX_BUCKET_MINUTES = 360
MAX_GROUPS = 20
MAX_EXAMPLES = 5
MAX_ATTRIBUTE_VALUES = 10


class ErrorPatternRequest(DiagnosticRequest):
    service_id: ServiceId
    time_range: TimeRange | None = None  # None: the whole incident window
    bucket_minutes: Annotated[int, Field(ge=1, le=MAX_BUCKET_MINUTES)] = DEFAULT_BUCKET_MINUTES


class LevelCounts(DiagnosticModel):
    debug: NonNegativeInt
    info: NonNegativeInt
    warning: NonNegativeInt
    error: NonNegativeInt
    critical: NonNegativeInt


class ProblemCounts(DiagnosticModel):
    warning: NonNegativeInt
    error: NonNegativeInt
    critical: NonNegativeInt


class Occurrence(DiagnosticModel):
    count: Annotated[int, Field(ge=1)]
    first_observed_at: UtcDatetime
    last_observed_at: UtcDatetime
    first_evidence_id: EvidenceId
    last_evidence_id: EvidenceId
    example_evidence_ids: tuple[EvidenceId, ...]  # earliest first


class AttributeValueCount(DiagnosticModel):
    """A string attribute value carried by at least two events of a group."""

    key: str
    value: str  # untrusted
    count: Annotated[int, Field(ge=2)]


class IntegerAttributeTotal(DiagnosticModel):
    """Sum of one integer attribute over the events of a group that carry it."""

    key: str
    event_count: Annotated[int, Field(ge=1)]
    total: int


class ErrorTypeGroup(DiagnosticModel):
    error_type: str | None
    levels: ProblemCounts
    occurrence: Occurrence
    traced_event_count: NonNegativeInt
    repeated_attribute_values: tuple[AttributeValueCount, ...]
    omitted_repeated_attribute_values: NonNegativeInt
    integer_attribute_totals: tuple[IntegerAttributeTotal, ...]  # by key
    omitted_integer_attribute_totals: NonNegativeInt


class RepeatedMessage(DiagnosticModel):
    level: LogLevel
    error_type: str | None
    message: str  # untrusted
    occurrence: Occurrence


class FrequencyBucket(DiagnosticModel):
    start: UtcDatetime
    end: UtcDatetime
    counts: ProblemCounts


class TraceLink(DiagnosticModel):
    trace_id: str
    event_count: Annotated[int, Field(ge=2)]
    service_ids: tuple[ServiceId, ...]
    evidence_ids: tuple[EvidenceId, ...]  # chronological


class ErrorPatternReport(DiagnosticModel):
    incident_id: IncidentId
    service_id: ServiceId
    time_range: TimeRange
    total_events: NonNegativeInt
    problem_events: NonNegativeInt
    level_counts: LevelCounts
    first_problem_at: UtcDatetime | None
    last_problem_at: UtcDatetime | None
    error_types: tuple[ErrorTypeGroup, ...]
    omitted_error_types: NonNegativeInt
    repeated_messages: tuple[RepeatedMessage, ...]
    omitted_repeated_messages: NonNegativeInt
    bucket_minutes: Annotated[int, Field(ge=1)]
    frequency: tuple[FrequencyBucket, ...]
    traced_problem_events: NonNegativeInt
    distinct_trace_ids: NonNegativeInt
    shared_traces: tuple[TraceLink, ...]
    omitted_shared_traces: NonNegativeInt


def analyse_error_patterns(
    request: ErrorPatternRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> ErrorPatternReport:
    """Return deterministic counts and groupings of the service's problem log events.

    Raises ``TypeError`` for a non-allow-listed argument type,
    ``IncidentMismatchError``, ``UnknownServiceError`` or
    ``TimeRangeOutsideWindowError`` for a request that does not fit this
    incident, and ``TopologyMismatchError`` if the topology does not cover the
    store.
    """

    require_context(request, ErrorPatternRequest, store, topology)
    service = service_in(topology, request.service_id)
    time_range = resolve_range(store, request.time_range)

    events = select(store.log_events, service.id, time_range)
    problems = tuple(event for event in events if event.level in PROBLEM_LEVELS)
    level_counts = Counter(event.level for event in events)

    error_types = _error_type_groups(problems)
    repeated = _repeated_messages(problems)
    traced = tuple(event for event in problems if event.trace_id is not None)
    shared = _shared_traces(traced, store.log_events)

    return ErrorPatternReport(
        incident_id=store.incident.id,
        service_id=service.id,
        time_range=time_range,
        total_events=len(events),
        problem_events=len(problems),
        level_counts=LevelCounts(**{level.value: level_counts[level] for level in LogLevel}),
        first_problem_at=problems[0].timestamp if problems else None,
        last_problem_at=problems[-1].timestamp if problems else None,
        error_types=error_types[:MAX_GROUPS],
        omitted_error_types=max(len(error_types) - MAX_GROUPS, 0),
        repeated_messages=repeated[:MAX_GROUPS],
        omitted_repeated_messages=max(len(repeated) - MAX_GROUPS, 0),
        bucket_minutes=request.bucket_minutes,
        frequency=_frequency(problems, time_range, timedelta(minutes=request.bucket_minutes)),
        traced_problem_events=len(traced),
        distinct_trace_ids=len({event.trace_id for event in traced}),
        shared_traces=shared[:MAX_GROUPS],
        omitted_shared_traces=max(len(shared) - MAX_GROUPS, 0),
    )


def _problem_counts(events: Iterable[LogEvent]) -> ProblemCounts:
    counts = Counter(event.level for event in events)
    return ProblemCounts(
        warning=counts[LogLevel.WARNING],
        error=counts[LogLevel.ERROR],
        critical=counts[LogLevel.CRITICAL],
    )


def _occurrence(events: tuple[LogEvent, ...]) -> Occurrence:
    """``events`` is chronological and non-empty."""

    return Occurrence(
        count=len(events),
        first_observed_at=events[0].timestamp,
        last_observed_at=events[-1].timestamp,
        first_evidence_id=events[0].id,
        last_evidence_id=events[-1].id,
        example_evidence_ids=tuple(event.id for event in events[:MAX_EXAMPLES]),
    )


def _error_type_groups(problems: tuple[LogEvent, ...]) -> tuple[ErrorTypeGroup, ...]:
    groups: dict[str | None, list[LogEvent]] = defaultdict(list)
    for event in problems:
        groups[event.error_type].append(event)

    def order(item: tuple[str | None, list[LogEvent]]) -> tuple[int, bool, str]:
        error_type, members = item
        return (-len(members), error_type is None, error_type or "")

    result = []
    for error_type, members in sorted(groups.items(), key=order):
        values = Counter(
            (key, value)
            for event in members
            for key, value in event.attributes.items()
            if type(value) is str
        )
        ranked = sorted(
            ((pair, count) for pair, count in values.items() if count >= 2),
            key=lambda kv: (-kv[1], kv[0][0], kv[0][1]),
        )
        totals = _integer_totals(members)
        result.append(
            ErrorTypeGroup(
                error_type=error_type,
                levels=_problem_counts(members),
                occurrence=_occurrence(tuple(members)),
                traced_event_count=sum(1 for event in members if event.trace_id is not None),
                repeated_attribute_values=tuple(
                    AttributeValueCount(key=key, value=value, count=count)
                    for (key, value), count in ranked[:MAX_ATTRIBUTE_VALUES]
                ),
                omitted_repeated_attribute_values=max(len(ranked) - MAX_ATTRIBUTE_VALUES, 0),
                integer_attribute_totals=totals[:MAX_ATTRIBUTE_VALUES],
                omitted_integer_attribute_totals=max(len(totals) - MAX_ATTRIBUTE_VALUES, 0),
            )
        )

    return tuple(result)


def _integer_totals(members: list[LogEvent]) -> tuple[IntegerAttributeTotal, ...]:
    # type() is int excludes bool, which is an int subclass.
    by_key: dict[str, list[int]] = defaultdict(list)
    for event in members:
        for key, value in event.attributes.items():
            if type(value) is int:
                by_key[key].append(value)

    return tuple(
        IntegerAttributeTotal(key=key, event_count=len(values), total=sum(values))
        for key, values in sorted(by_key.items())
    )


def _repeated_messages(problems: tuple[LogEvent, ...]) -> tuple[RepeatedMessage, ...]:
    groups: dict[tuple[LogLevel, str | None, str], list[LogEvent]] = defaultdict(list)
    for event in problems:
        groups[(event.level, event.error_type, event.message)].append(event)

    severity = {level: rank for rank, level in enumerate(PROBLEM_LEVELS)}

    def order(item: tuple[tuple[LogLevel, str | None, str], list[LogEvent]]) -> tuple:
        (level, error_type, message), members = item
        return (-len(members), severity[level], error_type is None, error_type or "", message)

    return tuple(
        RepeatedMessage(
            level=level,
            error_type=error_type,
            message=message,
            occurrence=_occurrence(tuple(members)),
        )
        for (level, error_type, message), members in sorted(groups.items(), key=order)
        if len(members) >= 2
    )


def _frequency(
    problems: tuple[LogEvent, ...], time_range: TimeRange, size: timedelta
) -> tuple[FrequencyBucket, ...]:
    edges = [time_range.start]
    while edges[-1] + size < time_range.end:
        edges.append(edges[-1] + size)

    buckets = []
    for index, start in enumerate(edges):
        last = index == len(edges) - 1
        end = time_range.end if last else edges[index + 1]
        members = [
            event
            for event in problems
            if start <= event.timestamp
            and (event.timestamp <= end if last else event.timestamp < end)
        ]
        buckets.append(FrequencyBucket(start=start, end=end, counts=_problem_counts(members)))

    return tuple(buckets)


def _shared_traces(
    traced: tuple[LogEvent, ...], all_events: tuple[LogEvent, ...]
) -> tuple[TraceLink, ...]:
    wanted = {event.trace_id for event in traced}
    by_trace: dict[str, list[LogEvent]] = defaultdict(list)
    for event in all_events:
        if event.trace_id in wanted:
            by_trace[event.trace_id].append(event)

    links = []
    for trace_id in sorted(by_trace):
        members = chronological(by_trace[trace_id])
        if len(members) >= 2:
            links.append(
                TraceLink(
                    trace_id=trace_id,
                    event_count=len(members),
                    service_ids=tuple(sorted({event.service_id for event in members})),
                    evidence_ids=tuple(event.id for event in members),
                )
            )

    return tuple(links)
