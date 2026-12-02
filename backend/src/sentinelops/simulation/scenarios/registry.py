from collections.abc import Mapping
from types import MappingProxyType

from sentinelops.simulation.scenarios.models import ScenarioDefinition


class ScenarioRegistryError(Exception):
    """Base exception for scenario registry operations."""


class DuplicateScenarioError(ScenarioRegistryError):
    """Raised when a scenario ID is already registered."""


class ScenarioNotFoundError(ScenarioRegistryError):
    """Raised when a requested scenario ID does not exist."""


class ScenarioRegistrySealedError(ScenarioRegistryError):
    """Raised when registration is attempted after registry is sealed."""


class ScenarioRegistry:
    def __init__(self) -> None:
        self._scenarios: dict[str, ScenarioDefinition] = {}
        self._sealed = False
        self._snapshot: Mapping[str, ScenarioDefinition] | None = None

    @property
    def is_sealed(self) -> bool:
        return self._sealed

    def register(self, scenario: ScenarioDefinition) -> None:
        self.register_many((scenario,))

    def register_many(self, scenarios: tuple[ScenarioDefinition, ...]) -> None:
        if self._sealed:
            raise ScenarioRegistrySealedError("Cannot register scenarios after registry is sealed")

        if not isinstance(scenarios, tuple):
            raise TypeError("scenarios must be a tuple")

        batch: dict[str, ScenarioDefinition] = {}

        # Validate the complete batch before modifying registry state.
        for scenario in scenarios:
            if not isinstance(scenario, ScenarioDefinition):
                raise TypeError("Every item must be a ScenarioDefinition")

            scenario_id = scenario.scenario_id

            if scenario_id in self._scenarios or scenario_id in batch:
                raise DuplicateScenarioError(f"Scenario already registered: {scenario_id}")

            batch[scenario_id] = scenario

        # Commit only after every item passes validation.
        self._scenarios.update(batch)

    def get(self, scenario_id: str) -> ScenarioDefinition:
        source = self._snapshot if self._sealed else self._scenarios

        assert source is not None

        try:
            return source[scenario_id]
        except KeyError:
            raise ScenarioNotFoundError(f"Scenario not found: {scenario_id}") from None

    def all(self) -> tuple[ScenarioDefinition, ...]:
        source = self._snapshot if self._sealed else self._scenarios

        assert source is not None

        return tuple(source[key] for key in sorted(source))

    def seal(self) -> None:
        if self._sealed:
            return

        self._snapshot = MappingProxyType(self._scenarios.copy())
        self._scenarios.clear()
        self._sealed = True

    def __len__(self) -> int:
        source = self._snapshot if self._sealed else self._scenarios

        assert source is not None

        return len(source)
