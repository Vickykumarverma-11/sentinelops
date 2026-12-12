"""Deterministic request identity and trace IDs (M8.2).

One ``RequestIdentity`` names one request that experienced an occurrence: the
incident, the service whose request stream the ordinal counts (``origin``), the
dependency the request was using (``target``) and the stream ordinal. The
planner builds it once per individual occurrence and gives the same identity to
every log line about that request, caller and callee alike, so no service keeps
its own counter.

``trace_id_for`` hashes the identity with SHA-256 and keeps the first 32 hex
digits (``LogEvent.trace_id`` allows at most 32). Fields are joined with
U+001F, which neither ``IncidentId`` nor ``ServiceId`` can contain, so two
different identities can never produce the same hash input.

Limitation: in M8.2 the redis outage produces no caller/callee log pair
(redis-cache is down and the database does not log, L12), so cross-service
correlation is exercised only at unit level.
"""

import hashlib
from collections.abc import Iterable
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, Strict

from sentinelops.domain.identifiers import IncidentId, ServiceId
from sentinelops.simulation.log_specs.errors import LogPlanningError

TRACE_ID_SCHEME = "sentinelops-trace-v1"
TRACE_ID_SEPARATOR = "\x1f"
TRACE_ID_HEX_LENGTH = 32


class RequestIdentity(BaseModel):
    """The shared identity of one request across every service that logs it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: IncidentId
    origin_service_id: ServiceId
    target_service_id: ServiceId
    ordinal: Annotated[int, Strict(), Field(ge=1)]


def trace_hash_input(identity: RequestIdentity) -> str:
    """The exact string that is hashed: scheme and fields joined by U+001F."""

    if not isinstance(identity, RequestIdentity):
        raise TypeError("identity must be a RequestIdentity")

    return TRACE_ID_SEPARATOR.join(
        (
            TRACE_ID_SCHEME,
            identity.incident_id,
            identity.origin_service_id,
            identity.target_service_id,
            str(identity.ordinal),
        )
    )


def trace_id_for(identity: RequestIdentity) -> str:
    """Lowercase hex trace ID: the first 32 digits of SHA-256 of the identity."""

    digest = hashlib.sha256(trace_hash_input(identity).encode("utf-8")).hexdigest()
    return digest[:TRACE_ID_HEX_LENGTH]


def require_unique_trace_ids(trace_ids: Iterable[str]) -> None:
    """Raise ``LogPlanningError`` if any trace ID occurs twice (reject, never merge)."""

    seen: set[str] = set()

    for trace_id in trace_ids:
        if trace_id in seen:
            raise LogPlanningError(f"duplicate trace ID {trace_id}")

        seen.add(trace_id)
