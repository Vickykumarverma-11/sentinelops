import pytest

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import Criticality, DependencyKind, ServiceKind
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology


@pytest.fixture
def services():
    return (
        Service(
            id="order-service",
            display_name="Order Service",
            kind=ServiceKind.APPLICATION,
        ),
        Service(
            id="payment-service",
            display_name="Payment Service",
            kind=ServiceKind.APPLICATION,
        ),
        Service(
            id="inventory-service",
            display_name="Inventory Service",
            kind=ServiceKind.APPLICATION,
        ),
        Service(
            id="database",
            display_name="Database",
            kind=ServiceKind.DATABASE,
        ),
        Service(
            id="redis-cache",
            display_name="Redis",
            kind=ServiceKind.CACHE,
        ),
    )


@pytest.fixture
def dependencies():
    return (
        Dependency(
            source_id="order-service",
            target_id="payment-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="order-service",
            target_id="inventory-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="order-service",
            target_id="database",
            kind=DependencyKind.DATABASE,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="payment-service",
            target_id="database",
            kind=DependencyKind.DATABASE,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="inventory-service",
            target_id="database",
            kind=DependencyKind.DATABASE,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="inventory-service",
            target_id="redis-cache",
            kind=DependencyKind.CACHE,
            criticality=Criticality.SOFT,
        ),
        Dependency(
            source_id="order-service",
            target_id="redis-cache",
            kind=DependencyKind.CACHE,
            criticality=Criticality.SOFT,
        ),
    )


@pytest.fixture
def topology(services, dependencies):
    return ServiceTopology(
        services=services,
        dependencies=dependencies,
    )
