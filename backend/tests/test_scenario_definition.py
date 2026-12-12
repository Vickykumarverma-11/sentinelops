from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import Severity
from sentinelops.simulation.scenarios.models import (
    ExpectedOutcome,
    FaultCategory,
    ScenarioDefinition,
)

START = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def make_scenario(**overrides):
    data = {
        "scenario_id": "database-outage-01",
        "name": "Database connection exhaustion",
        "description": "Database connection pool is exhausted.",
        "seed": 42,
        "severity": Severity.SEV1,
        "reported_service_id": "order-service",
        "window_start": START,
        "window_end": START + timedelta(hours=2),
        "fault_category": FaultCategory.DATABASE_CONNECTION_EXHAUSTION,
        "incident_title": "Request failures on order-service",
        "detected_at": START + timedelta(minutes=30),
        "expected_outcome": ExpectedOutcome.DIAGNOSE,
    }
    data.update(overrides)
    return ScenarioDefinition(**data)


def test_valid_scenario():
    scenario = make_scenario()

    assert scenario.scenario_id == "database-outage-01"
    assert scenario.seed == 42


@pytest.mark.parametrize(
    "scenario_id",
    ["ab", "1invalid", "Invalid_ID", "invalid id", "a" * 65],
)
def test_invalid_scenario_id(scenario_id):
    with pytest.raises(ValidationError):
        make_scenario(scenario_id=scenario_id)


@pytest.mark.parametrize("seed", [-1, 2**32, True, 1.5])
def test_invalid_seed(seed):
    with pytest.raises(ValidationError):
        make_scenario(seed=seed)


def test_maximum_seed_is_valid():
    scenario = make_scenario(seed=(2**32) - 1)
    assert scenario.seed == (2**32) - 1


def test_window_must_have_positive_duration():
    with pytest.raises(ValidationError):
        make_scenario(window_end=START)


def test_window_cannot_exceed_six_hours():
    with pytest.raises(ValidationError):
        make_scenario(window_end=START + timedelta(hours=6, seconds=1))


def test_six_hour_window_is_valid():
    scenario = make_scenario(window_end=START + timedelta(hours=6))
    assert scenario.window_end - scenario.window_start == timedelta(hours=6)


def test_naive_datetime_is_rejected():
    with pytest.raises(ValidationError):
        make_scenario(window_start=datetime(2026, 12, 3, 10, 0))


def test_non_utc_datetime_is_rejected():
    from datetime import timezone

    non_utc = datetime(2026, 12, 3, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))

    with pytest.raises(ValidationError):
        make_scenario(window_start=non_utc)


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        make_scenario(root_cause="database")


def test_scenario_is_immutable():
    scenario = make_scenario()

    with pytest.raises(ValidationError):
        scenario.seed = 100
