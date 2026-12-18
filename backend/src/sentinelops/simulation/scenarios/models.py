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
from sentinelops.domain.incident import TITLE_MAX_LENGTH, TITLE_MIN_LENGTH
from sentinelops.simulation.scenarios.config import (
    DEFAULT_PROPAGATION_PROFILE,
    DatabaseExhaustionFault,
    EdgeOverrides,
    FallbackProtection,
    FaultParameters,
    LatencyRegressionFault,
    PaymentFailureFault,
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


class ExpectedOutcome(StrEnum):
    """What a correct investigation of a scenario concludes (DOMAIN_MODEL.md §5.8).

    A hidden label: a scenario can never "expect" failure. Defined here, beside
    ``FaultCategory``, so scenario definitions and ``GroundTruth`` can share it
    without an import cycle.
    """

    DIAGNOSE = "diagnose"
    ABSTAIN = "abstain"


# --- Incident title leakage (S5.1) --------------------------------------------------
#
# The incident title is observable alert text (DOMAIN_MODEL.md §5.3: "It contains
# no scenario id, category or answer"). The rule is a fixed, deterministic word
# list, not a classifier: after removing the reported service ID, the title is
# lower-cased and split into words at every character that is not a letter or
# digit. It is rejected if
#
# - its words contain any fault-category value, any component- or evidence-role
#   value, or any expected-outcome value, as consecutive words
#   (``redis_outage`` → "redis outage"); or
# - any word starts with a term that names the actual category's root cause.
#
# The list is not exhaustive: a paraphrase outside it is not caught, so titles
# remain reviewed scenario content.
_ROOT_CAUSE_TERMS: dict[str, tuple[str, ...]] = {
    "redis_outage": ("redis", "cach"),
    "database_connection_exhaustion": ("database", "db", "connection", "pool", "exhaust"),
    "payment_service_failure": ("payment",),
    "application_latency_regression": ("regress", "deploy"),
}
_LABEL_PHRASES = (
    "redis_outage",
    "database_connection_exhaustion",
    "payment_service_failure",
    "application_latency_regression",
    "root_cause",
    "propagated",
    "unaffected",
    "root_cause_signal",
    "propagated_symptom",
    "background_noise",
    "misleading",
    "adversarial",
    "diagnose",
    "abstain",
)
_NON_WORD = re.compile(r"[^0-9a-z]+")


def _words(text: str) -> list[str]:
    return [word for word in _NON_WORD.split(text.lower()) if word]


def validate_incident_title(
    title: str, fault_category: "FaultCategory", reported_service_id: str
) -> None:
    """Reject a title that reveals the fault category or root cause (see the rule above)."""

    words = _words(title.lower().replace(reported_service_id.lower(), " "))
    text = f" {' '.join(words)} "

    for label in _LABEL_PHRASES:
        phrase = " ".join(_words(label))
        if f" {phrase} " in text:
            raise ValueError(f"incident_title must not contain the hidden label '{label}'")

    for term in _ROOT_CAUSE_TERMS[fault_category.value]:
        if any(word.startswith(term) for word in words):
            raise ValueError(
                f"incident_title reveals the root cause of a {fault_category.value} scenario "
                f"(a word starting with '{term}')"
            )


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


# S11 (ADR-019): the fault parameter model each category accepts.
FAULT_MODEL_BY_CATEGORY: dict[FaultCategory, type] = {
    FaultCategory.REDIS_OUTAGE: RedisOutageFault,
    FaultCategory.DATABASE_CONNECTION_EXHAUSTION: DatabaseExhaustionFault,
    FaultCategory.APPLICATION_LATENCY_REGRESSION: LatencyRegressionFault,
    FaultCategory.PAYMENT_SERVICE_FAILURE: PaymentFailureFault,
}


def validate_fault_settings(
    fault_category: FaultCategory,
    window_start: datetime,
    window_end: datetime,
    fault: FaultParameters | None,
    fallback_protection: FallbackProtection | None,
) -> None:
    """Rules shared by ``ScenarioDefinition`` and the resolved configuration.

    - Each category has its own fault parameter model
      (``FAULT_MODEL_BY_CATEGORY``; S11, ADR-019); a fault of another
      category's model is rejected. Fault parameters are optional in a
      scenario file; propagation rejects a run without them (M7 Stage 3, G4).
    - Fallback protection may be enabled only for ``redis_outage`` (ADR-004 R1).
    - The fault lies inside the scenario window: it starts in
      ``[window_start, window_end)`` and ends no later than ``window_end``.
    """

    is_redis_outage = fault_category is FaultCategory.REDIS_OUTAGE
    expected_model = FAULT_MODEL_BY_CATEGORY[fault_category]

    if fault is not None and type(fault) is not expected_model:
        raise ValueError(
            f"fault parameters of '{fault_category.value}' must be a "
            f"{expected_model.__name__}, got {type(fault).__name__}"
        )

    if not is_redis_outage and fallback_protection is not None and fallback_protection.enabled:
        raise ValueError("fallback protection applies only to redis_outage scenarios")

    if fault is None:
        return

    if not window_start <= fault.start_at < window_end:
        raise ValueError("fault start_at must be inside the scenario window")

    if fault.end_at is not None and fault.end_at > window_end:
        raise ValueError("fault end_at must not be after window_end")


class ScenarioDefinition(BaseModel):
    """A scenario file: identity, window, category, incident metadata and optional configuration.

    ``incident_title`` and ``detected_at`` (S5.1) are the observable alert
    metadata of the incident a run creates: the title follows the ``Incident``
    length rule and must not reveal the root cause (``validate_incident_title``);
    ``detected_at`` is UTC, inside the inclusive window and not before the
    fault starts. ``expected_outcome`` is hidden ground truth (§5.8) and must be
    an ``ExpectedOutcome`` member (JSON input may give its value).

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
    # S5.1: observable incident metadata and the hidden expected outcome.
    incident_title: Annotated[
        str,
        Strict(),
        StringConstraints(min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH),
    ]
    detected_at: UtcDatetime
    expected_outcome: Annotated[ExpectedOutcome, Strict()]
    baseline_profile: Annotated[ProfileName, AfterValidator(known_profile_name)] = (
        DEFAULT_PROPAGATION_PROFILE
    )
    edges: EdgeOverrides | None = None
    resources: ResourcesOverride | None = None
    fallback_protection: FallbackProtection | None = None
    fault: FaultParameters | None = None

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

    @model_validator(mode="after")
    def validate_incident_metadata(self) -> Self:
        # Runs after validate_configuration, so the fault is already known to be
        # valid. The same window rule as Incident (DOMAIN_MODEL.md §5.3), plus:
        # an incident cannot be detected before its fault starts.
        if not self.window_start <= self.detected_at <= self.window_end:
            raise ValueError("detected_at must lie within [window_start, window_end]")

        if self.fault is not None and self.detected_at < self.fault.start_at:
            raise ValueError("detected_at must not be before the fault start_at")

        validate_incident_title(self.incident_title, self.fault_category, self.reported_service_id)
        return self
