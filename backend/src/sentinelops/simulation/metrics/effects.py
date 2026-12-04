"""Generic, deterministic fault effects on simulated metric values.

A ``MetricEffect`` replaces one metric of one service with a fixed value over a
half-open time interval ``[start_at, end_at)``. It is applied on top of the
healthy baseline and never changes the baseline itself.

An effect describes *what is observed*, not *why*: it carries no fault
category, scenario or root-cause information. Choosing effects for a fault is
the job of scenario-specific configuration (a later milestone), which stays on
the simulation side of the GroundTruth boundary. No numeric fault parameters
live in this module.
"""

import math
from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    model_validator,
)

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.identifiers import ServiceId
from sentinelops.domain.metric_name import MetricName


class MetricEffectError(Exception):
    """Base exception for invalid metric effects."""


class OverlappingMetricEffectsError(MetricEffectError):
    """Raised when two effects target the same metric over overlapping intervals."""


def _require_metric_value(value: object) -> float:
    """Accept only non-negative finite ints and floats (no bool, str or Decimal).

    Accepted values are stored as ``float``, like snapshot values (ADR-013 D12).
    Bounds, whole numbers and consistency are checked by ``MetricSnapshot`` when
    the effect is applied.
    """

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("effect value must be an integer or float")

    try:
        number = float(value)
    except OverflowError:
        # An int too large for a float (e.g. 10**400); same message as non-finite floats.
        raise ValueError("effect value must be finite") from None

    if not math.isfinite(number):
        raise ValueError("effect value must be finite")

    if number < 0:
        raise ValueError("effect value cannot be negative")

    return number


EffectValue = Annotated[float, BeforeValidator(_require_metric_value)]


def _require_str(value: object) -> object:
    """Reject non-strings before enum validation, which would decode ``bytes`` (BUG-001)."""

    if not isinstance(value, str):
        raise ValueError("metric_name must be a string")

    return value


EffectMetricName = Annotated[MetricName, BeforeValidator(_require_str)]


class MetricEffect(BaseModel):
    """Fixed override of one service metric during ``[start_at, end_at)``.

    ``end_at=None`` means the effect lasts until the end of the sampled window.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    service_id: ServiceId
    metric_name: EffectMetricName
    value: EffectValue
    start_at: UtcDatetime
    end_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _validate_interval(self) -> Self:
        if self.end_at is not None and self.end_at <= self.start_at:
            raise ValueError("end_at must be after start_at")

        return self

    def is_active_at(self, timestamp: datetime) -> bool:
        """Return whether the effect applies at ``timestamp`` (half-open interval)."""

        if timestamp < self.start_at:
            return False

        return self.end_at is None or timestamp < self.end_at


def _overlaps(first: MetricEffect, second: MetricEffect) -> bool:
    first_ends_before = first.end_at is not None and first.end_at <= second.start_at
    second_ends_before = second.end_at is not None and second.end_at <= first.start_at

    return not (first_ends_before or second_ends_before)


def validate_metric_effects(effects: tuple[MetricEffect, ...]) -> None:
    """Reject non-effect items and overlapping effects on the same metric.

    Overlaps are rejected rather than resolved by order, so the result never
    depends on how the effects were listed.
    """

    if not isinstance(effects, tuple):
        raise TypeError("effects must be a tuple")

    for effect in effects:
        if not isinstance(effect, MetricEffect):
            raise TypeError("Every effect must be a MetricEffect")

    for index, first in enumerate(effects):
        for second in effects[index + 1 :]:
            same_target = (first.service_id, first.metric_name) == (
                second.service_id,
                second.metric_name,
            )

            if same_target and _overlaps(first, second):
                raise OverlappingMetricEffectsError(
                    f"Overlapping effects on metric '{first.metric_name}' "
                    f"of service '{first.service_id}'"
                )


def apply_metric_effects(
    service_id: str,
    timestamp: datetime,
    metrics: Mapping[MetricName, float],
    effects: tuple[MetricEffect, ...],
) -> Mapping[MetricName, float]:
    """Return a read-only copy of ``metrics`` with the active effects applied.

    ``metrics`` is not modified. ``effects`` must already have passed
    ``validate_metric_effects``, so at most one effect is active per metric.
    """

    result = dict(metrics)

    for effect in effects:
        if effect.service_id == service_id and effect.is_active_at(timestamp):
            result[effect.metric_name] = effect.value

    return MappingProxyType(result)
