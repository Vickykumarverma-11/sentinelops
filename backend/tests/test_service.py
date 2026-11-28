import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.service import Service


def test_valid_service():
    service = Service(
        id="order-service",
        display_name="Order Service",
        kind=ServiceKind.APPLICATION,
    )

    assert service.id == "order-service"
    assert service.display_name == "Order Service"
    assert service.kind == ServiceKind.APPLICATION


@pytest.mark.parametrize(
    "service_id",
    ["order-service", "payment-service", "database", "redis-cache"],
)
def test_valid_service_ids(service_id):
    service = Service(
        id=service_id,
        display_name="Test Service",
        kind=ServiceKind.APPLICATION,
    )

    assert service.id == service_id


@pytest.mark.parametrize(
    "service_id",
    ["Order-Service", "1database", "a", "database_service"],
)
def test_invalid_service_ids(service_id):
    with pytest.raises(ValidationError):
        Service(
            id=service_id,
            display_name="Test Service",
            kind=ServiceKind.APPLICATION,
        )


@pytest.mark.parametrize(
    "display_name",
    ["", "A" * 81],
)
def test_invalid_display_name(display_name):
    with pytest.raises(ValidationError):
        Service(
            id="order-service",
            display_name=display_name,
            kind=ServiceKind.APPLICATION,
        )


def test_display_name_boundaries():
    minimum = Service(
        id="order-service",
        display_name="A",
        kind=ServiceKind.APPLICATION,
    )
    maximum = Service(
        id="payment-service",
        display_name="A" * 80,
        kind=ServiceKind.APPLICATION,
    )

    assert len(minimum.display_name) == 1
    assert len(maximum.display_name) == 80


def test_invalid_service_kind():
    with pytest.raises(ValidationError):
        Service(
            id="order-service",
            display_name="Order Service",
            kind="worker",
        )


def test_service_rejects_extra_fields():
    with pytest.raises(ValidationError):
        Service(
            id="order-service",
            display_name="Order Service",
            kind=ServiceKind.APPLICATION,
            health="healthy",
        )


def test_service_is_immutable():
    service = Service(
        id="order-service",
        display_name="Order Service",
        kind=ServiceKind.APPLICATION,
    )

    with pytest.raises(ValidationError):
        service.display_name = "Modified Service"


# ------------------------------------------------- strict text validation

NON_STRING_DISPLAY_NAMES = [
    pytest.param(b"Order Service", id="bytes"),
    pytest.param(bytearray(b"Order Service"), id="bytearray"),
    pytest.param(123, id="int"),
    pytest.param(True, id="bool"),
    pytest.param(["Order Service"], id="list"),
    pytest.param({"name": "Order Service"}, id="dict"),
]


@pytest.mark.parametrize("display_name", NON_STRING_DISPLAY_NAMES)
def test_non_string_display_name_is_rejected(display_name):
    with pytest.raises(ValidationError):
        Service(
            id="order-service",
            display_name=display_name,
            kind=ServiceKind.APPLICATION,
        )


@pytest.mark.parametrize(
    "display_name",
    [
        pytest.param("Order Service", id="normal"),
        pytest.param("Servicio de Pedidos — café ✓ 数据库", id="unicode"),
        pytest.param("  Order Service  ", id="surrounding-whitespace"),
        pytest.param(" ", id="single-space"),
    ],
)
def test_valid_display_name_is_stored_verbatim(display_name):
    service = Service(
        id="order-service",
        display_name=display_name,
        kind=ServiceKind.APPLICATION,
    )

    assert service.display_name == display_name


def test_display_name_json_string_is_accepted():
    payload = '{"id": "order-service", "display_name": "Order Service", "kind": "application"}'

    assert Service.model_validate_json(payload).display_name == "Order Service"


@pytest.mark.parametrize("token", ["123", "true", '["Order Service"]', "null"])
def test_display_name_json_non_string_is_rejected(token):
    payload = f'{{"id": "order-service", "display_name": {token}, "kind": "application"}}'

    with pytest.raises(ValidationError):
        Service.model_validate_json(payload)
