"""Immutable metric snapshot evidence (DOMAIN_MODEL.md §5.6; moved by ADR-013 M2)."""

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, ClassVar

from pydantic import AfterValidator, BeforeValidator, PlainSerializer

from sentinelops.domain.evidence import Evidence


def validate_metric_values(
    values: Mapping[str, int | float],
) -> Mapping[str, int | float]:
    """Validate and freeze metric names and numeric values."""

    if not isinstance(values, Mapping):
        raise ValueError("metrics must be a mapping")

    validated: dict[str, int | float] = {}

    for name, value in values.items():
        if not isinstance(name, str) or not name:
            raise ValueError("metric names must be non-empty strings")

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"metric '{name}' must be an integer or float")

        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"metric '{name}' must be finite")

        if value < 0:
            raise ValueError(f"metric '{name}' cannot be negative")

        validated[name] = value

    return MappingProxyType(validated)


MetricValues = Annotated[
    Mapping[str, int | float],
    BeforeValidator(validate_metric_values),
    AfterValidator(validate_metric_values),
    PlainSerializer(dict, return_type=dict),
]


class MetricSnapshot(Evidence):
    """Immutable collection of metric observations for one service."""

    EVIDENCE_TYPE: ClassVar[str] = "MET"

    metrics: MetricValues
