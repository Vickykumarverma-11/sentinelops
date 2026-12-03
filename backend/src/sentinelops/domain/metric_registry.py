"""Domain-owned metric metadata registry (DOMAIN_MODEL.md §5.6; ADR-013 D2, D7).

Each ``MetricSpec`` records what the approved documents say about one
``MetricName``: unit, validity bounds and applicability per service kind.

Unresolved metadata is explicit, never defaulted:

- ``unit=None``: unit not yet decided (ADR-013 Q-M3).
- ``bounds=None``: bounds not yet decided (Q-M3). Inside ``MetricBounds``, a
  ``None`` minimum or maximum means that side is documented as unbounded.
- ``Applicability.TBD``: the documents do not decide (Q-M1). TBD does **not**
  mean "not applicable".

Bounds are **validity** bounds (what a value can be at all). They are not
healthy operating ranges; "normal bounds" in §5.4.1 is undefined (Q-M7) and is
not represented here.

This module is metadata only. Snapshot completeness, consistency rules and
applicability enforcement are later migration steps (ADR-013 M4, M5).
"""

import math
from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Strict,
    StringConstraints,
    field_validator,
    model_validator,
)

from sentinelops.domain.enums import DependencyKind, ServiceKind
from sentinelops.domain.errors import DomainError
from sentinelops.domain.metric_name import MetricName


class MetricSpecRegistryError(DomainError):
    """Base class for metric registry rule violations."""


class DuplicateMetricSpecError(MetricSpecRegistryError):
    """Raised when a registry is given two specs for the same ``MetricName``."""

    def __init__(self, name: MetricName) -> None:
        self.name = name
        super().__init__(f"Duplicate metric spec for '{name.value}'")


class UnknownMetricNameError(MetricSpecRegistryError):
    """Raised when a lookup uses a string that is not a ``MetricName`` value."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"Unknown metric name: {name!r}")


class MetricSpecNotFoundError(MetricSpecRegistryError):
    """Raised when a valid ``MetricName`` has no spec in this registry."""

    def __init__(self, name: MetricName) -> None:
        self.name = name
        super().__init__(f"No metric spec registered for '{name.value}'")


class Applicability(StrEnum):
    """Whether a metric applies to a service kind, per the approved documents."""

    APPLICABLE = "applicable"
    NOT_APPLICABLE = "not_applicable"
    TBD = "tbd"


def _require_real_number(value: object) -> object:
    """Reject bool, Decimal, str and other non-int/float bound values."""

    if value is None:
        return value

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("bound must be an int or float")

    return value


BoundValue = Annotated[
    float | None,
    BeforeValidator(_require_real_number),
]


class MetricBounds(BaseModel):
    """Documented validity bounds. ``None`` on a side means documented as unbounded."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    minimum: BoundValue = None
    maximum: BoundValue = None

    @field_validator("minimum", "maximum")
    @classmethod
    def _finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("bound must be finite")

        return value

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum cannot exceed maximum")

        return self


class MetricSpec(BaseModel):
    """Approved metadata for one metric name."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: MetricName
    unit: Annotated[str, Strict(), StringConstraints(min_length=1, max_length=50)] | None
    bounds: MetricBounds | None
    application: Applicability
    database: Applicability
    cache: Applicability
    # ADR-013 D5: applicable to an application service only if it has a
    # dependency of this kind (checked against the topology in M5).
    requires_dependency_kind: DependencyKind | None = None

    @model_validator(mode="after")
    def _dependency_condition_needs_application(self) -> Self:
        if (
            self.requires_dependency_kind is not None
            and self.application is not Applicability.APPLICABLE
        ):
            raise ValueError(
                "requires_dependency_kind is only valid when the metric applies to "
                "application services"
            )

        return self

    def applicability_for(self, kind: ServiceKind) -> Applicability:
        """Return the applicability of this metric for ``kind``."""

        if not isinstance(kind, ServiceKind):
            raise TypeError("kind must be a ServiceKind")

        return {
            ServiceKind.APPLICATION: self.application,
            ServiceKind.DATABASE: self.database,
            ServiceKind.CACHE: self.cache,
        }[kind]


def _canonical_order(specs: tuple[MetricSpec, ...]) -> tuple[MetricSpec, ...]:
    """Reject duplicates, then order specs by ``MetricName`` declaration order."""

    seen: set[MetricName] = set()

    for spec in specs:
        if spec.name in seen:
            raise DuplicateMetricSpecError(spec.name)
        seen.add(spec.name)

    declaration_order = {name: index for index, name in enumerate(MetricName)}

    return tuple(sorted(specs, key=lambda spec: declaration_order[spec.name]))


class MetricSpecRegistry(BaseModel):
    """Immutable, deterministic lookup of ``MetricSpec`` by ``MetricName``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    specs: tuple[MetricSpec, ...]

    @field_validator("specs", mode="after")
    @classmethod
    def _validate_specs(cls, specs: tuple[MetricSpec, ...]) -> tuple[MetricSpec, ...]:
        return _canonical_order(specs)

    def get(self, name: MetricName | str) -> MetricSpec:
        """Return the spec for ``name``.

        Raises ``TypeError`` for non-strings, ``UnknownMetricNameError`` for a
        string that is not a ``MetricName`` value, and
        ``MetricSpecNotFoundError`` for a valid name this registry lacks.
        """

        if not isinstance(name, str):
            raise TypeError("metric name must be a MetricName or str")

        try:
            metric_name = MetricName(name)
        except ValueError:
            raise UnknownMetricNameError(name) from None

        for spec in self.specs:
            if spec.name is metric_name:
                return spec

        raise MetricSpecNotFoundError(metric_name)

    def names(self) -> tuple[MetricName, ...]:
        """Return the registered names in ``MetricName`` declaration order."""

        return tuple(spec.name for spec in self.specs)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in {spec.name.value for spec in self.specs}

    def __len__(self) -> int:
        return len(self.specs)


_APPLICABLE = Applicability.APPLICABLE
_NOT_APPLICABLE = Applicability.NOT_APPLICABLE
_TBD = Applicability.TBD


def _tbd_spec(
    name: MetricName,
    *,
    application: Applicability = _TBD,
    database: Applicability = _TBD,
    cache: Applicability = _TBD,
) -> MetricSpec:
    """Spec whose unit and bounds are unresolved (ADR-013 Q-M3)."""

    return MetricSpec(
        name=name,
        unit=None,
        bounds=None,
        application=application,
        database=database,
        cache=cache,
    )


# ADR-013 MetricName table / DOMAIN_MODEL.md §5.6, as approved 2026-12-04.
METRIC_REGISTRY = MetricSpecRegistry(
    specs=(
        _tbd_spec(MetricName.REQUEST_RATE_RPS),
        _tbd_spec(MetricName.ERROR_RATE, application=_APPLICABLE),  # §3.3, §3.4
        _tbd_spec(MetricName.LATENCY_P50_MS),
        _tbd_spec(MetricName.LATENCY_P99_MS, application=_APPLICABLE),  # §3.3, §3.4
        _tbd_spec(MetricName.DB_CONNECTIONS_ACTIVE, database=_APPLICABLE),  # §3.4, §3.5, T7
        _tbd_spec(MetricName.DB_CONNECTIONS_MAX, database=_APPLICABLE),  # §3.4, §3.5
        _tbd_spec(MetricName.DB_CONNECTION_WAIT_MS, database=_APPLICABLE),  # §3.4
        MetricSpec(  # §5.6 R1 table; ADR-004 R1
            name=MetricName.DB_CONNECTION_UTILISATION,
            unit="ratio",
            bounds=MetricBounds(minimum=0.0, maximum=1.0),
            application=_NOT_APPLICABLE,
            database=_APPLICABLE,
            cache=_NOT_APPLICABLE,
        ),
        MetricSpec(  # §5.6 R1 table; ADR-004 R1
            name=MetricName.DB_QUERIES_PER_S,
            unit="queries/s",
            bounds=MetricBounds(minimum=0.0),
            application=_NOT_APPLICABLE,
            database=_APPLICABLE,
            cache=_NOT_APPLICABLE,
        ),
        _tbd_spec(MetricName.CACHE_HIT_RATIO),
        _tbd_spec(MetricName.CACHE_CONNECTION_ERRORS_PER_S),
        MetricSpec(  # §5.6 R1 table; ADR-004 R1; ADR-013 D5
            name=MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
            unit="req/s",
            bounds=MetricBounds(minimum=0.0),
            application=_APPLICABLE,
            database=_NOT_APPLICABLE,
            cache=_NOT_APPLICABLE,
            requires_dependency_kind=DependencyKind.CACHE,
        ),
    )
)
