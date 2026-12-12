from datetime import UTC, datetime, timedelta

import pytest

from sentinelops.domain.enums import Severity
from sentinelops.simulation.scenarios.models import (
    ExpectedOutcome,
    FaultCategory,
    ScenarioDefinition,
)
from sentinelops.simulation.scenarios.registry import (
    DuplicateScenarioError,
    ScenarioNotFoundError,
    ScenarioRegistry,
    ScenarioRegistrySealedError,
)


def make_scenario(scenario_id: str) -> ScenarioDefinition:
    start = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)

    return ScenarioDefinition(
        scenario_id=scenario_id,
        name=f"Scenario {scenario_id}",
        description="Test scenario",
        seed=42,
        severity=Severity.SEV1,
        reported_service_id="order-service",
        window_start=start,
        window_end=start + timedelta(hours=2),
        fault_category=FaultCategory.REDIS_OUTAGE,
        incident_title="Elevated response times on order-service",
        detected_at=start + timedelta(minutes=35),
        expected_outcome=ExpectedOutcome.DIAGNOSE,
    )


def test_register_and_retrieve_scenario():
    registry = ScenarioRegistry()
    scenario = make_scenario("redis-outage-01")

    registry.register(scenario)

    assert registry.get("redis-outage-01") == scenario
    assert len(registry) == 1


def test_duplicate_scenario_id_is_rejected():
    registry = ScenarioRegistry()

    registry.register(make_scenario("redis-outage-01"))

    with pytest.raises(DuplicateScenarioError):
        registry.register(make_scenario("redis-outage-01"))


def test_missing_scenario_raises_specific_exception():
    registry = ScenarioRegistry()

    with pytest.raises(ScenarioNotFoundError):
        registry.get("unknown-scenario")


def test_all_returns_scenarios_in_sorted_order():
    registry = ScenarioRegistry()

    scenario_b = make_scenario("scenario-b")
    scenario_a = make_scenario("scenario-a")

    registry.register(scenario_b)
    registry.register(scenario_a)

    assert registry.all() == (scenario_a, scenario_b)


def test_all_returns_tuple():
    registry = ScenarioRegistry()
    registry.register(make_scenario("scenario-a"))

    assert isinstance(registry.all(), tuple)


def test_registry_can_register_before_sealing():
    registry = ScenarioRegistry()

    registry.register(make_scenario("scenario-a"))

    assert len(registry) == 1
    assert registry.is_sealed is False


def test_sealing_prevents_registration():
    registry = ScenarioRegistry()
    registry.register(make_scenario("scenario-a"))

    registry.seal()

    assert registry.is_sealed is True

    with pytest.raises(ScenarioRegistrySealedError):
        registry.register(make_scenario("scenario-b"))


def test_sealing_does_not_prevent_reading():
    registry = ScenarioRegistry()
    scenario = make_scenario("scenario-a")
    registry.register(scenario)

    registry.seal()

    assert registry.get("scenario-a") == scenario
    assert registry.all() == (scenario,)


def test_sealing_is_idempotent():
    registry = ScenarioRegistry()

    registry.seal()
    registry.seal()

    assert registry.is_sealed is True


def test_invalid_object_cannot_be_registered():
    registry = ScenarioRegistry()

    with pytest.raises(TypeError):
        registry.register("not-a-scenario")


def test_sealed_registry_snapshot_is_read_only():
    registry = ScenarioRegistry()
    registry.register(make_scenario("scenario-a"))
    registry.seal()

    with pytest.raises(TypeError):
        registry._snapshot["scenario-b"] = make_scenario("scenario-b")


def test_sealing_preserves_registered_scenarios():
    registry = ScenarioRegistry()
    scenario = make_scenario("scenario-a")
    registry.register(scenario)

    registry.seal()

    assert registry.get("scenario-a") == scenario
    assert len(registry) == 1
    assert registry.all() == (scenario,)
