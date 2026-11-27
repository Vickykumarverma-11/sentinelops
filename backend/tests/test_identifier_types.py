"""Standalone validation tests for the IncidentId and ServiceId Pydantic types.

These exercise the annotated types directly through TypeAdapter, independent of
any model, so a regression in the type itself is caught even if no model test
happens to hit that input.
"""

import pytest
from pydantic import TypeAdapter, ValidationError

from sentinelops.domain.identifiers import IncidentId, ServiceId, generate_incident_id

INCIDENT_ID = TypeAdapter(IncidentId)
SERVICE_ID = TypeAdapter(ServiceId)

NON_STRING_INPUTS = [
    pytest.param(123, id="int"),
    pytest.param(1.5, id="float"),
    pytest.param(True, id="bool"),
    pytest.param(None, id="none"),
    pytest.param(b"INC-ABCDEF", id="bytes-incident-shaped"),
    pytest.param(b"order-service", id="bytes-service-shaped"),
    pytest.param(["order-service"], id="list"),
    pytest.param({"id": "order-service"}, id="dict"),
]


# --------------------------------------------------------------------- IncidentId


@pytest.mark.parametrize(
    "value",
    ["INC-000000", "INC-ABCDEF", "INC-1A2B3C", generate_incident_id("scenario-a", 7)],
)
def test_incident_id_valid_values_are_accepted(value):
    assert INCIDENT_ID.validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("INC-12345", id="five-hex"),
        pytest.param("INC-1234567", id="seven-hex"),
        pytest.param("inc-ABCDEF", id="lowercase-prefix"),
        pytest.param("INC-abcdef", id="lowercase-hex"),
        pytest.param("INC-GHIJKL", id="non-hex"),
        pytest.param("INC_ABCDEF", id="underscore"),
        pytest.param("INCABCDEF", id="missing-dash"),
        pytest.param(" INC-ABCDEF", id="leading-space"),
        pytest.param("INC-ABCDEF ", id="trailing-space"),
        pytest.param("INC-ABCDEF\n", id="trailing-newline"),
        pytest.param("INC-ABCDEF-LOG-0001", id="evidence-id"),
    ],
)
def test_incident_id_invalid_format_is_rejected(value):
    with pytest.raises(ValidationError):
        INCIDENT_ID.validate_python(value)


@pytest.mark.parametrize("value", NON_STRING_INPUTS)
def test_incident_id_non_string_is_rejected(value):
    with pytest.raises(ValidationError):
        INCIDENT_ID.validate_python(value)


def test_incident_id_json_string_is_accepted():
    assert INCIDENT_ID.validate_json('"INC-ABCDEF"') == "INC-ABCDEF"


@pytest.mark.parametrize("payload", ["123", "null", '["INC-ABCDEF"]'])
def test_incident_id_json_non_string_is_rejected(payload):
    with pytest.raises(ValidationError):
        INCIDENT_ID.validate_json(payload)


# ---------------------------------------------------------------------- ServiceId


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("db", id="min-length-2"),
        pytest.param("a" * 40, id="max-length-40"),
        pytest.param("order-service", id="order-service"),
        pytest.param("payment-service", id="payment-service"),
        pytest.param("inventory-service", id="inventory-service"),
        pytest.param("database", id="database"),
        pytest.param("redis-cache", id="redis-cache"),
        pytest.param("svc2", id="with-digit"),
    ],
)
def test_service_id_valid_values_are_accepted(value):
    assert SERVICE_ID.validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("a", id="too-short-1"),
        pytest.param("a" * 41, id="too-long-41"),
        pytest.param("Order-service", id="uppercase"),
        pytest.param("order_service", id="underscore"),
        pytest.param("order.service", id="dot"),
        pytest.param("order service", id="space"),
        pytest.param("1order", id="leading-digit"),
        pytest.param("-order", id="leading-dash"),
        pytest.param("ordér", id="non-ascii"),
        pytest.param("order-service\n", id="trailing-newline"),
        pytest.param(" order-service", id="leading-space"),
    ],
)
def test_service_id_invalid_format_is_rejected(value):
    with pytest.raises(ValidationError):
        SERVICE_ID.validate_python(value)


@pytest.mark.parametrize("value", NON_STRING_INPUTS)
def test_service_id_non_string_is_rejected(value):
    with pytest.raises(ValidationError):
        SERVICE_ID.validate_python(value)


def test_service_id_json_string_is_accepted():
    assert SERVICE_ID.validate_json('"order-service"') == "order-service"


@pytest.mark.parametrize("payload", ["123", "null", '["order-service"]'])
def test_service_id_json_non_string_is_rejected(payload):
    with pytest.raises(ValidationError):
        SERVICE_ID.validate_json(payload)
