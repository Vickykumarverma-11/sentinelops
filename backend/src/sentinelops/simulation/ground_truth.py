"""Hidden causal record of a scenario run (ADR-003; DOMAIN_MODEL.md §3.5, §6.1).

This module will hold ``GroundTruth``. For now it defines only
``PropagationRecord``, the ``GroundTruth.propagation`` part for the protected
redis fallback (DOMAIN_MODEL.md §3.5, "causal record"). ``GroundTruth`` itself,
with its root cause, roles and ``resolved_config``, is not implemented yet: it
needs evidence generation and the sealed store. The resolved configuration it
will hold is ``scenarios.resolver.ResolvedScenarioConfig``.

Nothing here is evidence or tool output. Diagnostics must never receive it (T1).
The values are filled in by the propagation stage of M7; this module computes
nothing.
"""

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    Strict,
    model_validator,
)

from sentinelops.simulation.scenarios.config import (
    EdgeId,
    EdgeKey,
    FiniteFloat,
    UtilisationCeiling,
)

CACHE_EDGES = frozenset({EdgeId.E6, EdgeId.E7})

# Tolerance for "total equals the sum of the parts", the same as the snapshot's
# utilisation rule (DOMAIN_MODEL.md §5.6).
_SUM_TOLERANCE = 1e-9

NonNegative = Annotated[FiniteFloat, Field(ge=0.0)]
Ratio = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]


class EdgePropagation(BaseModel):
    """What one cache edge (E6 or E7) caused at the database, versus baseline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fallback_requests_per_s: NonNegative
    added_db_queries_per_s: NonNegative


def _cache_edges_only(
    value: Mapping[EdgeId, EdgePropagation],
) -> Mapping[EdgeId, EdgePropagation]:
    unexpected = sorted(edge_id.value for edge_id in value if edge_id not in CACHE_EDGES)

    if unexpected:
        raise ValueError(f"propagation is recorded only for cache edges; got {unexpected}")

    if not value:
        raise ValueError("at least one cache edge must be recorded")

    return MappingProxyType({edge_id: value[edge_id] for edge_id in sorted(value)})


def _serialize_edge_propagation(value: Mapping[EdgeId, EdgePropagation]) -> dict[str, dict]:
    return {edge_id.value: record.model_dump(mode="json") for edge_id, record in value.items()}


class PropagationRecord(BaseModel):
    """Hidden record of the fallback load a redis outage caused.

    An observer sees only the total database load; the part *caused by* the
    fallback is ground truth (DOMAIN_MODEL.md §3.5).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    edges: Annotated[
        Mapping[EdgeKey, EdgePropagation],
        AfterValidator(_cache_edges_only),
        PlainSerializer(_serialize_edge_propagation, return_type=dict),
    ]
    added_db_queries_per_s: NonNegative
    added_db_connections_active: Annotated[int, Strict(), Field(ge=0)]
    peak_db_connection_utilisation: Ratio
    db_connection_utilisation_ceiling: UtilisationCeiling | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        parts = math.fsum(record.added_db_queries_per_s for record in self.edges.values())

        if abs(self.added_db_queries_per_s - parts) > _SUM_TOLERANCE:
            raise ValueError(
                f"added_db_queries_per_s {self.added_db_queries_per_s} does not equal "
                f"the sum over edges {parts}"
            )

        ceiling = self.db_connection_utilisation_ceiling
        if ceiling is not None and self.peak_db_connection_utilisation > ceiling:
            # Reject, don't clamp (ADR-004 R1): a breaching run is never recorded.
            raise ValueError(
                f"peak utilisation {self.peak_db_connection_utilisation} exceeds "
                f"the ceiling {ceiling}"
            )

        return self
