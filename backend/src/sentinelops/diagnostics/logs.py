"""Tool 3: ``query_service_logs`` (AI_INVESTIGATOR.md §5.2).

Filters one service's log events and returns one page of them.

- **Filters** (all optional, combined with AND): time range (default: the
  incident window), log levels, and ``search_text``.
- **Search** is a literal, case-insensitive substring match (``str.casefold``)
  against the message, the error type and string attribute values. It is never
  a regular expression, format string or expression, so the search text cannot
  run code or cause catastrophic backtracking, and its length is bounded.
- **Order** is timestamp, then evidence ID: total and stable, so pages never
  overlap or skip an event (several events often share a timestamp).
- **Pagination** is ``offset``/``limit``. An offset past the end returns an
  empty page with the true ``total_matching``.

``message`` and attribute values are reproduced verbatim. They are untrusted
text (ADR-006, AI_INVESTIGATOR.md §7.2) and are never interpreted here.
"""

from typing import Annotated, Self

from pydantic import Field, NonNegativeInt, StringConstraints, model_validator

from sentinelops.diagnostics.context import require_context, resolve_range, select, service_in
from sentinelops.diagnostics.models import DiagnosticModel, DiagnosticRequest, TimeRange
from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import LogLevel
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId
from sentinelops.domain.log_event import LogEvent, ReadOnlyAttributes
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MAX_OFFSET = 10_000  # the store holds at most 9,999 events of one type
SEARCH_TEXT_MAX_LENGTH = 200


class LogQueryRequest(DiagnosticRequest):
    service_id: ServiceId
    time_range: TimeRange | None = None  # None: the whole incident window
    levels: Annotated[tuple[LogLevel, ...], Field(min_length=1)] | None = None
    search_text: (
        Annotated[str, StringConstraints(min_length=1, max_length=SEARCH_TEXT_MAX_LENGTH)] | None
    ) = None
    offset: Annotated[int, Field(ge=0, le=MAX_OFFSET)] = 0
    limit: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE

    @model_validator(mode="after")
    def _valid_filters(self) -> Self:
        if self.levels is not None and len(set(self.levels)) != len(self.levels):
            raise ValueError("levels must not repeat a level")
        if self.search_text is not None and not self.search_text.strip():
            raise ValueError("search_text must contain a non-whitespace character")
        return self


class LogRecord(DiagnosticModel):
    """One log event exactly as recorded."""

    evidence_id: EvidenceId
    timestamp: UtcDatetime
    level: LogLevel
    error_type: str | None
    trace_id: str | None
    message: str  # untrusted
    attributes: ReadOnlyAttributes  # untrusted values


class Page(DiagnosticModel):
    offset: NonNegativeInt
    limit: NonNegativeInt
    returned: NonNegativeInt
    has_more: bool
    next_offset: NonNegativeInt | None


class LogQueryResult(DiagnosticModel):
    incident_id: IncidentId
    service_id: ServiceId
    time_range: TimeRange
    total_matching: NonNegativeInt
    page: Page
    events: tuple[LogRecord, ...]


def query_service_logs(
    request: LogQueryRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> LogQueryResult:
    """Return one page of the service's log events that match every filter.

    Raises ``TypeError`` for a non-allow-listed argument type,
    ``IncidentMismatchError``, ``UnknownServiceError`` or
    ``TimeRangeOutsideWindowError`` for a request that does not fit this
    incident, and ``TopologyMismatchError`` if the topology does not cover the
    store.
    """

    require_context(request, LogQueryRequest, store, topology)
    service = service_in(topology, request.service_id)
    time_range = resolve_range(store, request.time_range)

    levels = frozenset(request.levels) if request.levels is not None else None
    needle = request.search_text.casefold() if request.search_text is not None else None

    matching = [
        event
        for event in select(store.log_events, service.id, time_range)
        if (levels is None or event.level in levels)
        and (needle is None or _contains(event, needle))
    ]

    start, stop = request.offset, request.offset + request.limit
    page = matching[start:stop]
    has_more = stop < len(matching)

    return LogQueryResult(
        incident_id=store.incident.id,
        service_id=service.id,
        time_range=time_range,
        total_matching=len(matching),
        page=Page(
            offset=request.offset,
            limit=request.limit,
            returned=len(page),
            has_more=has_more,
            next_offset=stop if has_more else None,
        ),
        events=tuple(_record(event) for event in page),
    )


def _contains(event: LogEvent, needle: str) -> bool:
    fields = [event.message, event.error_type or ""]
    fields.extend(value for value in event.attributes.values() if type(value) is str)

    return any(needle in text.casefold() for text in fields)


def _record(event: LogEvent) -> LogRecord:
    return LogRecord(
        evidence_id=event.id,
        timestamp=event.timestamp,
        level=event.level,
        error_type=event.error_type,
        trace_id=event.trace_id,
        message=event.message,
        attributes=dict(event.attributes),
    )
