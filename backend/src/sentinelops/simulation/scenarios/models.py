import re
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    model_validator,
)

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import Severity
from sentinelops.domain.identifiers import ServiceId


class FaultCategory(StrEnum):
    DATABASE_CONNECTION_EXHAUSTION = "database_connection_exhaustion"
    REDIS_OUTAGE = "redis_outage"
    APPLICATION_LATENCY_REGRESSION = "application_latency_regression"
    PAYMENT_SERVICE_FAILURE = "payment_service_failure"


SCENARIO_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{2,63}$")
MAX_SCENARIO_WINDOW = timedelta(hours=6)
MAX_SEED = (2**32) - 1


def validate_scenario_id(value: str) -> str:
    if not SCENARIO_ID_PATTERN.fullmatch(value):
        raise ValueError(
            "scenario_id must start with a lowercase letter and contain "
            "3–64 lowercase letters, digits, underscores or hyphens"
        )
    return value


ScenarioId = Annotated[
    str,
    Strict(),
    StringConstraints(min_length=3, max_length=64),
    AfterValidator(validate_scenario_id),
]


class ScenarioDefinition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scenario_id: ScenarioId
    name: Annotated[str, Strict(), StringConstraints(min_length=1, max_length=100)]
    description: Annotated[str, Strict(), StringConstraints(min_length=1, max_length=500)]
    seed: Annotated[int, Strict(), Field(ge=0, le=MAX_SEED)]
    severity: Severity
    reported_service_id: ServiceId
    window_start: UtcDatetime
    window_end: UtcDatetime
    fault_category: FaultCategory

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        if self.window_start >= self.window_end:
            raise ValueError("window_start must be before window_end")

        if self.window_end - self.window_start > MAX_SCENARIO_WINDOW:
            raise ValueError("scenario window must not exceed 6 hours")

        return self
