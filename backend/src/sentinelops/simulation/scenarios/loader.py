from pathlib import Path

from pydantic import ValidationError

from sentinelops.simulation.scenarios.models import ScenarioDefinition
from sentinelops.simulation.scenarios.registry import (
    ScenarioRegistry,
    ScenarioRegistryError,
)


class ScenarioFixtureError(Exception):
    """Raised when a scenario fixture cannot be loaded."""


def load_scenarios(
    scenarios_dir: Path,
    registry: ScenarioRegistry,
) -> ScenarioRegistry:
    if not isinstance(scenarios_dir, Path):
        raise TypeError("scenarios_dir must be a Path")

    if not isinstance(registry, ScenarioRegistry):
        raise TypeError("registry must be a ScenarioRegistry")

    if not scenarios_dir.exists():
        raise ScenarioFixtureError(f"Scenario directory does not exist: {scenarios_dir}")

    if not scenarios_dir.is_dir():
        raise ScenarioFixtureError(f"Scenario path is not a directory: {scenarios_dir}")

    if registry.is_sealed:
        raise ScenarioFixtureError("Cannot load scenarios into a sealed registry")

    fixture_paths = sorted(scenarios_dir.rglob("scenario.json"))
    scenarios: list[ScenarioDefinition] = []

    for fixture_path in fixture_paths:
        try:
            raw_json = fixture_path.read_text(encoding="utf-8")
            scenario = ScenarioDefinition.model_validate_json(raw_json)
            scenarios.append(scenario)

        except (OSError, UnicodeDecodeError, ValidationError) as exc:
            raise ScenarioFixtureError(
                f"Failed to load scenario fixture '{fixture_path}': {exc}"
            ) from exc

    try:
        registry.register_many(tuple(scenarios))
    except ScenarioRegistryError as exc:
        raise ScenarioFixtureError(f"Failed to register scenario fixtures: {exc}") from exc

    return registry
