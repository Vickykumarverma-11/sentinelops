"""Resolve a scenario's configuration against its named propagation profile.

``resolve_scenario_config`` turns a ``ScenarioDefinition`` into a complete
``ResolvedScenarioConfig``:

- every value the scenario sets is kept;
- every value it omits comes from the profile named by ``baseline_profile``;
- nothing is clamped or silently adjusted.

An invalid combination raises ``ScenarioConfigurationError``.

The result is deterministic and serializes to the same JSON for the same input.
It is intended for ``GroundTruth.resolved_config`` (DOMAIN_MODEL.md §3.2.1, §6.1).
``GroundTruth`` itself is not implemented yet. It stays hidden, simulation-side
data and is never passed to diagnostics.
"""

from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, model_validator

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.simulation.scenarios.config import (
    DISABLED_FALLBACK_PROTECTION,
    PROPAGATION_PROFILES,
    DatabaseResources,
    EdgeConfig,
    EdgeConfigs,
    FallbackProtection,
    FaultParameters,
    ProfileName,
    Resources,
    ScenarioConfigurationError,
    known_profile_name,
    require_all_edges,
)
from sentinelops.simulation.scenarios.models import (
    FaultCategory,
    ScenarioDefinition,
    validate_fault_settings,
    validate_scenario_window,
)


class ResolvedScenarioConfig(BaseModel):
    """The complete configuration a scenario run used.

    Every field has a value: all seven edges, the database resources, the
    fallback protection (disabled unless the scenario enabled it) and the
    fault, if the scenario has one, with an explicit end time.

    Direct construction is validated as strictly as resolution: the profile
    must be known, the edges must be exactly E1–E7 with the approved caller,
    callee and kind (``APPROVED_EDGE_ENDPOINTS``), the window must be valid and
    at most 6 hours long, and the fault and fallback rules apply.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: Annotated[ProfileName, AfterValidator(known_profile_name)]
    fault_category: FaultCategory
    window_start: UtcDatetime
    window_end: UtcDatetime
    edges: EdgeConfigs
    resources: Resources
    fallback_protection: FallbackProtection
    fault: FaultParameters | None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        validate_scenario_window(self.window_start, self.window_end)
        require_all_edges(self.edges)

        if self.fault is not None and self.fault.end_at is None:
            raise ValueError("a resolved fault needs an explicit end_at")

        validate_fault_settings(
            self.fault_category,
            self.window_start,
            self.window_end,
            self.fault,
            self.fallback_protection,
        )

        return self


def resolve_scenario_config(scenario: ScenarioDefinition) -> ResolvedScenarioConfig:
    """Return the complete configuration for ``scenario``.

    ``scenario`` is not modified. Raises ``TypeError`` for a non-scenario
    argument and ``ScenarioConfigurationError`` if an override cannot be applied
    to the profile, for example a cache hit ratio on a non-cache edge.
    """

    if not isinstance(scenario, ScenarioDefinition):
        raise TypeError("scenario must be a ScenarioDefinition")

    profile = PROPAGATION_PROFILES[scenario.baseline_profile]
    overrides = scenario.edges or {}

    try:
        edges = {
            edge_id: EdgeConfig.model_validate(
                {
                    **default.model_dump(),
                    **(
                        overrides[edge_id].model_dump(exclude_unset=True)
                        if edge_id in overrides
                        else {}
                    ),
                }
            )
            for edge_id, default in profile.edges.items()
        }

        resources = (
            Resources(
                database=DatabaseResources(
                    db_connections_max=scenario.resources.database.db_connections_max
                )
            )
            if scenario.resources is not None
            else profile.resources
        )

        fault = scenario.fault
        if fault is not None and fault.end_at is None:
            # Re-validated through the same model, so every category's fault
            # gets the same treatment; a redis fault resolves exactly as before.
            fault = type(fault).model_validate(
                {**fault.model_dump(), "end_at": scenario.window_end}
            )

        return ResolvedScenarioConfig(
            profile=profile.name,
            fault_category=scenario.fault_category,
            window_start=scenario.window_start,
            window_end=scenario.window_end,
            edges=edges,
            resources=resources,
            fallback_protection=scenario.fallback_protection or DISABLED_FALLBACK_PROTECTION,
            fault=fault,
        )
    except ValidationError as exc:
        raise ScenarioConfigurationError(
            f"Scenario '{scenario.scenario_id}' cannot be resolved against profile "
            f"'{profile.name}': {exc}"
        ) from exc
