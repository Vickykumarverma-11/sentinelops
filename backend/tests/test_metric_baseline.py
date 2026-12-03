"""Tests for the healthy metric baseline (simulation/metrics/baseline.py)."""

import math
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.definitions import MetricDefinition, MetricValueType
from sentinelops.simulation.metrics.loader import load_metric_definitions
from sentinelops.simulation.metrics.registry import (
    MetricNotFoundError,
    MetricRegistry,
    MetricValueValidationError,
)

DEFINITIONS_PATH = (
    Path(__file__).parents[1] / "src/sentinelops/simulation/metrics/metric_definitions.json"
)

# Written literally from the approved baseline table, not imported from production.
APPROVED_BASELINE = {
    "order-service": {"request_rate": 120.0, "error_rate": 0.002, "p95_latency_ms": 180.0},
    "payment-service": {"payment_failure_rate": 0.001, "p95_latency_ms": 250.0},
    "inventory-service": {"request_rate": 72.0, "error_rate": 0.002},
    "database": {
        "connection_utilisation": 0.35,
        "active_connections": 35,
        "pool_timeout_count": 0,
        "query_latency_ms": 8.0,
    },
    "redis-cache": {
        "availability": 1.0,
        "hit_rate": 0.90,
        "latency_ms": 1.5,
        "fallback_request_rate": 0.0,
    },
}


@pytest.fixture
def registry() -> MetricRegistry:
    registry = MetricRegistry()
    load_metric_definitions(DEFINITIONS_PATH, registry)
    return registry


def _baseline(service_metrics: object) -> HealthyBaseline:
    return HealthyBaseline(profile="test-profile", service_metrics=service_metrics)


# --- Approved values and coverage -------------------------------------------------


def test_default_baseline_matches_approved_values():
    assert {
        service_id: dict(metrics)
        for service_id, metrics in DEFAULT_HEALTHY_BASELINE.service_metrics.items()
    } == APPROVED_BASELINE


def test_default_baseline_value_types_are_exact():
    database = DEFAULT_HEALTHY_BASELINE.metrics_for("database")

    assert type(database["active_connections"]) is int
    assert type(database["pool_timeout_count"]) is int
    assert type(database["connection_utilisation"]) is float


def test_default_baseline_covers_approved_topology(topology):
    topology_ids = {service.id for service in topology.services}

    assert set(DEFAULT_HEALTHY_BASELINE.service_metrics) == topology_ids


def test_default_baseline_covers_every_registered_metric(registry, topology):
    for service in topology.services:
        registered = {d.name for d in registry.definitions_for_service(service.id)}
        assert set(DEFAULT_HEALTHY_BASELINE.metrics_for(service.id)) == registered


def test_default_baseline_is_valid_against_registry(registry):
    DEFAULT_HEALTHY_BASELINE.validate_against(registry)


def test_default_baseline_profile_name():
    assert DEFAULT_HEALTHY_BASELINE.profile == "healthy-baseline-v1"


def test_services_are_sorted_regardless_of_input_order():
    baseline = _baseline({"b-service": {"x": 1}, "a-service": {"x": 2}})

    assert list(baseline.service_metrics) == ["a-service", "b-service"]


# --- Immutability -----------------------------------------------------------------


def test_baseline_is_frozen():
    with pytest.raises(ValidationError):
        DEFAULT_HEALTHY_BASELINE.profile = "other"  # type: ignore[misc]


def test_service_mapping_is_read_only():
    assert isinstance(DEFAULT_HEALTHY_BASELINE.service_metrics, MappingProxyType)

    with pytest.raises(TypeError):
        DEFAULT_HEALTHY_BASELINE.service_metrics["database"] = {}  # type: ignore[index]


def test_metric_mappings_are_read_only():
    for metrics in DEFAULT_HEALTHY_BASELINE.service_metrics.values():
        assert isinstance(metrics, MappingProxyType)

    with pytest.raises(TypeError):
        DEFAULT_HEALTHY_BASELINE.metrics_for("database")["active_connections"] = 100  # type: ignore[index]


def test_mutating_input_after_construction_does_not_change_baseline():
    inner = {"x": 1}
    outer = {"a-service": inner}
    baseline = _baseline(outer)

    inner["x"] = 999
    inner["y"] = 2
    outer["b-service"] = {"x": 1}

    assert dict(baseline.metrics_for("a-service")) == {"x": 1}
    assert list(baseline.service_metrics) == ["a-service"]


def test_dump_is_a_fresh_plain_copy():
    dumped = DEFAULT_HEALTHY_BASELINE.model_dump()
    dumped["service_metrics"]["database"]["active_connections"] = 100

    assert type(dumped["service_metrics"]) is dict
    assert DEFAULT_HEALTHY_BASELINE.metrics_for("database")["active_connections"] == 35


def test_json_round_trip_preserves_baseline():
    restored = HealthyBaseline.model_validate_json(DEFAULT_HEALTHY_BASELINE.model_dump_json())

    assert restored == DEFAULT_HEALTHY_BASELINE
    assert isinstance(restored.metrics_for("database"), MappingProxyType)


# --- Input validation -------------------------------------------------------------


@pytest.mark.parametrize(
    "service_metrics",
    [
        pytest.param({}, id="no-services"),
        pytest.param({"database": {}}, id="service-without-metrics"),
        pytest.param({"Database": {"x": 1}}, id="invalid-service-id"),
        pytest.param({"database": {"": 1}}, id="empty-metric-name"),
        pytest.param({"database": {"x": True}}, id="bool-value"),
        pytest.param({"database": {"x": "1.0"}}, id="string-value"),
        pytest.param({"database": {"x": Decimal("1.0")}}, id="decimal-value"),
        pytest.param({"database": {"x": math.inf}}, id="infinite-value"),
        pytest.param({"database": {"x": math.nan}}, id="nan-value"),
        pytest.param({"database": {"x": -1}}, id="negative-value"),
        pytest.param({"database": [("x", 1)]}, id="metrics-not-mapping"),
        pytest.param([("database", {"x": 1})], id="services-not-mapping"),
    ],
)
def test_invalid_service_metrics_are_rejected(service_metrics):
    with pytest.raises(ValidationError):
        _baseline(service_metrics)


@pytest.mark.parametrize("profile", ["", "Upper", "1starts-with-digit", "has space", b"bytes"])
def test_invalid_profile_is_rejected(profile):
    with pytest.raises(ValidationError):
        HealthyBaseline(profile=profile, service_metrics={"database": {"x": 1}})


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        HealthyBaseline(profile="p", service_metrics={"database": {"x": 1}}, extra=1)


def test_metrics_for_unknown_service_raises_key_error():
    with pytest.raises(KeyError):
        DEFAULT_HEALTHY_BASELINE.metrics_for("unknown-service")


# --- Registry compatibility -------------------------------------------------------


def test_validate_against_rejects_non_registry():
    with pytest.raises(TypeError):
        DEFAULT_HEALTHY_BASELINE.validate_against({})  # type: ignore[arg-type]


def test_validate_against_rejects_missing_metric(registry):
    metrics = dict(APPROVED_BASELINE)
    metrics["database"] = {k: v for k, v in metrics["database"].items() if k != "query_latency_ms"}

    with pytest.raises(MetricValueValidationError, match="Missing metrics"):
        _baseline(metrics).validate_against(registry)


def test_validate_against_rejects_unexpected_metric(registry):
    metrics = dict(APPROVED_BASELINE)
    metrics["database"] = {**metrics["database"], "unexpected": 1.0}

    with pytest.raises(MetricValueValidationError, match="Unexpected metrics"):
        _baseline(metrics).validate_against(registry)


def test_validate_against_rejects_out_of_bounds_value(registry):
    metrics = dict(APPROVED_BASELINE)
    metrics["database"] = {**metrics["database"], "connection_utilisation": 1.5}

    with pytest.raises(MetricValueValidationError, match="exceeds its maximum"):
        _baseline(metrics).validate_against(registry)


def test_validate_against_rejects_float_for_integer_metric(registry):
    metrics = dict(APPROVED_BASELINE)
    metrics["database"] = {**metrics["database"], "active_connections": 35.0}

    with pytest.raises(MetricValueValidationError, match="must be an integer"):
        _baseline(metrics).validate_against(registry)


def test_validate_against_rejects_unregistered_service(registry):
    metrics = {**APPROVED_BASELINE, "search-service": {"request_rate": 1.0}}

    with pytest.raises(MetricNotFoundError):
        _baseline(metrics).validate_against(registry)


def test_validate_against_accepts_minimal_registry():
    registry = MetricRegistry()
    registry.register(
        MetricDefinition(
            name="x",
            service_id="a-service",
            value_type=MetricValueType.INTEGER,
            unit="count",
            minimum=0,
        )
    )

    _baseline({"a-service": {"x": 3}}).validate_against(registry)
