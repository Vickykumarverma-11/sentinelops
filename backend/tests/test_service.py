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
    ["order-service", "payment-service", "database", "redis"],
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
