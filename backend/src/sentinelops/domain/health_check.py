"""Health-check evidence model defined in DOMAIN_MODEL.md §5.7."""

from typing import Annotated, ClassVar, Self

from pydantic import BeforeValidator, Field, Strict, StringConstraints, model_validator

from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.identifiers import ServiceId


def _require_int_or_float(value: object) -> object:
    # Same approach as log_event._require_float (BUG-002): strict float still
    # converts Decimal, so check the type before Pydantic does. Unlike that
    # helper, ints are allowed here (stored as float). bool is rejected
    # explicitly because it is an int subclass.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"expected int or float, got {type(value).__name__}")
    return value


# Strict(): lax mode would coerce "12.5" and True to float (BUG-003).
# allow_inf_nan=False: ge=0 alone lets +inf through, and model_dump_json() would
# emit it as null (DOMAIN_MODEL.md §6.5). The BeforeValidator rejects Decimal.
ResponseTimeMs = Annotated[
    float,
    Strict(),
    Field(ge=0, allow_inf_nan=False),
    BeforeValidator(_require_int_or_float),
]


class HealthCheckResult(Evidence):
    """Immutable observation of a service's health or dependency reachability."""

    check_type: HealthCheckType
    status: HealthStatus
    target_service_id: ServiceId | None = None
    response_time_ms: ResponseTimeMs | None = None
    # Strict(): lax mode would decode bytes to str (BUG-003).
    detail: Annotated[str, Strict(), StringConstraints(max_length=500)] | None = None
    EVIDENCE_TYPE: ClassVar[str] = "HC"

    @model_validator(mode="after")
    def validate_check_fields(self) -> Self:
        if self.check_type == HealthCheckType.DEPENDENCY:
            if self.target_service_id is None:
                raise ValueError("Dependency checks require a target_service_id")
        elif self.target_service_id is not None:
            raise ValueError("Only dependency checks may specify a target_service_id")

        if self.status == HealthStatus.UNKNOWN and self.response_time_ms is not None:
            raise ValueError("Unknown health status requires response_time_ms=None")

        return self
