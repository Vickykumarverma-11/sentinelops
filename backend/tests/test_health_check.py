import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.health_check import HealthCheckResult

TIMESTAMP = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)


def create_health_check(**overrides):
    data = {
        "id": "INC-ABCDEF-HC-0001",
        "incident_id": "INC-ABCDEF",
        "service_id": "order-service",
        "timestamp": TIMESTAMP,
        "check_type": HealthCheckType.LIVENESS,
        "status": HealthStatus.HEALTHY,
        "response_time_ms": 12.5,
    }
    data.update(overrides)
    return HealthCheckResult(**data)


@pytest.mark.parametrize("check_type", list(HealthCheckType))
def test_valid_check_types_are_accepted(check_type):
    overrides = {"check_type": check_type}

    if check_type == HealthCheckType.DEPENDENCY:
        overrides["target_service_id"] = "database"

    result = create_health_check(**overrides)

    assert result.check_type == check_type


@pytest.mark.parametrize("status", list(HealthStatus))
def test_valid_health_statuses_are_accepted(status):
    overrides = {"status": status}

    if status == HealthStatus.UNKNOWN:
        overrides["response_time_ms"] = None

    result = create_health_check(**overrides)

    assert result.status == status


def test_dependency_check_requires_target():
    with pytest.raises(ValidationError, match="require a target_service_id"):
        create_health_check(check_type=HealthCheckType.DEPENDENCY)


def test_dependency_check_accepts_target():
    result = create_health_check(
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="database",
    )

    assert result.target_service_id == "database"


@pytest.mark.parametrize(
    "check_type",
    [HealthCheckType.LIVENESS, HealthCheckType.READINESS],
)
def test_non_dependency_checks_reject_target(check_type):
    with pytest.raises(ValidationError, match="Only dependency checks"):
        create_health_check(
            check_type=check_type,
            target_service_id="database",
        )


def test_unknown_status_requires_none_response_time():
    with pytest.raises(ValidationError, match="requires response_time_ms=None"):
        create_health_check(
            status=HealthStatus.UNKNOWN,
            response_time_ms=10.0,
        )


def test_unknown_status_accepts_none_response_time():
    result = create_health_check(
        status=HealthStatus.UNKNOWN,
        response_time_ms=None,
    )

    assert result.response_time_ms is None


@pytest.mark.parametrize("response_time", [-0.1, -1.0])
def test_negative_response_time_is_rejected(response_time):
    with pytest.raises(ValidationError):
        create_health_check(response_time_ms=response_time)


def test_zero_response_time_is_accepted():
    result = create_health_check(response_time_ms=0.0)

    assert result.response_time_ms == 0.0


def test_detail_maximum_length_is_500():
    result = create_health_check(detail="x" * 500)

    assert len(result.detail) == 500


def test_detail_over_500_characters_is_rejected():
    with pytest.raises(ValidationError):
        create_health_check(detail="x" * 501)


def test_health_check_inherits_evidence_fields():
    result = create_health_check()

    assert result.incident_id == "INC-ABCDEF"
    assert result.service_id == "order-service"
    assert result.timestamp == TIMESTAMP


def test_health_check_is_immutable():
    result = create_health_check()

    with pytest.raises(ValidationError):
        result.status = HealthStatus.UNHEALTHY


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        create_health_check(unexpected_field="not-allowed")


def test_dependency_target_id_must_be_valid_service_id():
    with pytest.raises(ValidationError):
        create_health_check(
            check_type=HealthCheckType.DEPENDENCY,
            target_service_id="INVALID_ID",
        )


# ------------------------------------------------- BUG-003 regression tests


@pytest.mark.parametrize(
    "response_time",
    [
        pytest.param(float("nan"), id="nan"),
        pytest.param(float("inf"), id="inf"),
        pytest.param(float("-inf"), id="-inf"),
    ],
)
def test_non_finite_response_time_is_rejected(response_time):
    with pytest.raises(ValidationError):
        create_health_check(response_time_ms=response_time)


@pytest.mark.parametrize(
    "response_time",
    [
        pytest.param("12.5", id="numeric-string"),
        pytest.param("inf", id="inf-string"),
        pytest.param(True, id="true"),
        pytest.param(False, id="false"),
        pytest.param(b"12.5", id="bytes"),
        pytest.param([12.5], id="list"),
    ],
)
def test_non_numeric_response_time_is_rejected(response_time):
    with pytest.raises(ValidationError):
        create_health_check(response_time_ms=response_time)


@pytest.mark.parametrize(
    ("response_time", "expected"),
    [
        pytest.param(0, 0.0, id="int-zero"),
        pytest.param(12, 12.0, id="int"),
        pytest.param(12.5, 12.5, id="float"),
        pytest.param(1e9, 1e9, id="large-float"),
    ],
)
def test_finite_numeric_response_time_is_preserved(response_time, expected):
    result = create_health_check(response_time_ms=response_time)

    assert result.response_time_ms == expected
    assert type(result.response_time_ms) is float


def test_none_response_time_is_accepted():
    assert create_health_check(response_time_ms=None).response_time_ms is None


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param(b"pool exhausted", id="bytes"),
        pytest.param(bytearray(b"pool exhausted"), id="bytearray"),
        pytest.param(123, id="int"),
        pytest.param(1.5, id="float"),
        pytest.param(True, id="bool"),
        pytest.param(["pool exhausted"], id="list"),
        pytest.param({"msg": "pool exhausted"}, id="dict"),
    ],
)
def test_non_string_detail_is_rejected(detail):
    with pytest.raises(ValidationError):
        create_health_check(detail=detail)


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param(None, id="none"),
        pytest.param("", id="empty"),
        pytest.param("connection refused: database:5432", id="text"),
        pytest.param("  unicode café ✓\n", id="verbatim-whitespace-unicode"),
    ],
)
def test_valid_detail_is_preserved(detail):
    assert create_health_check(detail=detail).detail == detail


def test_json_round_trip_preserves_health_check():
    result = create_health_check(
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="database",
        status=HealthStatus.DEGRADED,
        response_time_ms=250.75,
        detail="slow connection acquire",
    )

    restored = HealthCheckResult.model_validate_json(result.model_dump_json())

    assert restored == result
    assert restored.response_time_ms == 250.75


def test_json_serialization_never_emits_null_for_a_set_response_time():
    payload = json.loads(create_health_check(response_time_ms=0.0).model_dump_json())

    assert payload["response_time_ms"] == 0.0


@pytest.mark.parametrize(
    "token",
    ["NaN", "Infinity", "-Infinity", '"12.5"', '"inf"', "true"],
)
def test_json_rejects_invalid_response_time(token):
    raw = (
        create_health_check()
        .model_dump_json()
        .replace('"response_time_ms":12.5', f'"response_time_ms":{token}')
    )
    assert f'"response_time_ms":{token}' in raw

    with pytest.raises(ValidationError):
        HealthCheckResult.model_validate_json(raw)


@pytest.mark.parametrize("token", ["123", "true", '["x"]'])
def test_json_rejects_non_string_detail(token):
    raw = (
        create_health_check(detail="x")
        .model_dump_json()
        .replace('"detail":"x"', f'"detail":{token}')
    )
    assert f'"detail":{token}' in raw

    with pytest.raises(ValidationError):
        HealthCheckResult.model_validate_json(raw)


@pytest.mark.parametrize(
    "response_time",
    [
        pytest.param(Decimal("1.5"), id="finite"),
        pytest.param(Decimal("0"), id="zero"),
        pytest.param(Decimal("12"), id="integral"),
        pytest.param(Decimal("Infinity"), id="infinity"),
        pytest.param(Decimal("-Infinity"), id="-infinity"),
        pytest.param(Decimal("NaN"), id="nan"),
    ],
)
def test_decimal_response_time_is_rejected(response_time):
    with pytest.raises(ValidationError):
        create_health_check(response_time_ms=response_time)
