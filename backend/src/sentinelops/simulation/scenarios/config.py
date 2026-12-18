"""Explicit scenario configuration and the named propagation profile.

ADR-004 (clarification 3, R1) and DOMAIN_MODEL.md §3.2.1: every number that
shapes propagation comes from scenario configuration. A scenario may override
values; anything it omits falls back to a named, documented profile. The fully
resolved configuration (``resolver.ResolvedScenarioConfig``) is what
``GroundTruth.resolved_config`` will hold.

This module defines:

- the override models a scenario file may contain (``EdgeOverride``,
  ``ResourcesOverride``);
- settings that are not profile defaults (``FallbackProtection``,
  ``RedisOutageFault``);
- the resolved value models (``EdgeConfig``, ``Resources``);
- ``PROPAGATION_PROFILE_V1``, the only profile so far.

Everything here is hidden, simulation-side configuration. None of it is
evidence or tool output.

No propagation arithmetic lives here; that is a later M7 stage.
"""

import math
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    Strict,
    StrictBool,
    StringConstraints,
    model_validator,
)

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import DependencyKind
from sentinelops.domain.identifiers import ServiceId


class ScenarioConfigurationError(Exception):
    """Raised when a scenario's configuration cannot be resolved consistently.

    ADR-004 R1 names this error. Later M7 stages also raise it when a
    configuration implies a breach of the fallback ceiling (reject, don't clamp).
    """


# --- Numbers ------------------------------------------------------------------------


def _require_finite_number(value: object) -> float:
    """Accept finite ints and floats only; reject bool, str, Decimal, NaN and inf."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be an integer or float")

    try:
        number = float(value)
    except OverflowError:
        raise ValueError("value must be finite") from None

    if not math.isfinite(number):
        raise ValueError("value must be finite")

    return number


FiniteFloat = Annotated[float, BeforeValidator(_require_finite_number)]

# Ranges from DOMAIN_MODEL.md §3.2.1: shares in [0, 1], timeouts > 0, the
# ceiling in (0, 1). A hit ratio is a ratio, so [0, 1].
RequestShare = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]
CacheHitRatio = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]
TimeoutMs = Annotated[FiniteFloat, Field(gt=0.0)]
UtilisationCeiling = Annotated[FiniteFloat, Field(gt=0.0, lt=1.0)]
FailingFraction = Annotated[FiniteFloat, Field(gt=0.0, le=1.0)]
ConnectionCount = Annotated[int, Strict(), Field(ge=1)]


# --- Edges ---------------------------------------------------------------------------


class EdgeId(StrEnum):
    """The approved dependency edges E1–E7 (ADR-004, DOMAIN_MODEL.md §3.2)."""

    E1 = "E1"
    E2 = "E2"
    E3 = "E3"
    E4 = "E4"
    E5 = "E5"
    E6 = "E6"
    E7 = "E7"


def _require_str(value: object) -> object:
    """Reject non-strings before enum validation, which would decode ``bytes`` (BUG-001)."""

    if not isinstance(value, str):
        raise ValueError("edge ID must be a string")

    return value


EdgeKey = Annotated[EdgeId, BeforeValidator(_require_str)]


def _freeze_edges[T](value: Mapping[EdgeId, T]) -> Mapping[EdgeId, T]:
    # Sorted by edge ID, so iteration order never depends on input order.
    return MappingProxyType({edge_id: value[edge_id] for edge_id in sorted(value)})


def _serialize_edges(value: Mapping[EdgeId, BaseModel]) -> dict[str, dict]:
    return {edge_id.value: config.model_dump(mode="json") for edge_id, config in value.items()}


class EdgeOverride(BaseModel):
    """Scenario values that replace the profile's values for one edge.

    Omit a field to keep the profile value. An explicit ``null`` is rejected,
    because it would be ambiguous between "omit" and "no value".
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_share: RequestShare | None = None
    timeout_ms: TimeoutMs | None = None
    baseline_cache_hit_ratio: CacheHitRatio | None = None

    @model_validator(mode="after")
    def _reject_null_and_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("an edge override must set at least one value")

        for name in sorted(self.model_fields_set):
            if getattr(self, name) is None:
                raise ValueError(f"'{name}' must be omitted, not null")

        return self


class EdgeConfig(BaseModel):
    """Fully resolved parameters of one dependency edge."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: ServiceId
    target_id: ServiceId
    kind: DependencyKind
    request_share: RequestShare
    timeout_ms: TimeoutMs
    baseline_cache_hit_ratio: CacheHitRatio | None = None

    @model_validator(mode="after")
    def _hit_ratio_only_on_cache_edges(self) -> Self:
        if self.source_id == self.target_id:
            raise ValueError("an edge cannot point at its own source")

        is_cache = self.kind is DependencyKind.CACHE

        if is_cache and self.baseline_cache_hit_ratio is None:
            raise ValueError("a cache edge needs baseline_cache_hit_ratio")

        if not is_cache and self.baseline_cache_hit_ratio is not None:
            raise ValueError(
                f"baseline_cache_hit_ratio applies only to cache edges, not '{self.kind.value}'"
            )

        return self


EdgeOverrides = Annotated[
    Mapping[EdgeKey, EdgeOverride],
    AfterValidator(_freeze_edges),
    PlainSerializer(_serialize_edges, return_type=dict),
]

EdgeConfigs = Annotated[
    Mapping[EdgeKey, EdgeConfig],
    AfterValidator(_freeze_edges),
    PlainSerializer(_serialize_edges, return_type=dict),
]


class EdgeEndpoints(BaseModel):
    """Caller, callee and kind of one approved edge."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: ServiceId
    target_id: ServiceId
    kind: DependencyKind


# The single production definition of the approved E1–E7 edges (ADR-004,
# DOMAIN_MODEL.md §3.1, §3.2): which edge ID means which caller, callee and
# dependency kind. Profiles take their endpoints from here, and every resolved
# configuration is checked against it.
APPROVED_EDGE_ENDPOINTS: Mapping[EdgeId, EdgeEndpoints] = MappingProxyType(
    {
        EdgeId.E1: EdgeEndpoints(
            source_id="order-service", target_id="payment-service", kind=DependencyKind.SYNC_RPC
        ),
        EdgeId.E2: EdgeEndpoints(
            source_id="order-service", target_id="inventory-service", kind=DependencyKind.SYNC_RPC
        ),
        EdgeId.E3: EdgeEndpoints(
            source_id="order-service", target_id="database", kind=DependencyKind.DATABASE
        ),
        EdgeId.E4: EdgeEndpoints(
            source_id="payment-service", target_id="database", kind=DependencyKind.DATABASE
        ),
        EdgeId.E5: EdgeEndpoints(
            source_id="inventory-service", target_id="database", kind=DependencyKind.DATABASE
        ),
        EdgeId.E6: EdgeEndpoints(
            source_id="inventory-service", target_id="redis-cache", kind=DependencyKind.CACHE
        ),
        EdgeId.E7: EdgeEndpoints(
            source_id="order-service", target_id="redis-cache", kind=DependencyKind.CACHE
        ),
    }
)


def require_all_edges(edges: Mapping[EdgeId, EdgeConfig]) -> None:
    """Raise ``ValueError`` unless ``edges`` is exactly E1–E7 with approved endpoints.

    Keys outside E1–E7 cannot occur: they fail ``EdgeId`` validation first.
    """

    missing = [edge_id.value for edge_id in EdgeId if edge_id not in edges]

    if missing:
        raise ValueError(f"edges are incomplete; missing {', '.join(missing)}")

    for edge_id, config in edges.items():
        approved = APPROVED_EDGE_ENDPOINTS[edge_id]
        actual = (config.source_id, config.target_id, config.kind)
        expected = (approved.source_id, approved.target_id, approved.kind)

        if actual != expected:
            raise ValueError(
                f"edge {edge_id.value} must be {expected[0]} -> {expected[1]} "
                f"({expected[2].value}), got {actual[0]} -> {actual[1]} ({actual[2].value})"
            )


# --- Resources -----------------------------------------------------------------------


class DatabaseResourcesOverride(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    db_connections_max: ConnectionCount


class ResourcesOverride(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    database: DatabaseResourcesOverride


class DatabaseResources(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    db_connections_max: ConnectionCount


class Resources(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    database: DatabaseResources


# --- Settings without a profile default ---------------------------------------------


class FallbackProtection(BaseModel):
    """Per-scenario fallback protection (ADR-004 R1, DOMAIN_MODEL.md §3.5).

    Not a system rule: no profile enables it and no default ceiling exists.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: StrictBool
    db_connection_utilisation_ceiling: UtilisationCeiling | None = None

    @model_validator(mode="after")
    def _ceiling_matches_enabled(self) -> Self:
        if self.enabled and self.db_connection_utilisation_ceiling is None:
            raise ValueError("enabled fallback protection needs db_connection_utilisation_ceiling")

        if not self.enabled and self.db_connection_utilisation_ceiling is not None:
            raise ValueError("a ceiling is only allowed when fallback protection is enabled")

        return self


DISABLED_FALLBACK_PROTECTION = FallbackProtection(enabled=False)


class RedisOutageFault(BaseModel):
    """Timing and size of a redis outage.

    ``end_at`` omitted means the fault lasts until the scenario window ends; the
    resolver writes the explicit end time into the resolved configuration.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    start_at: UtcDatetime
    end_at: UtcDatetime | None = None
    failing_fraction: FailingFraction

    @model_validator(mode="after")
    def _end_after_start(self) -> Self:
        if self.end_at is not None and self.end_at <= self.start_at:
            raise ValueError("fault end_at must be after start_at")

        return self


# --- S11: fault parameters of the other categories (ADR-019) -------------------------
#
# Each model has its own field set and forbids extra keys, so exactly one of
# them (or ``RedisOutageFault``) accepts a given fault object; which one is
# allowed for which category is checked by ``validate_fault_settings``. None of
# them changes how a redis fault serialises.

AddedLatencyMs = Annotated[FiniteFloat, Field(gt=0.0)]


class _TimedFault(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    start_at: UtcDatetime
    end_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _end_after_start(self) -> Self:
        if self.end_at is not None and self.end_at <= self.start_at:
            raise ValueError("fault end_at must be after start_at")

        return self


class DatabaseExhaustionFault(_TimedFault):
    """A connection leak: ``leaked_connections`` pooled connections are never returned.

    Whether that exhausts the pool depends on the healthy demand; propagation
    rejects a leak that leaves enough working connections (ADR-019).
    """

    leaked_connections: ConnectionCount


class LatencyRegressionFault(_TimedFault):
    """An application service's own request processing slows by ``added_latency_ms``.

    ``component_id`` is hidden configuration: which service regressed.
    """

    component_id: ServiceId
    added_latency_ms: AddedLatencyMs


class PaymentFailureFault(_TimedFault):
    """payment-service fails ``error_fraction`` of its requests with its own error."""

    error_fraction: FailingFraction


FaultParameters = (
    RedisOutageFault | DatabaseExhaustionFault | LatencyRegressionFault | PaymentFailureFault
)


# --- Profile -------------------------------------------------------------------------

ProfileName = Annotated[
    str,
    Strict(),
    StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$"),
]


class PropagationProfile(BaseModel):
    """A named, complete set of default propagation parameters."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: ProfileName
    edges: EdgeConfigs
    resources: Resources

    @model_validator(mode="after")
    def _complete(self) -> Self:
        require_all_edges(self.edges)
        return self


def _profile_edge(edge_id: EdgeId, **values: float) -> EdgeConfig:
    """An ``EdgeConfig`` with the approved endpoints of ``edge_id`` and ``values``."""

    return EdgeConfig(**APPROVED_EDGE_ENDPOINTS[edge_id].model_dump(), **values)


# propagation-profile-v1: the defaults of DOMAIN_MODEL.md §3.2 (edge table) and
# the healthy pool size of healthy-baseline-v3 (§5.6, db_connections_max 100).
# Designed simulation values, not measured. It deliberately has no fallback
# protection and no fault: those are per-scenario settings (ADR-004 R1).
PROPAGATION_PROFILE_V1 = PropagationProfile(
    name="propagation-profile-v1",
    edges={
        # checkout only
        EdgeId.E1: _profile_edge(EdgeId.E1, request_share=0.30, timeout_ms=2000.0),
        EdgeId.E2: _profile_edge(EdgeId.E2, request_share=0.60, timeout_ms=1000.0),
        # database edges: 500 ms connection acquire
        EdgeId.E3: _profile_edge(EdgeId.E3, request_share=1.00, timeout_ms=500.0),
        EdgeId.E4: _profile_edge(EdgeId.E4, request_share=1.00, timeout_ms=500.0),
        EdgeId.E5: _profile_edge(EdgeId.E5, request_share=1.00, timeout_ms=500.0),
        EdgeId.E6: _profile_edge(
            EdgeId.E6, request_share=0.90, timeout_ms=50.0, baseline_cache_hit_ratio=0.90
        ),
        EdgeId.E7: _profile_edge(
            EdgeId.E7, request_share=0.40, timeout_ms=50.0, baseline_cache_hit_ratio=0.70
        ),
    },
    resources=Resources(database=DatabaseResources(db_connections_max=100)),
)

DEFAULT_PROPAGATION_PROFILE = PROPAGATION_PROFILE_V1.name

PROPAGATION_PROFILES: Mapping[str, PropagationProfile] = MappingProxyType(
    {PROPAGATION_PROFILE_V1.name: PROPAGATION_PROFILE_V1}
)


def known_profile_name(value: str) -> str:
    """Field validator: ``value`` must name a defined profile."""

    if value not in PROPAGATION_PROFILES:
        known = ", ".join(sorted(PROPAGATION_PROFILES))
        raise ValueError(f"unknown propagation profile '{value}'; known: {known}")

    return value
