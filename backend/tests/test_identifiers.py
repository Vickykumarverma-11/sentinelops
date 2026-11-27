import pytest

from sentinelops.domain.identifiers import (
    generate_incident_id,
    validate_incident_id,
)


def test_same_input_generates_same_incident_id():
    first = generate_incident_id("database_exhaustion", 42)
    second = generate_incident_id("database_exhaustion", 42)

    assert first == second


def test_different_inputs_generate_different_ids():
    first = generate_incident_id("database_exhaustion", 42)
    second = generate_incident_id("redis_outage", 42)

    assert first != second


def test_generated_id_matches_required_format():
    incident_id = generate_incident_id("database_exhaustion", 42)

    assert incident_id.startswith("INC-")
    assert len(incident_id) == 10
    assert validate_incident_id(incident_id) == incident_id


@pytest.mark.parametrize("scenario_id", ["", "   "])
def test_empty_scenario_id_is_rejected(scenario_id):
    with pytest.raises(ValueError):
        generate_incident_id(scenario_id, 42)


@pytest.mark.parametrize("seed", ["42", 42.0, True, None])
def test_invalid_seed_is_rejected(seed):
    with pytest.raises(TypeError):
        generate_incident_id("database_exhaustion", seed)


@pytest.mark.parametrize(
    "value",
    ["INC-123", "inc-F60A92", "INC-G60A92", "INVALID-ID", ""],
)
def test_invalid_incident_id_is_rejected(value):
    with pytest.raises(ValueError):
        validate_incident_id(value)
