import re
from datetime import datetime, timedelta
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
from sentinelops.simulation.scenarios.config import (
    DEFAULT_PROPAGATION_PROFILE,
    EdgeOverrides,
    FallbackProtection,
    ProfileName,
    RedisOutageFault,
    ResourcesOverride,
    known_profile_name,
)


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


def validate_scenario_window(window_start: datetime, window_end: datetime) -> None:
    """The window is non-empty and at most ``MAX_SCENARIO_WINDOW`` (6 hours) long."""

    if window_start >= window_end:
        raise ValueError("window_start must be before window_end")

    if window_end - window_start > MAX_SCENARIO_WINDOW:
        raise ValueError("scenario window must not exceed 6 hours")


def validate_fault_settings(
    fault_category: FaultCategory,
    window_start: datetime,
    window_end: datetime,
    fault: RedisOutageFault | None,
    fallback_protection: FallbackProtection | None,
) -> None:
    """Rules shared by ``ScenarioDefinition`` and the resolved configuration.

    - Only ``redis_outage`` has fault parameters so far. They are optional in
      a scenario file; propagation rejects a ``redis_outage`` without them
      (M7 Stage 3, G4; ``simulation.propagation``).
    - Fallback protection may be enabled only for ``redis_outage`` (ADR-004 R1).
    - The fault lies inside the scenario window: it starts in
      ``[window_start, window_end)`` and ends no later than ``window_end``.
    """

    is_redis_outage = fault_category is FaultCategory.REDIS_OUTAGE

    if not is_redis_outage and fault is not None:
        raise ValueError(f"fault parameters are not defined for '{fault_category.value}'")

    if not is_redis_outage and fallback_protection is not None and fallback_protection.enabled:
        raise ValueError("fallback protection applies only to redis_outage scenarios")

    if fault is None:
        return

    if not window_start <= fault.start_at < window_end:
        raise ValueError("fault start_at must be inside the scenario window")

    if fault.end_at is not None and fault.end_at > window_end:
        raise ValueError("fault end_at must not be after window_end")


class ScenarioDefinition(BaseModel):
    """A scenario file: identity, window, category and optional configuration.

    Configuration fields (ADR-004 clarification 3, DOMAIN_MODEL.md §3.2.1) are
    optional; omitted values come from the named propagation profile when the
    scenario is resolved (``resolver.resolve_scenario_config``).
    """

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
    baseline_profile: Annotated[ProfileName, AfterValidator(known_profile_name)] = (
        DEFAULT_PROPAGATION_PROFILE
    )
    edges: EdgeOverrides | None = None
    resources: ResourcesOverride | None = None
    fallback_protection: FallbackProtection | None = None
    fault: RedisOutageFault | None = None

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        validate_scenario_window(self.window_start, self.window_end)
        return self

    @model_validator(mode="after")
    def validate_configuration(self) -> Self:
        if self.fallback_protection is not None and (
            self.fault_category is not FaultCategory.REDIS_OUTAGE
        ):
            # Even a disabled block is rejected: it has no meaning here.
            raise ValueError("fallback_protection applies only to redis_outage scenarios")

        if self.edges is not None and not self.edges:
            raise ValueError("edges must be omitted rather than empty")

        validate_fault_settings(
            self.fault_category,
            self.window_start,
            self.window_end,
            self.fault,
            self.fallback_protection,
        )

        return self
