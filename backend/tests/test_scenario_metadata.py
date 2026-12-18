"""Scenario incident metadata: incident_title, detected_at, expected_outcome (S5.1)."""

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelops.simulation.ground_truth import ComponentRole, EvidenceRole
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import (
    _LABEL_PHRASES,
    _ROOT_CAUSE_TERMS,
    ExpectedOutcome,
    FaultCategory,
    ScenarioDefinition,
    validate_incident_title,
)
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import resolve_scenario_config

SCENARIOS_DIR = Path(__file__).resolve().parents[2] / "simulation" / "scenarios"
REDIS_ID = "redis-outage-protected-fallback-01"
DB_ID = "database-connection-exhaustion-01"
START = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def data(**overrides) -> dict:
    """A JSON-shaped redis scenario (fault at 10:30) with valid metadata."""

    values = {
        "scenario_id": "redis-outage-meta-01",
        "name": "Redis outage",
        "description": "Test scenario",
        "seed": 1042,
        "severity": "sev2",
        "reported_service_id": "order-service",
        "window_start": "2026-12-03T10:00:00Z",
        "window_end": "2026-12-03T12:00:00Z",
        "fault_category": "redis_outage",
        "fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.0},
        "incident_title": "Elevated response times on order-service",
        "detected_at": "2026-12-03T10:35:00Z",
        "expected_outcome": "diagnose",
    }
    values.update(overrides)
    return {key: value for key, value in values.items() if value is not None}


def make(**overrides) -> ScenarioDefinition:
    return ScenarioDefinition.model_validate_json(json.dumps(data(**overrides)))


def db(**overrides) -> ScenarioDefinition:
    values = {
        "fault_category": "database_connection_exhaustion",
        "fault": None,
        "incident_title": "Request failures on order-service",
    }
    return make(**{**values, **overrides})


@pytest.fixture(scope="module")
def registry():
    return load_scenarios(SCENARIOS_DIR, ScenarioRegistry())


# --- Approved fixtures ---------------------------------------------------------------


def test_redis_fixture_metadata(registry):
    scenario = registry.get(REDIS_ID)

    assert scenario.incident_title == "Elevated response times on order-service"
    assert scenario.detected_at == datetime(2026, 12, 3, 10, 35, tzinfo=UTC)
    assert scenario.expected_outcome is ExpectedOutcome.DIAGNOSE
    assert scenario.fault.start_at <= scenario.detected_at


def test_database_fixture_metadata(registry):
    scenario = registry.get(DB_ID)

    assert scenario.incident_title == "Request failures on order-service"
    assert scenario.detected_at == datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
    assert scenario.expected_outcome is ExpectedOutcome.DIAGNOSE
    # S11 (ADR-019): the fixture gained its fault; the metadata above is unchanged.
    assert scenario.fault.model_dump(mode="json") == {
        "start_at": "2026-12-03T10:20:00Z",
        "end_at": None,
        "leaked_connections": 72,
    }


@pytest.mark.parametrize("scenario_id", [REDIS_ID, DB_ID])
def test_metadata_does_not_reach_the_resolved_configuration(registry, scenario_id):
    # Resolution is unchanged: the resolved config carries no incident metadata.
    resolved = resolve_scenario_config(registry.get(scenario_id))
    dumped = resolved.model_dump_json()

    for name in ("incident_title", "detected_at", "expected_outcome"):
        assert name not in type(resolved).model_fields
        assert name not in dumped


def test_json_round_trip():
    scenario = make()

    assert ScenarioDefinition.model_validate_json(scenario.model_dump_json()) == scenario
    assert json.loads(scenario.model_dump_json())["expected_outcome"] == "diagnose"


# --- Required fields -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["incident_title", "detected_at", "expected_outcome"])
def test_metadata_fields_are_required(name):
    with pytest.raises(ValidationError, match=name):
        ScenarioDefinition.model_validate_json(json.dumps({**data(), name: None}))
    payload = data()
    del payload[name]
    with pytest.raises(ValidationError, match="Field required"):
        ScenarioDefinition.model_validate_json(json.dumps(payload))


# --- detected_at ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["2026-12-03T10:35:00", "2026-12-03T16:05:00+05:30", "2026-12-03T05:35:00-05:00", "soon", 1],
)
def test_detected_at_must_be_utc(value):
    with pytest.raises(ValidationError, match="detected_at"):
        make(detected_at=value)


def test_detected_at_rejects_python_strings_and_non_utc_datetimes():
    python = {**data(), "expected_outcome": ExpectedOutcome.DIAGNOSE}
    with pytest.raises(ValidationError, match="detected_at"):
        ScenarioDefinition.model_validate(python)  # a string, in strict Python mode

    ist = timezone(timedelta(hours=5, minutes=30))
    with pytest.raises(ValidationError, match="detected_at"):
        ScenarioDefinition.model_validate(
            {**python, "detected_at": datetime(2026, 12, 3, 16, 5, tzinfo=ist)}
        )


@pytest.mark.parametrize("value", ["2026-12-03T09:59:59Z", "2026-12-03T12:00:01Z"])
def test_detected_at_must_be_inside_the_window(value):
    with pytest.raises(ValidationError, match=r"detected_at must lie within"):
        db(detected_at=value)


@pytest.mark.parametrize("value", ["2026-12-03T10:00:00Z", "2026-12-03T12:00:00Z"])
def test_window_bounds_are_inclusive(value):
    assert db(detected_at=value).detected_at.isoformat().startswith(value[:19])


def test_detected_at_must_not_precede_the_fault():
    with pytest.raises(ValidationError, match="detected_at must not be before the fault start_at"):
        make(detected_at="2026-12-03T10:29:59Z")


def test_detected_at_may_equal_the_fault_start():
    assert make(detected_at="2026-12-03T10:30:00Z").detected_at == START + timedelta(minutes=30)


def test_without_fault_parameters_only_the_window_applies():
    # A redis scenario may omit fault parameters (M7 Stage 3, G4).
    assert make(fault=None, detected_at="2026-12-03T10:05:00Z").fault is None


def test_an_invalid_fault_reports_the_fault_error_first():
    with pytest.raises(ValidationError, match="fault start_at must be inside the scenario window"):
        make(fault={"start_at": "2026-12-03T09:00:00Z", "failing_fraction": 1.0})


# --- expected_outcome ----------------------------------------------------------------


@pytest.mark.parametrize("value", ["abstain", "diagnose"])
def test_expected_outcome_values(value):
    assert make(expected_outcome=value).expected_outcome is ExpectedOutcome(value)


@pytest.mark.parametrize("value", ["DIAGNOSE", "fail", "unknown", "", 1, True, ["diagnose"]])
def test_invalid_expected_outcome_is_rejected(value):
    with pytest.raises(ValidationError, match="expected_outcome"):
        make(expected_outcome=value)


@pytest.mark.parametrize("value", ["diagnose", b"diagnose", EvidenceRole.MISLEADING])
def test_python_mode_requires_an_expected_outcome_member(value):
    payload = {
        **data(),
        "window_start": START,
        "window_end": START + timedelta(hours=2),
        "detected_at": START + timedelta(minutes=35),
        "fault": None,
        "expected_outcome": value,
    }
    with pytest.raises(ValidationError, match="expected_outcome"):
        ScenarioDefinition.model_validate(payload)


# --- incident_title ------------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "x" * 201, 5, None])
def test_title_follows_the_incident_length_and_type_rules(value):
    with pytest.raises(ValidationError, match="incident_title"):
        ScenarioDefinition.model_validate_json(json.dumps({**data(), "incident_title": value}))


def test_title_must_be_a_str_in_python_mode():
    payload = {
        **data(),
        "window_start": START,
        "window_end": START + timedelta(hours=2),
        "detected_at": START + timedelta(minutes=35),
        "fault": None,
        "expected_outcome": ExpectedOutcome.DIAGNOSE,
    }
    assert ScenarioDefinition.model_validate(payload).incident_title == payload["incident_title"]

    with pytest.raises(ValidationError, match="incident_title"):
        ScenarioDefinition.model_validate({**payload, "incident_title": b"Slow orders"})


@pytest.mark.parametrize(
    "title",
    [
        "Redis down",
        "Elevated latency: REDIS cluster",
        "Cache unavailable on order-service",
        "Caching layer errors",
        "order-service cache-miss storm",
        "redis_outage detected",
    ],
)
def test_redis_titles_that_reveal_the_cause_are_rejected(title):
    with pytest.raises(ValidationError, match="incident_title"):
        make(incident_title=title)


@pytest.mark.parametrize(
    "title",
    [
        "Database connection pool exhausted",
        "DB errors on order-service",
        "Connection timeouts",
        "Exhaustion alerts",
        "Postgres pool saturation",
    ],
)
def test_database_titles_that_reveal_the_cause_are_rejected(title):
    with pytest.raises(ValidationError, match="incident_title"):
        db(incident_title=title)


@pytest.mark.parametrize(
    "title",
    [
        "Payment service failure suspected",
        "Root cause: unknown",
        "Propagated errors",
        "Unaffected checkout",
        "Root-cause signal in logs",
        "background noise",
        "Misleading alert",
        "Adversarial traffic",
        "Diagnose slow orders",
        "abstain",
        "application latency regression",
    ],
)
def test_hidden_label_vocabulary_is_rejected_for_any_category(title):
    with pytest.raises(ValidationError, match="hidden label"):
        db(incident_title=title)


@pytest.mark.parametrize(
    "title",
    [
        "Elevated response times on order-service",
        "Request failures on order-service",
        "Slow checkout",
        "Order latency SLO burn",
    ],
)
def test_neutral_titles_are_accepted(title):
    assert make(incident_title=title).incident_title == title
    assert db(incident_title=title).incident_title == title


def test_the_reported_service_id_is_not_treated_as_leakage():
    # payment_service_failure is not leaked by naming the reported service ...
    validate_incident_title(
        "Errors on payment-service", FaultCategory.PAYMENT_SERVICE_FAILURE, "payment-service"
    )
    # ... but a separate mention of the cause still is.
    with pytest.raises(ValueError, match="payment"):
        validate_incident_title(
            "Payment errors on checkout-api",
            FaultCategory.PAYMENT_SERVICE_FAILURE,
            "checkout-api",
        )


def test_title_terms_are_category_specific():
    # "database" reveals a database fault, but is only a word in a redis scenario.
    assert make(incident_title="Database dashboard alert").incident_title


def test_leakage_lists_cover_every_label_and_category():
    assert set(_ROOT_CAUSE_TERMS) == {category.value for category in FaultCategory}
    assert set(_LABEL_PHRASES) == (
        {c.value for c in FaultCategory}
        | {r.value for r in ComponentRole}
        | {r.value for r in EvidenceRole}
        | {o.value for o in ExpectedOutcome}
    )


def test_title_validation_is_deterministic():
    errors = []
    for _ in range(3):
        try:
            validate_incident_title("Redis down", FaultCategory.REDIS_OUTAGE, "order-service")
        except ValueError as error:
            errors.append(str(error))
    assert len(errors) == 3 and len(set(errors)) == 1
