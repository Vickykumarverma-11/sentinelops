"""RootCause domain model and topology compatibility (DOMAIN_MODEL.md §5.4, ADR-005)."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.errors import (
    DomainError,
    IncompatibleRootCauseComponentError,
    RootCauseTopologyError,
    UnknownRootCauseComponentError,
)
from sentinelops.domain.root_cause import (
    RootCause,
    RootCauseCategory,
    validate_root_cause_component,
)
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.scenarios.models import FaultCategory

DB = RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION
REDIS = RootCauseCategory.REDIS_OUTAGE
LATENCY = RootCauseCategory.APPLICATION_LATENCY_REGRESSION
PAYMENT = RootCauseCategory.PAYMENT_SERVICE_FAILURE

# §5.4 applied to the approved five-service topology (conftest), written literally.
COMPATIBLE = {
    (DB, "database"),
    (REDIS, "redis-cache"),
    (PAYMENT, "payment-service"),
    (LATENCY, "order-service"),
    (LATENCY, "payment-service"),
    (LATENCY, "inventory-service"),
}
SERVICES = ("order-service", "payment-service", "inventory-service", "database", "redis-cache")
INCOMPATIBLE = sorted(
    (category, service)
    for category in RootCauseCategory
    for service in SERVICES
    if (category, service) not in COMPATIBLE
)


def make(category=REDIS, component_id="redis-cache"):
    return RootCause(category=category, component_id=component_id)


# --- RootCauseCategory -------------------------------------------------------------


def test_category_values_are_exactly_the_four_approved_values():
    assert [c.value for c in RootCauseCategory] == [
        "database_connection_exhaustion",
        "redis_outage",
        "application_latency_regression",
        "payment_service_failure",
    ]


def test_category_values_equal_fault_category_values():
    assert {c.value for c in RootCauseCategory} == {c.value for c in FaultCategory}
    assert [c.name for c in RootCauseCategory] == [c.name for c in FaultCategory]


def test_category_is_a_distinct_enum_from_fault_category():
    assert RootCauseCategory is not FaultCategory
    assert not issubclass(RootCauseCategory, FaultCategory)


@pytest.mark.parametrize("value", ["unknown", "abstain", "api_latency_spike", "latency_spike"])
def test_category_has_no_unknown_abstain_or_symptom_member(value):
    with pytest.raises(ValueError):
        RootCauseCategory(value)


# --- RootCause model ---------------------------------------------------------------


@pytest.mark.parametrize("category", list(RootCauseCategory))
def test_every_category_constructs(category):
    root_cause = make(category=category, component_id="order-service")

    assert root_cause.category is category
    assert root_cause.component_id == "order-service"


@pytest.mark.parametrize(
    "category",
    [
        "redis_outage",
        b"redis_outage",
        FaultCategory.REDIS_OUTAGE,
        "unknown",
        1,
        None,
    ],
    ids=repr,
)
def test_category_must_be_a_root_cause_category_member(category):
    with pytest.raises(ValidationError):
        make(category=category)


@pytest.mark.parametrize(
    "component_id",
    [
        b"redis-cache",
        "Redis-Cache",
        "redis_cache",
        "r",
        "1redis",
        "",
        "x" * 41,
        None,
        42,
    ],
    ids=repr,
)
def test_component_id_must_be_a_valid_service_id(component_id):
    with pytest.raises(ValidationError):
        make(component_id=component_id)


def test_both_fields_are_required():
    with pytest.raises(ValidationError):
        RootCause(category=REDIS)
    with pytest.raises(ValidationError):
        RootCause(component_id="redis-cache")


def test_extra_fields_are_forbidden():
    with pytest.raises(ValidationError):
        RootCause(category=REDIS, component_id="redis-cache", confidence=0.9)


@pytest.mark.parametrize("field", ["category", "component_id"])
def test_root_cause_is_frozen(field):
    root_cause = make()

    with pytest.raises(ValidationError):
        setattr(root_cause, field, "database")


def test_root_cause_is_a_hashable_value_object():
    assert make() == make()
    assert hash(make()) == hash(make())
    assert make() != make(component_id="database")
    assert len({make(), make()}) == 1


def test_json_round_trip():
    root_cause = make()
    data = root_cause.model_dump_json()

    assert data == '{"category":"redis_outage","component_id":"redis-cache"}'
    assert RootCause.model_validate_json(data) == root_cause


def test_python_dump_round_trip_keeps_the_enum():
    dumped = make().model_dump()

    assert dumped["category"] is REDIS
    assert RootCause.model_validate(dumped) == make()


def test_json_input_rejects_unknown_category():
    with pytest.raises(ValidationError):
        RootCause.model_validate_json('{"category":"unknown","component_id":"redis-cache"}')


def test_validation_and_serialization_schemas_list_the_four_categories():
    for mode in ("validation", "serialization"):
        schema = RootCause.model_json_schema(mode=mode)
        assert schema["$defs"]["RootCauseCategory"]["enum"] == [c.value for c in RootCauseCategory]
        assert schema["additionalProperties"] is False


# --- Topology compatibility --------------------------------------------------------


@pytest.mark.parametrize(("category", "component_id"), sorted(COMPATIBLE))
def test_compatible_component_is_accepted(topology, category, component_id):
    assert validate_root_cause_component(make(category, component_id), topology) is None


@pytest.mark.parametrize(("category", "component_id"), INCOMPATIBLE)
def test_incompatible_component_is_rejected(topology, category, component_id):
    with pytest.raises(IncompatibleRootCauseComponentError) as info:
        validate_root_cause_component(make(category, component_id), topology)

    assert info.value.category is category
    assert info.value.component_id == component_id


def test_matrix_covers_every_category_and_service_pair(topology):
    assert {s.id for s in topology.services} == set(SERVICES)
    assert len(COMPATIBLE) + len(INCOMPATIBLE) == 4 * 5 == 20
    assert len(INCOMPATIBLE) == 14


def test_kind_mismatch_message(topology):
    with pytest.raises(IncompatibleRootCauseComponentError) as info:
        validate_root_cause_component(make(REDIS, "database"), topology)

    assert str(info.value) == (
        "Root-cause component 'database' is not permitted for category 'redis_outage': "
        "must be a service of kind 'cache', not 'database'"
    )


def test_payment_service_mismatch_message(topology):
    with pytest.raises(IncompatibleRootCauseComponentError) as info:
        validate_root_cause_component(make(PAYMENT, "order-service"), topology)

    assert str(info.value) == (
        "Root-cause component 'order-service' is not permitted for category "
        "'payment_service_failure': must be 'payment-service'"
    )


@pytest.mark.parametrize("category", list(RootCauseCategory))
def test_unknown_component_is_rejected_for_every_category(topology, category):
    with pytest.raises(UnknownRootCauseComponentError) as info:
        validate_root_cause_component(make(category, "billing-service"), topology)

    assert str(info.value) == "Root-cause component does not exist in topology: billing-service"
    assert info.value.category is category
    assert info.value.component_id == "billing-service"


def test_unknown_component_is_reported_before_compatibility(topology):
    # "payment-service" spelled differently is unknown, not merely incompatible.
    with pytest.raises(UnknownRootCauseComponentError):
        validate_root_cause_component(make(PAYMENT, "payments-service"), topology)


def test_errors_are_domain_errors():
    assert issubclass(UnknownRootCauseComponentError, RootCauseTopologyError)
    assert issubclass(IncompatibleRootCauseComponentError, RootCauseTopologyError)
    assert issubclass(RootCauseTopologyError, DomainError)


def _topology(*services):
    return ServiceTopology(
        services=[Service(id=i, display_name=i, kind=kind) for i, kind in services],
        dependencies=[],
    )


def test_kind_rule_uses_the_topology_kind_not_the_name():
    # Any service of the permitted kind is accepted, whatever it is called.
    topology = _topology(("orders-db", ServiceKind.DATABASE), ("session-store", ServiceKind.CACHE))

    validate_root_cause_component(make(DB, "orders-db"), topology)
    validate_root_cause_component(make(REDIS, "session-store"), topology)

    with pytest.raises(IncompatibleRootCauseComponentError):
        validate_root_cause_component(make(DB, "session-store"), topology)


def test_payment_rule_requires_the_named_service_in_the_topology():
    topology = _topology(("checkout-service", ServiceKind.APPLICATION))

    with pytest.raises(IncompatibleRootCauseComponentError):
        validate_root_cause_component(make(PAYMENT, "checkout-service"), topology)

    with pytest.raises(UnknownRootCauseComponentError):
        validate_root_cause_component(make(PAYMENT, "payment-service"), topology)


@pytest.mark.parametrize(
    "root_cause",
    [
        None,
        {"category": "redis_outage", "component_id": "redis-cache"},
        ("redis_outage", "redis-cache"),
        SimpleNamespace(category=REDIS, component_id="redis-cache"),
    ],
    ids=["none", "dict", "tuple", "duck-typed"],
)
def test_root_cause_argument_type_is_checked(topology, root_cause):
    with pytest.raises(TypeError, match="root_cause must be a RootCause"):
        validate_root_cause_component(root_cause, topology)


@pytest.mark.parametrize(
    "bad_topology",
    [None, [], {"services": [], "dependencies": []}, SimpleNamespace(services=())],
    ids=["none", "list", "dict", "duck-typed"],
)
def test_topology_argument_type_is_checked(bad_topology):
    with pytest.raises(TypeError, match="topology must be a ServiceTopology"):
        validate_root_cause_component(make(), bad_topology)


def test_validation_does_not_change_its_inputs(topology):
    root_cause = make()
    before = (root_cause.model_dump_json(), topology.model_dump_json())

    validate_root_cause_component(root_cause, topology)

    assert (root_cause.model_dump_json(), topology.model_dump_json()) == before
