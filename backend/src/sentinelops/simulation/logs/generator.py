"""Deterministic generation of LogEvent evidence for one incident (M8.1).

Inputs are observable data only: the incident ID, its time window, the service
topology and already-resolved ``LogEventSpec`` objects. A spec describes *what
is observed* (one log line), never *why*: it carries no scenario ID, fault
category, expected outcome or evidence role. Choosing specs for a fault is the
job of scenario-specific code on the simulation side of the GroundTruth
boundary (a later milestone). The generator never receives a
``ScenarioDefinition``, ``GroundTruth`` or ``PropagationRecord``.

Messages and attributes are UNTRUSTED (DOMAIN_MODEL.md §5.5). They are copied
into ``LogEvent`` verbatim: never parsed, executed, interpreted or sanitised.

Output order and IDs depend only on the *content* of the specs, not on the
order they are passed in: no clock, no randomness, no set or hash iteration.
"""

import json
from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import LogLevel
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE, IncidentId, ServiceId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.topology import ServiceTopology

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)


def _log_event_field_type(name: str) -> Any:
    """Return ``LogEvent``'s own annotated type for ``name``.

    The spec reuses the domain constraints instead of restating them, so the
    two cannot drift apart (DOMAIN_MODEL.md §5.5).
    """

    info = LogEvent.model_fields[name]
    if not info.metadata:
        return info.annotation
    return Annotated[info.annotation, *info.metadata]


_LogMessage = _log_event_field_type("message")
_LogErrorType = _log_event_field_type("error_type")
_LogTraceId = _log_event_field_type("trace_id")
_LogAttributes = _log_event_field_type("attributes")

# Declaration order of the domain enum: debug < info < ... < critical.
_LEVEL_RANK: Mapping[LogLevel, int] = {level: rank for rank, level in enumerate(LogLevel)}


class LogGenerationError(Exception):
    """Base exception for log evidence generation failures."""


class InvalidLogWindowError(LogGenerationError):
    """Raised when the incident window is empty, reversed or longer than six hours."""


class UnknownLogServiceError(LogGenerationError):
    """Raised when a spec names a service that is not in the topology."""


class LogOutsideWindowError(LogGenerationError):
    """Raised when a spec's timestamp lies outside the inclusive incident window."""


class LogEvidenceIdExhaustedError(LogGenerationError):
    """Raised when generation would need more than 9,999 LOG evidence IDs."""


class LogEventSpec(BaseModel):
    """One observable log line, before it is given an evidence ID.

    Every field uses the same validation as the matching ``LogEvent`` field.
    The spec has no ``id`` or ``incident_id``: those are assigned by the
    generator. Extra fields (such as a scenario ID or role) are rejected.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    service_id: ServiceId
    timestamp: UtcDatetime
    level: LogLevel
    message: _LogMessage
    error_type: _LogErrorType = None
    trace_id: _LogTraceId = None
    # Defaults are not validated, so the default must already be read-only.
    attributes: _LogAttributes = Field(default_factory=lambda: MappingProxyType({}))


def _validate_window(window_start: datetime, window_end: datetime) -> tuple[datetime, datetime]:
    start = _UTC_DATETIME_ADAPTER.validate_python(window_start)
    end = _UTC_DATETIME_ADAPTER.validate_python(window_end)

    if start >= end:
        raise InvalidLogWindowError("window_start must be before window_end")

    if end - start > MAX_INCIDENT_WINDOW:
        raise InvalidLogWindowError(f"incident window must not exceed {MAX_INCIDENT_WINDOW}")

    return start, end


def _validate_specs(specs: object) -> tuple[LogEventSpec, ...]:
    # A set would silently merge duplicates and has no stable order; a
    # generator could be consumed once. Only ordered, re-iterable sequences.
    if not isinstance(specs, tuple | list):
        raise TypeError("specs must be a tuple or list of LogEventSpec")

    for index, spec in enumerate(specs):
        if not isinstance(spec, LogEventSpec):
            raise TypeError(f"specs[{index}] must be a LogEventSpec, got {type(spec).__name__}")

    return tuple(specs)


def log_spec_sort_key(spec: LogEventSpec) -> tuple[object, ...]:
    """Total order over spec *content*: equal keys mean identical log lines.

    Timestamp first, then service ID, level (enum declaration order), message,
    error type, trace ID and attributes. Missing optional values sort first.
    Attributes are compared as canonical JSON with sorted keys, which keeps
    ``True`` and ``1`` distinct and never depends on mapping insertion order.
    """

    return (
        spec.timestamp,
        spec.service_id,
        _LEVEL_RANK[spec.level],
        spec.message,
        (spec.error_type is not None, spec.error_type or ""),
        (spec.trace_id is not None, spec.trace_id or ""),
        json.dumps(dict(spec.attributes), sort_keys=True, allow_nan=False),
    )


def generate_log_events(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    specs: tuple[LogEventSpec, ...] | list[LogEventSpec],
) -> tuple[LogEvent, ...]:
    """Turn observable log specs into validated, immutable ``LogEvent`` evidence.

    Events are ordered by ``log_spec_sort_key``, so any permutation of the same
    specs gives identical output. They share one LOG sequence for the incident:
    ``{incident_id}-LOG-0001``, ``-0002``, ... in that order (the MET
    convention). Duplicate specs are kept: repeated identical log lines are
    legitimate observations, and each gets its own ID. Attribute keys are
    emitted in sorted order, so equivalent inputs also serialise identically.

    Everything is checked before any event is built: argument types, the
    incident ID, the UTC window (``start < end``, at most six hours), that every
    spec's service is in ``topology`` and its timestamp is within
    ``[window_start, window_end]``, and the 9,999 evidence ID limit. No partial
    result is ever returned.
    """

    validated_incident_id = _INCIDENT_ID_ADAPTER.validate_python(incident_id)

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    start, end = _validate_window(window_start, window_end)
    validated_specs = _validate_specs(specs)
    topology_ids = frozenset(service.id for service in topology.services)

    for spec in validated_specs:
        if spec.service_id not in topology_ids:
            raise UnknownLogServiceError(
                f"Log spec names service '{spec.service_id}', which is not in the topology"
            )

        if not start <= spec.timestamp <= end:
            raise LogOutsideWindowError(
                f"Log spec timestamp {spec.timestamp.isoformat()} is outside the "
                f"incident window [{start.isoformat()}, {end.isoformat()}]"
            )

    if len(validated_specs) > MAX_EVIDENCE_SEQUENCE:
        raise LogEvidenceIdExhaustedError(
            f"Generation needs {len(validated_specs)} LOG evidence IDs; "
            f"the limit is {MAX_EVIDENCE_SEQUENCE}"
        )

    # sorted() is stable, and the key is total over content, so ties are
    # identical specs and their relative order cannot change the output.
    ordered = sorted(validated_specs, key=log_spec_sort_key)

    return tuple(
        LogEvent(
            id=f"{validated_incident_id}-LOG-{sequence:04d}",
            incident_id=validated_incident_id,
            service_id=spec.service_id,
            timestamp=spec.timestamp,
            level=spec.level,
            message=spec.message,
            error_type=spec.error_type,
            trace_id=spec.trace_id,
            # Key order is not meaningful; sorting it makes equivalent inputs
            # serialise identically. Keys and values are unchanged.
            attributes=dict(sorted(spec.attributes.items())),
        )
        for sequence, spec in enumerate(ordered, start=1)
    )
