import json
from pathlib import Path

from pydantic import ValidationError

from sentinelops.simulation.scenarios.models import ScenarioDefinition
from sentinelops.simulation.scenarios.registry import (
    ScenarioRegistry,
    ScenarioRegistryError,
)


class ScenarioFixtureError(Exception):
    """Raised when a scenario fixture cannot be loaded."""


class DuplicateJsonKeyError(ValueError):
    """Raised when a JSON object in a scenario fixture repeats a key."""


class _Pairs(list):
    """A JSON object's key/value pairs, kept in order, duplicates included."""


def _reject_duplicate_keys(node: object, path: str = "$") -> None:
    """Fail on the first repeated key, depth first, naming its JSON path."""

    if isinstance(node, _Pairs):
        seen: set[str] = set()
        for key, value in node:
            if key in seen:
                raise DuplicateJsonKeyError(f"duplicate key '{key}' at {path}")
            seen.add(key)
            _reject_duplicate_keys(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _reject_duplicate_keys(item, f"{path}[{index}]")


def check_no_duplicate_keys(raw_json: str) -> None:
    """Reject a JSON document in which any object, at any depth, repeats a key.

    Standard JSON parsers, including Pydantic's, silently keep the last
    duplicate. A scenario file must never override a value that way.
    Malformed JSON raises ``json.JSONDecodeError``.
    """

    _reject_duplicate_keys(json.loads(raw_json, object_pairs_hook=_Pairs))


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
            check_no_duplicate_keys(raw_json)
            scenario = ScenarioDefinition.model_validate_json(raw_json)
            scenarios.append(scenario)

        except (
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            DuplicateJsonKeyError,
            ValidationError,
        ) as exc:
            raise ScenarioFixtureError(
                f"Failed to load scenario fixture '{fixture_path}': {exc}"
            ) from exc

    try:
        registry.register_many(tuple(scenarios))
    except ScenarioRegistryError as exc:
        raise ScenarioFixtureError(f"Failed to register scenario fixtures: {exc}") from exc

    return registry
