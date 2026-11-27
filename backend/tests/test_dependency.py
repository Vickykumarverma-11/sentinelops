import pytest
from pydantic import ValidationError

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import Criticality, DependencyKind


def test_valid_dependency():
    dependency = Dependency(
        source_id="order-service",
        target_id="payment-service",
        kind=DependencyKind.SYNC_RPC,
        criticality=Criticality.HARD,
    )

    assert dependency.source_id == "order-service"
    assert dependency.target_id == "payment-service"
    assert dependency.kind == DependencyKind.SYNC_RPC
    assert dependency.criticality == Criticality.HARD


def test_dependency_rejects_self_reference():
    with pytest.raises(ValidationError):
        Dependency(
            source_id="order-service",
            target_id="order-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        )


def test_dependency_rejects_invalid_service_ids():
    with pytest.raises(ValidationError):
        Dependency(
            source_id="Order-Service",
            target_id="payment-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        )


def test_dependency_rejects_invalid_kind():
    with pytest.raises(ValidationError):
        Dependency(
            source_id="order-service",
            target_id="payment-service",
            kind="http",
            criticality=Criticality.HARD,
        )


def test_dependency_rejects_invalid_criticality():
    with pytest.raises(ValidationError):
        Dependency(
            source_id="order-service",
            target_id="payment-service",
            kind=DependencyKind.SYNC_RPC,
            criticality="optional",
        )


def test_dependency_is_immutable():
    dependency = Dependency(
        source_id="order-service",
        target_id="payment-service",
        kind=DependencyKind.SYNC_RPC,
        criticality=Criticality.HARD,
    )

    with pytest.raises(ValidationError):
        dependency.target_id = "inventory-service"


def test_dependency_rejects_extra_fields():
    with pytest.raises(ValidationError):
        Dependency(
            source_id="order-service",
            target_id="payment-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
            timeout_ms=2000,
        )
