from pathlib import Path

from sentinelops.simulation.scenarios.models import ScenarioDefinition

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCENARIO_PATH = (
    PROJECT_ROOT / "simulation" / "scenarios" / "database_connection_exhaustion" / "scenario.json"
)


def test_database_connection_exhaustion_fixture_is_valid():
    scenario = ScenarioDefinition.model_validate_json(SCENARIO_PATH.read_text(encoding="utf-8"))

    assert scenario.scenario_id == "database-connection-exhaustion-01"
    assert scenario.seed == 42
    assert scenario.fault_category.value == "database_connection_exhaustion"
