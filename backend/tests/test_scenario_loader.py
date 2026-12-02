import json
from pathlib import Path

import pytest

from sentinelops.simulation.scenarios.loader import (
    ScenarioFixtureError,
    load_scenarios,
)
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = PROJECT_ROOT / "simulation" / "scenarios"
VALID_FIXTURE = SCENARIOS_DIR / "database_connection_exhaustion" / "scenario.json"


def test_loads_valid_scenario_fixture():
    registry = load_scenarios(SCENARIOS_DIR, ScenarioRegistry())

    assert len(registry) == 1
    assert registry.get("database-connection-exhaustion-01").seed == 42


def test_loads_multiple_fixtures_in_deterministic_order(tmp_path):
    fixture_data = json.loads(VALID_FIXTURE.read_text(encoding="utf-8"))

    for directory in ("z_scenario", "a_scenario"):
        fixture_dir = tmp_path / directory
        fixture_dir.mkdir()
        data = {
            **fixture_data,
            "scenario_id": f"{directory}-01",
        }
        (fixture_dir / "scenario.json").write_text(
            json.dumps(data),
            encoding="utf-8",
        )

    registry = load_scenarios(tmp_path, ScenarioRegistry())

    assert [scenario.scenario_id for scenario in registry.all()] == [
        "a_scenario-01",
        "z_scenario-01",
    ]


def test_rejects_malformed_json(tmp_path):
    fixture = tmp_path / "scenario.json"
    fixture.write_text("{invalid json", encoding="utf-8")

    with pytest.raises(ScenarioFixtureError, match="Failed to load"):
        load_scenarios(tmp_path, ScenarioRegistry())


def test_rejects_invalid_scenario_metadata(tmp_path):
    fixture = tmp_path / "scenario.json"
    fixture.write_text(
        json.dumps({"scenario_id": "INVALID"}),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioFixtureError, match="Failed to load"):
        load_scenarios(tmp_path, ScenarioRegistry())


def test_rejects_duplicate_scenario_ids(tmp_path):
    fixture_data = json.loads(VALID_FIXTURE.read_text(encoding="utf-8"))

    for directory in ("first", "second"):
        fixture_dir = tmp_path / directory
        fixture_dir.mkdir()
        (fixture_dir / "scenario.json").write_text(
            json.dumps(fixture_data),
            encoding="utf-8",
        )

    with pytest.raises(ScenarioFixtureError, match="Failed to register"):
        load_scenarios(tmp_path, ScenarioRegistry())


def test_rejects_missing_directory(tmp_path):
    with pytest.raises(ScenarioFixtureError, match="does not exist"):
        load_scenarios(tmp_path / "missing", ScenarioRegistry())


def test_rejects_file_instead_of_directory(tmp_path):
    file_path = tmp_path / "not_a_directory"
    file_path.write_text("content", encoding="utf-8")

    with pytest.raises(ScenarioFixtureError, match="not a directory"):
        load_scenarios(file_path, ScenarioRegistry())


def test_rejects_sealed_registry():
    registry = ScenarioRegistry()
    registry.seal()

    with pytest.raises(ScenarioFixtureError, match="sealed registry"):
        load_scenarios(SCENARIOS_DIR, registry)


def test_invalid_fixture_does_not_partially_register_scenarios(tmp_path):
    fixture_data = json.loads(VALID_FIXTURE.read_text(encoding="utf-8"))

    valid_dir = tmp_path / "a_valid"
    valid_dir.mkdir()
    (valid_dir / "scenario.json").write_text(
        json.dumps(fixture_data),
        encoding="utf-8",
    )

    invalid_dir = tmp_path / "b_invalid"
    invalid_dir.mkdir()
    (invalid_dir / "scenario.json").write_text(
        "{invalid json",
        encoding="utf-8",
    )

    registry = ScenarioRegistry()

    with pytest.raises(ScenarioFixtureError):
        load_scenarios(tmp_path, registry)

    assert len(registry) == 0


def test_duplicate_fixture_does_not_partially_register_scenarios(tmp_path):
    fixture_data = json.loads(VALID_FIXTURE.read_text(encoding="utf-8"))

    for directory in ("a_first", "b_duplicate"):
        fixture_dir = tmp_path / directory
        fixture_dir.mkdir()
        (fixture_dir / "scenario.json").write_text(
            json.dumps(fixture_data),
            encoding="utf-8",
        )

    registry = ScenarioRegistry()

    with pytest.raises(ScenarioFixtureError, match="Failed to register"):
        load_scenarios(tmp_path, registry)

    assert len(registry) == 0
