import json
from pathlib import Path

import pytest

from sentinelops.simulation.scenarios.loader import (
    DuplicateJsonKeyError,
    ScenarioFixtureError,
    check_no_duplicate_keys,
    load_scenarios,
)
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = PROJECT_ROOT / "simulation" / "scenarios"
VALID_FIXTURE = SCENARIOS_DIR / "database_connection_exhaustion" / "scenario.json"


def test_loads_valid_scenario_fixture():
    registry = load_scenarios(SCENARIOS_DIR, ScenarioRegistry())

    assert len(registry) == 4  # S11: one fixture per approved category
    assert [scenario.scenario_id for scenario in registry.all()] == [
        "application-latency-regression-01",
        "database-connection-exhaustion-01",
        "payment-service-failure-01",
        "redis-outage-protected-fallback-01",
    ]
    assert registry.get("database-connection-exhaustion-01").seed == 42
    assert registry.get("redis-outage-protected-fallback-01").seed == 1042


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


# --- Duplicate JSON keys (M7 Stage 2 review correction 1) -----------------------------

CONFIGURED_FIXTURE = """{
  "scenario_id": "redis-outage-config-01",
  "name": "Redis outage",
  "description": "Configured test scenario",
  "seed": 1042,
  "severity": "sev2",
  "reported_service_id": "order-service",
  "window_start": "2026-12-03T10:00:00Z",
  "window_end": "2026-12-03T12:00:00Z",
  "fault_category": "redis_outage",
  "edges": {
    "E6": {"request_share": 0.9, "baseline_cache_hit_ratio": 0.9},
    "E7": {"timeout_ms": 50}
  },
  "resources": {"database": {"db_connections_max": 100}},
  "fallback_protection": {"enabled": true, "db_connection_utilisation_ceiling": 0.8},
  "fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.0},
  "incident_title": "Elevated response times on order-service",
  "detected_at": "2026-12-03T10:35:00Z",
  "expected_outcome": "diagnose"
}"""


def _write_fixture(directory, text):
    directory.mkdir()
    (directory / "scenario.json").write_text(text, encoding="utf-8")


def test_configured_fixture_without_duplicates_loads(tmp_path):
    _write_fixture(tmp_path / "configured", CONFIGURED_FIXTURE)

    registry = load_scenarios(tmp_path, ScenarioRegistry())

    scenario = registry.get("redis-outage-config-01")
    assert scenario.edges["E6"].request_share == 0.9
    assert scenario.fallback_protection.db_connection_utilisation_ceiling == 0.8


@pytest.mark.parametrize(
    "old,new,key,path",
    [
        pytest.param('"seed": 1042,', '"seed": 1042,\n  "seed": 7,', "seed", "$", id="top-level"),
        pytest.param(
            '"seed": 1042,',
            '"seed": 1042,\n  "seed": 1042,',
            "seed",
            "$",
            id="top-level-same-value",
        ),
        pytest.param(
            '"enabled": true,',
            '"enabled": true, "enabled": false,',
            "enabled",
            "$.fallback_protection",
            id="nested-config-key",
        ),
        pytest.param(
            '"resources": {"database": {"db_connections_max": 100}}',
            '"resources": {"database": {"db_connections_max": 100}, '
            '"database": {"db_connections_max": 50}}',
            "database",
            "$.resources",
            id="nested-config-object",
        ),
        pytest.param(
            '"E7": {"timeout_ms": 50}',
            '"E7": {"timeout_ms": 50},\n    "E6": {"request_share": 0.2}',
            "E6",
            "$.edges",
            id="duplicate-edge-id",
        ),
        pytest.param(
            '"E7": {"timeout_ms": 50}',
            '"E7": {"timeout_ms": 50, "timeout_ms": 40}',
            "timeout_ms",
            "$.edges.E7",
            id="inside-edge-override",
        ),
        pytest.param(
            '"failing_fraction": 1.0}',
            '"failing_fraction": 1.0, "start_at": "2026-12-03T10:45:00Z"}',
            "start_at",
            "$.fault",
            id="inside-fault",
        ),
    ],
)
def test_duplicate_keys_are_rejected_with_path_and_key(tmp_path, old, new, key, path):
    assert CONFIGURED_FIXTURE.count(old) == 1
    _write_fixture(tmp_path / "dup", CONFIGURED_FIXTURE.replace(old, new))
    fixture_path = tmp_path / "dup" / "scenario.json"

    with pytest.raises(ScenarioFixtureError, match="Failed to load") as info:
        load_scenarios(tmp_path, ScenarioRegistry())

    message = str(info.value)
    assert str(fixture_path) in message
    assert f"duplicate key '{key}' at {path}" in message
    assert isinstance(info.value.__cause__, DuplicateJsonKeyError)


def test_duplicate_key_fixture_does_not_partially_register_scenarios(tmp_path):
    _write_fixture(tmp_path / "a_valid", VALID_FIXTURE.read_text(encoding="utf-8"))
    _write_fixture(tmp_path / "b_configured", CONFIGURED_FIXTURE)
    _write_fixture(
        tmp_path / "c_duplicate",
        CONFIGURED_FIXTURE.replace('"seed": 1042,', '"seed": 1042,\n  "seed": 1042,').replace(
            "redis-outage-config-01", "redis-outage-config-02"
        ),
    )
    registry = ScenarioRegistry()

    with pytest.raises(ScenarioFixtureError, match="duplicate key 'seed'"):
        load_scenarios(tmp_path, registry)

    assert len(registry) == 0


def test_duplicate_check_reports_paths_inside_arrays():
    with pytest.raises(DuplicateJsonKeyError, match=r"duplicate key 'x' at \$\.items\[1\]"):
        check_no_duplicate_keys('{"items": [{"x": 1}, {"x": 1, "x": 2}]}')


def test_duplicate_check_accepts_equal_keys_in_different_objects():
    check_no_duplicate_keys('{"a": {"k": 1}, "b": {"k": 1}, "k": [{"k": 1}, {"k": 2}]}')


def test_malformed_json_is_still_a_load_error(tmp_path):
    _write_fixture(tmp_path / "bad", '{"scenario_id": ')

    with pytest.raises(ScenarioFixtureError, match="Failed to load") as info:
        load_scenarios(tmp_path, ScenarioRegistry())

    assert isinstance(info.value.__cause__, json.JSONDecodeError)
