from datetime import UTC, datetime

import pytest

from sentinelops.simulation.metrics.definitions import (
    MetricDefinition,
    MetricValueType,
)
from sentinelops.simulation.metrics.models import MetricSnapshot
from sentinelops.simulation.metrics.registry import (
    DuplicateMetricError,
    MetricNotFoundError,
    MetricRegistry,
    MetricRegistrySealedError,
    MetricValueValidationError,
)


@pytest.fixture
def definition():
    """A standard database connection-utilisation metric definition."""
    return MetricDefinition(
        name="connection_utilisation",
        service_id="database",
        value_type=MetricValueType.NUMBER,
        unit="ratio",
        minimum=0,
        maximum=1,
    )


@pytest.fixture
def definition_factory():
    """Create metric definitions with custom names and service IDs."""

    def _create_definition(
        name="connection_utilisation",
        service_id="database",
    ):
        return MetricDefinition(
            name=name,
            service_id=service_id,
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )

    return _create_definition


def test_register_and_get_metric(definition):
    registry = MetricRegistry()

    metric_definition = definition
    registry.register(metric_definition)

    assert registry.get("database", "connection_utilisation") == metric_definition


def test_duplicate_metric_registration_is_rejected(definition):
    registry = MetricRegistry()
    metric_definition = definition
    registry.register(metric_definition)

    assert registry.get("database", "connection_utilisation") == metric_definition

    with pytest.raises(DuplicateMetricError):
        registry.register(metric_definition)


def test_same_metric_name_allowed_for_different_services(definition):
    registry = MetricRegistry()

    redis_definition = MetricDefinition(
        name="connection_utilisation",
        service_id="redis-cache",
        value_type=MetricValueType.NUMBER,
        unit="ratio",
        minimum=0,
        maximum=1,
    )

    metric_definition = definition
    registry.register(metric_definition)

    assert registry.get("database", "connection_utilisation") == metric_definition
    registry.register(redis_definition)

    assert len(registry) == 2


def test_unknown_metric_raises_error():
    registry = MetricRegistry()

    with pytest.raises(MetricNotFoundError):
        registry.get("database", "unknown_metric")


def test_sealed_registry_rejects_registration(definition):
    registry = MetricRegistry()
    registry.seal()

    with pytest.raises(MetricRegistrySealedError):
        registry.register(definition)


def test_registry_seal_state(definition):
    registry = MetricRegistry()

    assert registry.is_sealed is False

    metric_definition = definition
    registry.register(metric_definition)

    assert registry.get("database", "connection_utilisation") == metric_definition
    registry.seal()

    assert registry.is_sealed is True


def test_registry_length():
    registry = MetricRegistry()

    assert len(registry) == 0

    registry.register(
        MetricDefinition(
            name="query_latency_ms",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="milliseconds",
            minimum=0,
        )
    )

    assert len(registry) == 1


def test_invalid_registration_type_is_rejected():
    registry = MetricRegistry()

    with pytest.raises(TypeError):
        registry.register("not-a-definition")


def test_valid_metric_values_are_accepted():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    registry.validate(
        "database",
        {"connection_utilisation": 0.85},
    )


def test_value_above_maximum_is_rejected():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate(
            "database",
            {"connection_utilisation": 1.2},
        )


def test_value_below_minimum_is_rejected():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate(
            "database",
            {"connection_utilisation": -0.1},
        )


def test_integer_metric_rejects_float():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="pool_timeout_count",
            service_id="database",
            value_type=MetricValueType.INTEGER,
            unit="count",
            minimum=0,
        )
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate(
            "database",
            {"pool_timeout_count": 2.5},
        )


def test_integer_metric_accepts_integer():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="pool_timeout_count",
            service_id="database",
            value_type=MetricValueType.INTEGER,
            unit="count",
            minimum=0,
        )
    )

    registry.validate(
        "database",
        {"pool_timeout_count": 10},
    )


def test_boolean_is_not_accepted_as_integer():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="pool_timeout_count",
            service_id="database",
            value_type=MetricValueType.INTEGER,
            unit="count",
            minimum=0,
        )
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate(
            "database",
            {"pool_timeout_count": True},
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_values_are_rejected(value):
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="query_latency_ms",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="milliseconds",
            minimum=0,
        )
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate(
            "database",
            {"query_latency_ms": value},
        )


def test_unknown_metric_is_rejected_during_validation():
    registry = MetricRegistry()

    with pytest.raises(MetricNotFoundError):
        registry.validate(
            "database",
            {"unknown_metric": 10},
        )


def test_sealed_registry_definitions_are_read_only(definition):
    registry = MetricRegistry()
    metric_definition = definition
    registry.register(metric_definition)

    assert registry.get("database", "connection_utilisation") == metric_definition
    registry.seal()

    with pytest.raises(TypeError):
        registry._definitions[("database", "new_metric")] = metric_definition


def test_sealing_registry_twice_is_safe(definition):
    registry = MetricRegistry()
    metric_definition = definition
    registry.register(metric_definition)

    assert registry.get("database", "connection_utilisation") == metric_definition

    registry.seal()
    registry.seal()

    assert registry.is_sealed is True
    assert registry.get("database", "connection_utilisation") == metric_definition


def test_valid_metric_snapshot_is_accepted():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    snapshot = MetricSnapshot(
        id="INC-A1B2C3-MET-0001",
        incident_id="INC-A1B2C3",
        service_id="database",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={"connection_utilisation": 0.95},
    )

    registry.validate_snapshot(snapshot)


def test_snapshot_with_unknown_metric_is_rejected():
    registry = MetricRegistry()

    snapshot = MetricSnapshot(
        id="INC-A1B2C3-MET-0001",
        incident_id="INC-A1B2C3",
        service_id="database",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={"unknown_metric": 10},
    )

    with pytest.raises(MetricNotFoundError):
        registry.validate_snapshot(snapshot)


def test_snapshot_with_out_of_range_metric_is_rejected():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    snapshot = MetricSnapshot(
        id="INC-A1B2C3-MET-0001",
        incident_id="INC-A1B2C3",
        service_id="database",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={"connection_utilisation": 1.2},
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate_snapshot(snapshot)


def test_snapshot_with_wrong_metric_type_is_rejected():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="pool_timeout_count",
            service_id="database",
            value_type=MetricValueType.INTEGER,
            unit="count",
            minimum=0,
        )
    )

    snapshot = MetricSnapshot(
        id="INC-A1B2C3-MET-0001",
        incident_id="INC-A1B2C3",
        service_id="database",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={"pool_timeout_count": 2.5},
    )

    with pytest.raises(MetricValueValidationError):
        registry.validate_snapshot(snapshot)


def test_snapshot_for_wrong_service_is_rejected():
    registry = MetricRegistry()

    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    snapshot = MetricSnapshot(
        id="INC-A1B2C3-MET-0001",
        incident_id="INC-A1B2C3",
        service_id="redis-cache",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={"connection_utilisation": 0.95},
    )

    with pytest.raises(MetricNotFoundError):
        registry.validate_snapshot(snapshot)


def test_non_snapshot_input_is_rejected():
    registry = MetricRegistry()

    with pytest.raises(TypeError):
        registry.validate_snapshot({"metrics": {}})


def test_register_many_registers_all_definitions_atomically(definition_factory):
    registry = MetricRegistry()

    definitions = [
        definition_factory(name="request_rate"),
        definition_factory(name="error_rate"),
    ]

    registry.register_many(definitions)

    assert len(registry) == 2
    assert registry.get("database", "request_rate") == definitions[0]
    assert registry.get("database", "error_rate") == definitions[1]


def test_register_many_rejects_duplicate_within_batch_without_partial_registration(
    definition_factory,
):
    registry = MetricRegistry()

    definitions = [
        definition_factory(name="request_rate"),
        definition_factory(name="request_rate"),
    ]

    with pytest.raises(DuplicateMetricError):
        registry.register_many(definitions)

    assert len(registry) == 0


def test_register_many_rejects_existing_duplicate_without_partial_registration(
    definition_factory,
):
    registry = MetricRegistry()

    existing = definition_factory(name="request_rate")
    new_definition = definition_factory(name="error_rate")
    duplicate = definition_factory(name="request_rate")

    registry.register(existing)

    with pytest.raises(DuplicateMetricError):
        registry.register_many([new_definition, duplicate])

    assert len(registry) == 1
    assert registry.get("database", "request_rate") == existing


def test_register_many_rejects_invalid_definition_without_partial_registration(
    definition_factory,
):
    registry = MetricRegistry()

    valid = definition_factory(name="request_rate")

    with pytest.raises(TypeError):
        registry.register_many([valid, object()])

    assert len(registry) == 0


def test_register_many_rejects_registration_after_sealing(definition_factory):
    registry = MetricRegistry()
    registry.seal()

    with pytest.raises(MetricRegistrySealedError):
        registry.register_many([definition_factory(name="request_rate")])

    assert len(registry) == 0
    assert registry.is_sealed


def test_incomplete_metrics_are_rejected():
    registry = MetricRegistry()
    registry.register_many(
        [
            MetricDefinition(
                name="connection_utilisation",
                service_id="database",
                value_type=MetricValueType.NUMBER,
                unit="ratio",
                minimum=0,
                maximum=1,
            ),
            MetricDefinition(
                name="active_connections",
                service_id="database",
                value_type=MetricValueType.INTEGER,
                unit="connections",
                minimum=0,
            ),
        ]
    )

    with pytest.raises(
        MetricValueValidationError,
        match="Missing metrics",
    ):
        registry.validate(
            "database",
            {"connection_utilisation": 0.5},
        )


def test_empty_metrics_are_rejected_for_registered_service():
    registry = MetricRegistry()
    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    with pytest.raises(
        MetricValueValidationError,
        match="Missing metrics",
    ):
        registry.validate("database", {})


def test_definitions_for_service_returns_deterministic_order():
    registry = MetricRegistry()

    registry.register_many(
        [
            MetricDefinition(
                name="query_latency_ms",
                service_id="database",
                value_type=MetricValueType.NUMBER,
                unit="milliseconds",
                minimum=0,
            ),
            MetricDefinition(
                name="active_connections",
                service_id="database",
                value_type=MetricValueType.INTEGER,
                unit="connections",
                minimum=0,
            ),
        ]
    )

    definitions = registry.definitions_for_service("database")

    assert tuple(item.name for item in definitions) == (
        "active_connections",
        "query_latency_ms",
    )


def test_unexpected_metric_is_rejected():
    registry = MetricRegistry()
    registry.register(
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0,
            maximum=1,
        )
    )

    with pytest.raises(
        MetricValueValidationError,
        match="Unexpected metrics",
    ):
        registry.validate(
            "database",
            {
                "connection_utilisation": 0.5,
                "unknown_metric": 10,
            },
        )
