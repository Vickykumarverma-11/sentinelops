"""Tests for the Incident domain model (DOMAIN_MODEL.md §5.3)."""

import itertools
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import IncidentStatus, Severity
from sentinelops.domain.errors import DomainError, InvalidIncidentTransitionError
from sentinelops.domain.identifiers import generate_incident_id
from sentinelops.domain.incident import Incident

T0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
VALID_ID = generate_incident_id("test-scenario", 1)


def incident_kwargs(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "id": VALID_ID,
        "title": "Elevated checkout error rate",
        "severity": Severity.SEV2,
        "status": IncidentStatus.OPEN,
        "reported_service_id": "order-service",
        "detected_at": T0 + timedelta(minutes=10),
        "window_start": T0,
        "window_end": T0 + timedelta(hours=1),
    }
    kwargs.update(overrides)
    return kwargs


def make_incident(**overrides: Any) -> Incident:
    return Incident(**incident_kwargs(**overrides))


# --------------------------------------------------------------------------- valid


def test_valid_incident_is_created():
    incident = make_incident()

    assert incident.id == VALID_ID
    assert incident.title == "Elevated checkout error rate"
    assert incident.severity is Severity.SEV2
    assert incident.status is IncidentStatus.OPEN
    assert incident.reported_service_id == "order-service"
    assert incident.window_start == T0


# --------------------------------------------------------------------------- title


@pytest.mark.parametrize("title", ["x", "x" * 200])
def test_title_length_boundaries_are_accepted(title):
    assert make_incident(title=title).title == title


@pytest.mark.parametrize("title", ["", "x" * 201])
def test_invalid_title_length_is_rejected(title):
    with pytest.raises(ValidationError):
        make_incident(title=title)


def test_non_string_title_is_rejected():
    with pytest.raises(ValidationError):
        make_incident(title=123)


# ------------------------------------------------------------------- identifiers


@pytest.mark.parametrize(
    "incident_id",
    ["INC-123", "inc-F60A92", "INC-G60A92", "INC-f60a92", "INVALID-ID", "", 123],
)
def test_invalid_incident_id_is_rejected(incident_id):
    with pytest.raises(ValidationError):
        make_incident(id=incident_id)


@pytest.mark.parametrize(
    "service_id",
    ["Order-Service", "order_service", "1order", "o", "order service", "a" * 41, ""],
)
def test_invalid_reported_service_id_is_rejected(service_id):
    with pytest.raises(ValidationError):
        make_incident(reported_service_id=service_id)


@pytest.mark.parametrize("service_id", ["db", "redis-cache", "a" * 40])
def test_valid_reported_service_id_is_accepted(service_id):
    assert make_incident(reported_service_id=service_id).reported_service_id == service_id


# --------------------------------------------------------------------- datetimes


@pytest.mark.parametrize("field", ["detected_at", "window_start", "window_end"])
def test_naive_datetime_is_rejected(field):
    naive = incident_kwargs()[field].replace(tzinfo=None)
    with pytest.raises(ValidationError, match="timezone-aware"):
        make_incident(**{field: naive})


@pytest.mark.parametrize("field", ["detected_at", "window_start", "window_end"])
def test_non_utc_offset_is_rejected(field):
    ist = timezone(timedelta(hours=5, minutes=30))
    # Same instant, expressed in +05:30: still rejected, not silently converted.
    shifted = incident_kwargs()[field].astimezone(ist)
    with pytest.raises(ValidationError, match="must be UTC"):
        make_incident(**{field: shifted})


def test_zero_offset_timezone_is_normalised_to_utc():
    zero = timezone(timedelta(0))
    incident = make_incident(
        detected_at=(T0 + timedelta(minutes=10)).replace(tzinfo=zero),
        window_start=T0.replace(tzinfo=zero),
        window_end=(T0 + timedelta(hours=1)).replace(tzinfo=zero),
    )

    assert incident.window_start.tzinfo is UTC
    assert incident.detected_at.tzinfo is UTC
    assert incident.window_end.tzinfo is UTC


@pytest.mark.parametrize("value", [1767261600, "2026-01-01T10:10:00Z"])
def test_non_datetime_python_values_are_not_coerced(value):
    with pytest.raises(ValidationError):
        make_incident(detected_at=value)


def test_json_input_accepts_iso8601_utc_strings():
    payload = make_incident().model_dump_json()

    restored = Incident.model_validate_json(payload)

    assert restored == make_incident()
    assert restored.detected_at.tzinfo is UTC


def test_json_input_rejects_non_utc_offset():
    payload = make_incident().model_dump_json().replace("Z", "+05:30", 1)

    with pytest.raises(ValidationError):
        Incident.model_validate_json(payload)


# ------------------------------------------------------------------ time ordering


def test_window_start_equal_to_window_end_is_rejected():
    with pytest.raises(ValidationError, match="strictly before"):
        make_incident(window_start=T0, window_end=T0, detected_at=T0)


def test_window_start_after_window_end_is_rejected():
    with pytest.raises(ValidationError, match="strictly before"):
        make_incident(window_start=T0 + timedelta(hours=1), window_end=T0)


@pytest.mark.parametrize(
    "detected_at",
    [T0 - timedelta(microseconds=1), T0 + timedelta(hours=1, microseconds=1)],
    ids=["before_window_start", "after_window_end"],
)
def test_detected_at_outside_window_is_rejected(detected_at):
    with pytest.raises(ValidationError, match="detected_at"):
        make_incident(detected_at=detected_at)


@pytest.mark.parametrize(
    "detected_at",
    [T0, T0 + timedelta(hours=1)],
    ids=["at_window_start", "at_window_end"],
)
def test_detected_at_on_window_boundary_is_accepted(detected_at):
    assert make_incident(detected_at=detected_at).detected_at == detected_at


# ------------------------------------------------------------------ window length


def test_window_of_exactly_six_hours_is_accepted():
    incident = make_incident(window_end=T0 + timedelta(hours=6))

    assert incident.window_end - incident.window_start == timedelta(hours=6)


def test_window_exceeding_six_hours_is_rejected():
    with pytest.raises(ValidationError, match="must not exceed"):
        make_incident(window_end=T0 + timedelta(hours=6, microseconds=1))


# ---------------------------------------------------------------- field exclusion


def test_incident_has_exactly_the_approved_fields():
    assert set(Incident.model_fields) == {
        "id",
        "title",
        "severity",
        "status",
        "reported_service_id",
        "detected_at",
        "window_start",
        "window_end",
    }


@pytest.mark.parametrize(
    "hidden_field, value",
    [
        ("scenario_id", "redis-outage-01"),
        ("seed", 42),
        ("category", "redis_outage"),
        ("root_cause", "redis_outage"),
    ],
)
def test_hidden_answer_fields_are_rejected(hidden_field, value):
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        make_incident(**{hidden_field: value})


# ------------------------------------------------------------------- lifecycle

# Written out literally from the DOMAIN_MODEL.md §5.3 state diagram. Deliberately
# NOT imported from the production transition table: if that table were wrong,
# a test derived from it would still pass.
EXPECTED_ALLOWED_TRANSITIONS = {
    (IncidentStatus.OPEN, IncidentStatus.INVESTIGATING),
    (IncidentStatus.INVESTIGATING, IncidentStatus.DIAGNOSED),
    (IncidentStatus.INVESTIGATING, IncidentStatus.INCONCLUSIVE),
    (IncidentStatus.INVESTIGATING, IncidentStatus.OPEN),
    (IncidentStatus.INCONCLUSIVE, IncidentStatus.INVESTIGATING),
    (IncidentStatus.DIAGNOSED, IncidentStatus.RESOLVED),
    (IncidentStatus.INCONCLUSIVE, IncidentStatus.RESOLVED),
}

ALL_PAIRS = list(itertools.product(IncidentStatus, repeat=2))
ALLOWED_PAIRS = [pair for pair in ALL_PAIRS if pair in EXPECTED_ALLOWED_TRANSITIONS]
FORBIDDEN_PAIRS = [pair for pair in ALL_PAIRS if pair not in EXPECTED_ALLOWED_TRANSITIONS]


def _pair_id(pair: tuple[IncidentStatus, IncidentStatus]) -> str:
    return f"{pair[0].value}->{pair[1].value}"


def test_incident_status_has_exactly_the_approved_members():
    assert {s.value for s in IncidentStatus} == {
        "open",
        "investigating",
        "diagnosed",
        "inconclusive",
        "resolved",
    }


def test_failed_is_an_outcome_not_an_incident_status():
    with pytest.raises(ValueError):
        IncidentStatus("failed")


def test_transition_pairs_partition_into_7_allowed_and_18_forbidden():
    assert len(ALL_PAIRS) == 25
    assert len(ALLOWED_PAIRS) == 7
    assert len(FORBIDDEN_PAIRS) == 18


@pytest.mark.parametrize("current, requested", ALLOWED_PAIRS, ids=map(_pair_id, ALLOWED_PAIRS))
def test_permitted_transition(current, requested):
    incident = make_incident(status=current)

    moved = incident.transition_to(requested)

    assert moved.status is requested
    assert moved.model_dump(exclude={"status"}) == incident.model_dump(exclude={"status"})
    assert incident.status is current  # original untouched


@pytest.mark.parametrize("current, requested", FORBIDDEN_PAIRS, ids=map(_pair_id, FORBIDDEN_PAIRS))
def test_forbidden_transition(current, requested):
    incident = make_incident(status=current)

    with pytest.raises(InvalidIncidentTransitionError) as excinfo:
        incident.transition_to(requested)

    assert excinfo.value.current is current
    assert excinfo.value.requested is requested
    assert isinstance(excinfo.value, DomainError)
    assert incident.status is current


@pytest.mark.parametrize("value", ["investigating", "failed", None])
def test_transition_requires_incident_status_instance(value):
    with pytest.raises(TypeError):
        make_incident().transition_to(value)


def test_full_happy_path_lifecycle():
    incident = make_incident()

    final = (
        incident.transition_to(IncidentStatus.INVESTIGATING)
        .transition_to(IncidentStatus.OPEN)  # FAILED -> retry
        .transition_to(IncidentStatus.INVESTIGATING)
        .transition_to(IncidentStatus.INCONCLUSIVE)
        .transition_to(IncidentStatus.INVESTIGATING)
        .transition_to(IncidentStatus.DIAGNOSED)
        .transition_to(IncidentStatus.RESOLVED)
    )

    assert final.status is IncidentStatus.RESOLVED
    assert incident.status is IncidentStatus.OPEN


# ----------------------------------------------------------------- immutability


@pytest.mark.parametrize(
    "field, value",
    [
        ("status", IncidentStatus.RESOLVED),
        ("title", "changed"),
        ("severity", Severity.SEV1),
        ("window_end", T0 + timedelta(hours=2)),
    ],
)
def test_fields_cannot_be_reassigned(field, value):
    incident = make_incident()

    with pytest.raises(ValidationError, match="frozen"):
        setattr(incident, field, value)


def test_incident_is_hashable_and_equal_by_value():
    assert hash(make_incident()) == hash(make_incident())
    assert make_incident() == make_incident()


# ------------------------------------------------- strict text validation

NON_STRING_TITLES = [
    pytest.param(b"Elevated checkout error rate", id="bytes"),
    pytest.param(bytearray(b"Elevated checkout error rate"), id="bytearray"),
    pytest.param(123, id="int"),
    pytest.param(True, id="bool"),
    pytest.param(["Elevated checkout error rate"], id="list"),
    pytest.param({"title": "Elevated checkout error rate"}, id="dict"),
]


@pytest.mark.parametrize("title", NON_STRING_TITLES)
def test_non_string_title_type_is_rejected(title):
    with pytest.raises(ValidationError):
        make_incident(title=title)


@pytest.mark.parametrize(
    "title",
    [
        pytest.param("Elevated checkout error rate", id="normal"),
        pytest.param("Fehlerrate erhöht — café ✓ 数据库", id="unicode"),
        pytest.param("  leading and trailing  ", id="surrounding-whitespace"),
        pytest.param("   ", id="whitespace-only"),
    ],
)
def test_valid_title_is_stored_verbatim(title):
    assert make_incident(title=title).title == title


@pytest.mark.parametrize("token", ["123", "true", '["x"]', "null"])
def test_title_json_non_string_is_rejected(token):
    payload = (
        make_incident()
        .model_dump_json()
        .replace('"title":"Elevated checkout error rate"', f'"title":{token}')
    )
    assert f'"title":{token}' in payload

    with pytest.raises(ValidationError):
        Incident.model_validate_json(payload)
