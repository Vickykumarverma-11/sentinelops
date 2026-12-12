"""Deterministic generation of HealthCheckResult evidence for one incident (M8.3).

The health-check counterpart of the M8.1 log generator. Inputs are observable
data only: the incident ID, its time window, the service topology and
already-decided ``HealthCheckSpec`` objects. A spec describes *what is
observed* (one check result), never *why*: it carries no scenario ID, fault
category or evidence role. Choosing specs for a fault is the job of
scenario-specific planning code (``simulation.health_specs``).

Every result is checked with the existing domain rules: the spec reuses
``HealthCheckResult``'s own field types and cross-field validator, and every
result is checked against the topology with ``validate_health_check_topology``
(DOMAIN_MODEL.md §5.7). No domain rule is restated here.

Output order and IDs depend only on the *content* of the specs, not on the
order they are passed in: no clock, no randomness, no set or hash iteration.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, TypeAdapter, model_validator

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE, IncidentId, ServiceId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.validation import validate_health_check_topology

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)


def _health_check_field_type(name: str) -> Any:
    """Return ``HealthCheckResult``'s own annotated type for ``name``."""

    info = HealthCheckResult.model_fields[name]
    if not info.metadata:
        return info.annotation
    return Annotated[info.annotation, *info.metadata]


_TargetServiceId = _health_check_field_type("target_service_id")
_ResponseTimeMs = _health_check_field_type("response_time_ms")
_Detail = _health_check_field_type("detail")

# Declaration order of the domain enum: liveness < readiness < dependency.
_CHECK_TYPE_RANK: Mapping[HealthCheckType, int] = {
    check_type: rank for rank, check_type in enumerate(HealthCheckType)
}


class HealthCheckGenerationError(Exception):
    """Base exception for health-check evidence generation failures."""


class InvalidHealthCheckWindowError(HealthCheckGenerationError):
    """Raised when the incident window is empty, reversed or longer than six hours."""


class HealthCheckOutsideWindowError(HealthCheckGenerationError):
    """Raised when a spec's timestamp lies outside the inclusive incident window."""


class DuplicateHealthCheckError(HealthCheckGenerationError):
    """Raised when two specs describe the same check (time, service, type, target)."""


class HealthCheckEvidenceIdExhaustedError(HealthCheckGenerationError):
    """Raised when generation would need more than 9,999 HC evidence IDs."""


class HealthCheckSpec(BaseModel):
    """One observable health-check result, before it is given an evidence ID.

    Every field uses the same validation as the matching ``HealthCheckResult``
    field, and the domain's cross-field rules (target iff dependency check;
    ``unknown`` has no response time) are applied by calling the domain
    validator itself. The spec has no ``id`` or ``incident_id``: the generator
    assigns them. Extra fields (such as a scenario ID or role) are rejected.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    service_id: ServiceId
    timestamp: UtcDatetime
    check_type: HealthCheckType
    status: HealthStatus
    target_service_id: _TargetServiceId = None
    response_time_ms: _ResponseTimeMs = None
    detail: _Detail = None

    @model_validator(mode="after")
    def _domain_check_fields(self) -> Self:
        # The domain rule reads only check_type, status, target_service_id and
        # response_time_ms, which the spec has with identical types.
        HealthCheckResult.validate_check_fields(self)  # type: ignore[arg-type]
        return self


def health_check_identity(spec: HealthCheckSpec) -> tuple[object, ...]:
    """The identity and sort key of a check: timestamp, service, type, target.

    Two specs with the same identity describe the same check at the same time
    and are rejected as duplicates. Check types sort in enum declaration order;
    a missing target sorts first.
    """

    return (
        spec.timestamp,
        spec.service_id,
        _CHECK_TYPE_RANK[spec.check_type],
        (spec.target_service_id is not None, spec.target_service_id or ""),
    )


def _validate_window(window_start: datetime, window_end: datetime) -> tuple[datetime, datetime]:
    start = _UTC_DATETIME_ADAPTER.validate_python(window_start)
    end = _UTC_DATETIME_ADAPTER.validate_python(window_end)

    if start >= end:
        raise InvalidHealthCheckWindowError("window_start must be before window_end")

    if end - start > MAX_INCIDENT_WINDOW:
        raise InvalidHealthCheckWindowError(
            f"incident window must not exceed {MAX_INCIDENT_WINDOW}"
        )

    return start, end


def _validate_specs(specs: object) -> tuple[HealthCheckSpec, ...]:
    # A set has no stable order; a generator could be consumed once.
    if not isinstance(specs, tuple | list):
        raise TypeError("specs must be a tuple or list of HealthCheckSpec")

    for index, spec in enumerate(specs):
        if not isinstance(spec, HealthCheckSpec):
            raise TypeError(f"specs[{index}] must be a HealthCheckSpec, got {type(spec).__name__}")

    return tuple(specs)


def generate_health_checks(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    specs: tuple[HealthCheckSpec, ...] | list[HealthCheckSpec],
) -> tuple[HealthCheckResult, ...]:
    """Turn observable health-check specs into validated ``HealthCheckResult`` evidence.

    Results are ordered by ``health_check_identity``, so any permutation of the
    same specs gives identical output, and numbered ``{incident_id}-HC-0001``,
    ``-0002``, ... in that order.

    Checked in this order, before any result is built: argument types, the
    incident ID, the UTC window (``start < end``, at most six hours), every
    timestamp within ``[window_start, window_end]``, no duplicate check, and the
    9,999 evidence ID limit. Every result is then checked against the topology
    (``validate_health_check_topology``, which raises the domain's
    ``HealthCheckTopologyError`` subclasses) before the tuple is returned, so no
    partial result is ever returned.
    """

    validated_incident_id = _INCIDENT_ID_ADAPTER.validate_python(incident_id)

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    start, end = _validate_window(window_start, window_end)
    validated_specs = _validate_specs(specs)

    for spec in validated_specs:
        if not start <= spec.timestamp <= end:
            raise HealthCheckOutsideWindowError(
                f"Health-check spec timestamp {spec.timestamp.isoformat()} is outside the "
                f"incident window [{start.isoformat()}, {end.isoformat()}]"
            )

    ordered = sorted(validated_specs, key=health_check_identity)

    for previous, current in zip(ordered, ordered[1:], strict=False):
        if health_check_identity(previous) == health_check_identity(current):
            raise DuplicateHealthCheckError(
                f"Duplicate {current.check_type.value} check of '{current.service_id}'"
                f"{'' if current.target_service_id is None else ' → ' + current.target_service_id}"
                f" at {current.timestamp.isoformat()}"
            )

    if len(ordered) > MAX_EVIDENCE_SEQUENCE:
        raise HealthCheckEvidenceIdExhaustedError(
            f"Generation needs {len(ordered)} HC evidence IDs; the limit is {MAX_EVIDENCE_SEQUENCE}"
        )

    results = tuple(
        HealthCheckResult(
            id=f"{validated_incident_id}-HC-{sequence:04d}",
            incident_id=validated_incident_id,
            service_id=spec.service_id,
            timestamp=spec.timestamp,
            check_type=spec.check_type,
            status=spec.status,
            target_service_id=spec.target_service_id,
            response_time_ms=spec.response_time_ms,
            detail=spec.detail,
        )
        for sequence, spec in enumerate(ordered, start=1)
    )

    for result in results:
        validate_health_check_topology(result, topology)

    return results
