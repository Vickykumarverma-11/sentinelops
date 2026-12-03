"""Validated definitions for simulated service metrics."""

import math
from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictStr,
    model_validator,
)

from sentinelops.domain.identifiers import ServiceId


def validate_metric_bound(value: object) -> int | float:
    """Reject non-numeric, boolean, and non-finite metric bounds."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("metric bounds must be integers or floats")

    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("metric bounds must be finite")

    return value


MetricBound = Annotated[
    int | float,
    BeforeValidator(validate_metric_bound),
    AfterValidator(validate_metric_bound),
]


class MetricValueType(StrEnum):
    INTEGER = "integer"
    NUMBER = "number"


class MetricDefinition(BaseModel):
    """Contract describing one allowed service metric."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: StrictStr = Field(min_length=1, max_length=100)
    service_id: ServiceId
    value_type: MetricValueType
    unit: StrictStr = Field(min_length=1, max_length=50)
    minimum: MetricBound | None = None
    maximum: MetricBound | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.minimum is not None and self.minimum < 0:
            raise ValueError("minimum cannot be negative")

        if self.maximum is not None and self.maximum < 0:
            raise ValueError("maximum cannot be negative")

        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum cannot exceed maximum")

        return self
