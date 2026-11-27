import pytest
from pydantic import ValidationError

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
        Service(id="database", display_name="Database", kind=ServiceKind.DATABASE),
        Service(id="redis", display_name="Redis", kind=ServiceKind.CACHE),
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
            target_id="redis",
            kind=DependencyKind.CACHE,
            criticality=Criticality.SOFT,
        ),
        Dependency(
            source_id="order-service",
            target_id="redis",
            kind=DependencyKind.CACHE,
            criticality=Criticality.SOFT,
        ),
    )


@pytest.fixture
def topology(services, dependencies):
    return ServiceTopology(services=services, dependencies=dependencies)


def test_valid_topology(topology):
    assert len(topology.services) == 5
    assert len(topology.dependencies) == 7


def test_services_and_dependencies_are_tuples(topology):
    assert isinstance(topology.services, tuple)
    assert isinstance(topology.dependencies, tuple)


def test_duplicate_service_ids_rejected(services, dependencies):
    with pytest.raises(ValidationError, match="Service IDs must be unique"):
        ServiceTopology(
            services=services + (services[0],),
            dependencies=dependencies,
        )


def test_duplicate_edges_rejected(services, dependencies):
    with pytest.raises(ValidationError, match="Duplicate dependency edge"):
        ServiceTopology(
            services=services,
            dependencies=dependencies + (dependencies[0],),
        )


def test_unknown_source_rejected(services):
    dependency = Dependency(
        source_id="unknown-service",
        target_id="database",
        kind=DependencyKind.DATABASE,
        criticality=Criticality.HARD,
    )

    with pytest.raises(ValidationError, match="Unknown dependency source"):
        ServiceTopology(services=services, dependencies=(dependency,))


def test_unknown_target_rejected(services):
    dependency = Dependency(
        source_id="order-service",
        target_id="unknown-service",
        kind=DependencyKind.SYNC_RPC,
        criticality=Criticality.HARD,
    )

    with pytest.raises(ValidationError, match="Unknown dependency target"):
        ServiceTopology(services=services, dependencies=(dependency,))


@pytest.mark.parametrize(
    ("dependency_kind", "target_kind"),
    [
        (DependencyKind.SYNC_RPC, ServiceKind.DATABASE),
        (DependencyKind.DATABASE, ServiceKind.APPLICATION),
        (DependencyKind.CACHE, ServiceKind.DATABASE),
    ],
)
def test_incompatible_dependency_target_rejected(
    services,
    dependency_kind,
    target_kind,
):
    target_id = {
        ServiceKind.APPLICATION: "order-service",
        ServiceKind.DATABASE: "database",
        ServiceKind.CACHE: "redis",
    }[target_kind]

    dependency = Dependency(
        source_id="payment-service",
        target_id=target_id,
        kind=dependency_kind,
        criticality=Criticality.HARD,
    )

    with pytest.raises(ValidationError, match="requires a"):
        ServiceTopology(services=services, dependencies=(dependency,))


def test_cycle_rejected(services):
    dependencies = (
        Dependency(
            source_id="order-service",
            target_id="payment-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="payment-service",
            target_id="order-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        ),
    )

    with pytest.raises(ValidationError, match="must be acyclic"):
        ServiceTopology(services=services, dependencies=dependencies)


def test_dependencies_of_returns_outgoing_edges(topology):
    result = topology.dependencies_of("order-service")

    assert len(result) == 4
    assert {edge.target_id for edge in result} == {
        "payment-service",
        "inventory-service",
        "database",
        "redis",
    }


def test_dependents_of_returns_incoming_edges(topology):
    result = topology.dependents_of("database")

    assert len(result) == 3
    assert {edge.source_id for edge in result} == {
        "order-service",
        "payment-service",
        "inventory-service",
    }


def test_transitive_dependents_of_database(topology):
    assert topology.transitive_dependents("database") == frozenset(
        {"order-service", "payment-service", "inventory-service"}
    )


def test_transitive_dependents_of_redis(topology):
    assert topology.transitive_dependents("redis") == frozenset(
        {"order-service", "inventory-service"}
    )


def test_transitive_dependents_of_order_service(topology):
    assert topology.transitive_dependents("order-service") == frozenset()


def test_unknown_service_in_traversal_rejected(topology):
    with pytest.raises(ValueError, match="Unknown service ID"):
        topology.dependencies_of("unknown-service")


def test_topology_is_immutable(topology):
    with pytest.raises(ValidationError):
        topology.services = ()


def test_transitive_dependents_includes_indirect_callers():
    services = (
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
        Service(id="database", display_name="Database", kind=ServiceKind.DATABASE),
    )

    dependencies = (
        Dependency(
            source_id="order-service",
            target_id="payment-service",
            kind=DependencyKind.SYNC_RPC,
            criticality=Criticality.HARD,
        ),
        Dependency(
            source_id="payment-service",
            target_id="database",
            kind=DependencyKind.DATABASE,
            criticality=Criticality.HARD,
        ),
    )

    topology = ServiceTopology(services=services, dependencies=dependencies)

    assert {edge.source_id for edge in topology.dependents_of("database")} == {"payment-service"}

    assert topology.transitive_dependents("database") == frozenset(
        {"order-service", "payment-service"}
    )


def test_transitive_dependents_returns_frozenset(topology):
    result = topology.transitive_dependents("database")

    assert isinstance(result, frozenset)


def test_approved_topology_has_exact_edge_semantics(topology):
    actual_edges = {
        (
            edge.source_id,
            edge.target_id,
            edge.kind,
            edge.criticality,
        )
        for edge in topology.dependencies
    }

    expected_edges = {
        ("order-service", "payment-service", DependencyKind.SYNC_RPC, Criticality.HARD),
        (
            "order-service",
            "inventory-service",
            DependencyKind.SYNC_RPC,
            Criticality.HARD,
        ),
        ("order-service", "database", DependencyKind.DATABASE, Criticality.HARD),
        ("payment-service", "database", DependencyKind.DATABASE, Criticality.HARD),
        ("inventory-service", "database", DependencyKind.DATABASE, Criticality.HARD),
        ("inventory-service", "redis", DependencyKind.CACHE, Criticality.SOFT),
        ("order-service", "redis", DependencyKind.CACHE, Criticality.SOFT),
    }

    assert actual_edges == expected_edges
