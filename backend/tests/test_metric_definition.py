import pytest
from pydantic import ValidationError

from sentinelops.simulation.metrics.definitions import (
    MetricDefinition,
    MetricValueType,
)


def test_valid_integer_metric_definition():
    definition = MetricDefinition(
        name="pool_timeout_count",
        service_id="database",
        value_type=MetricValueType.INTEGER,
        unit="count",
        minimum=0,
    )

    assert definition.value_type == MetricValueType.INTEGER


def test_valid_number_metric_definition():
    definition = MetricDefinition(
        name="connection_utilisation",
        service_id="database",
        value_type=MetricValueType.NUMBER,
        unit="ratio",
        minimum=0,
        maximum=1,
    )

    assert definition.maximum == 1


def test_empty_metric_name_is_rejected():
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="count",
        )


def test_invalid_service_id_is_rejected():
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="query_latency_ms",
            service_id="INVALID SERVICE",
            value_type=MetricValueType.NUMBER,
            unit="milliseconds",
        )


@pytest.mark.parametrize("field", ["minimum", "maximum"])
def test_negative_bounds_are_rejected(field):
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="query_latency_ms",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="milliseconds",
            **{field: -1},
        )


def test_minimum_greater_than_maximum_is_rejected():
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            minimum=0.9,
            maximum=0.5,
        )


def test_equal_minimum_and_maximum_are_allowed():
    definition = MetricDefinition(
        name="fixed_value",
        service_id="database",
        value_type=MetricValueType.NUMBER,
        unit="count",
        minimum=1,
        maximum=1,
    )

    assert definition.minimum == definition.maximum


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="query_latency_ms",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="milliseconds",
            unknown_field="unexpected",
        )


def test_metric_definition_is_immutable():
    definition = MetricDefinition(
        name="query_latency_ms",
        service_id="database",
        value_type=MetricValueType.NUMBER,
        unit="milliseconds",
    )

    with pytest.raises(ValidationError):
        definition.name = "changed_name"


@pytest.mark.parametrize(
    "field,value",
    [
        ("minimum", True),
        ("minimum", "0.5"),
        ("minimum", float("nan")),
        ("minimum", float("inf")),
        ("maximum", False),
        ("maximum", "1.0"),
        ("maximum", float("nan")),
        ("maximum", float("inf")),
    ],
)
def test_invalid_numeric_bounds_are_rejected(field, value):
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="connection_utilisation",
            service_id="database",
            value_type=MetricValueType.NUMBER,
            unit="ratio",
            **{field: value},
        )


def test_integer_bounds_are_preserved():
    definition = MetricDefinition(
        name="pool_timeout_count",
        service_id="database",
        value_type=MetricValueType.INTEGER,
        unit="count",
        minimum=0,
        maximum=100,
    )

    assert definition.minimum == 0
    assert isinstance(definition.minimum, int)


def test_unit_is_required():
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="request_rate",
            service_id="order-service",
            value_type=MetricValueType.NUMBER,
        )


def test_empty_unit_is_rejected():
    with pytest.raises(ValidationError):
        MetricDefinition(
            name="request_rate",
            service_id="order-service",
            value_type=MetricValueType.NUMBER,
            unit="",
        )


def test_unit_is_immutable():
    definition = MetricDefinition(
        name="request_rate",
        service_id="order-service",
        value_type=MetricValueType.NUMBER,
        unit="requests_per_second",
    )

    with pytest.raises(ValidationError):
        definition.unit = "count"
