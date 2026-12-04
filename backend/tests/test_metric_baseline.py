"""Tests for the healthy metric baseline (simulation/metrics/baseline.py; ADR-013 D15)."""

import math
from decimal import Decimal
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from sentinelops.domain.errors import (
    MissingApplicableMetricsError,
    UnexpectedMetricsError,
    UnknownMetricServiceError,
)
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_registry import METRIC_REGISTRY, Applicability
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline

# Written literally from the approved healthy-baseline-v2 table (DOMAIN_MODEL.md
# §5.6, ADR-013 D15), not imported from production. Designed simulation values,
# not measurements.
APPROVED_BASELINE = {
    "database": {
        "db_connections_active": 35.0,
        "db_connections_max": 100.0,
        "db_connection_wait_ms": 1.0,
        "db_connection_utilisation": 0.35,
        "db_queries_per_s": 163.2,
    },
    "inventory-service": {
        "error_rate": 0.002,
        "latency_p99_ms": 150.0,
        "cache_fallback_requests_per_s": 0.0,
    },
    "order-service": {
        "error_rate": 0.002,
        "latency_p99_ms": 450.0,
        "cache_fallback_requests_per_s": 0.0,
    },
    "payment-service": {
        "error_rate": 0.001,
        "latency_p99_ms": 400.0,
    },
}


def _baseline(service_metrics: object) -> HealthyBaseline:
    return HealthyBaseline(profile="test-profile", service_metrics=service_metrics)


def _plain(baseline: HealthyBaseline) -> dict[str, dict[str, float]]:
    return {
        service_id: {name.value: value for name, value in metrics.items()}
        for service_id, metrics in baseline.service_metrics.items()
    }


# --- Approved values and coverage -------------------------------------------------


def test_default_baseline_matches_approved_values():
    assert _plain(DEFAULT_HEALTHY_BASELINE) == APPROVED_BASELINE


def test_default_baseline_profile_name():
    assert DEFAULT_HEALTHY_BASELINE.profile == "healthy-baseline-v2"


def test_default_baseline_values_are_floats():
    for metrics in DEFAULT_HEALTHY_BASELINE.service_metrics.values():
        assert all(type(value) is float for value in metrics.values())
        assert all(type(name) is MetricName for name in metrics)


def test_default_baseline_has_no_cache_entry():
    # D16: redis-cache has no documented applicable metric.
    assert "redis-cache" not in DEFAULT_HEALTHY_BASELINE.service_metrics


def test_default_baseline_has_no_retired_metric_names():
    retired = {
        "request_rate",
        "p95_latency_ms",
        "payment_failure_rate",
        "connection_utilisation",
        "active_connections",
        "pool_timeout_count",
        "query_latency_ms",
        "availability",
        "hit_rate",
        "latency_ms",
        "fallback_request_rate",
    }

    for metrics in _plain(DEFAULT_HEALTHY_BASELINE).values():
        assert retired.isdisjoint(metrics)


def test_default_baseline_is_valid_against_approved_topology(topology):
    DEFAULT_HEALTHY_BASELINE.validate_against(topology)


def _services_with_applicable_metrics(topology) -> set[str]:
    """Derive, from the topology and METRIC_REGISTRY directly, which services report.

    Deliberately independent of evidence/validation.py: a spec applies if it is
    APPLICABLE for the service's kind and any required dependency kind exists.
    """

    reporting = set()
    for service in topology.services:
        dependency_kinds = {d.kind for d in topology.dependencies_of(service.id)}
        for spec in METRIC_REGISTRY.specs:
            if spec.applicability_for(service.kind) is not Applicability.APPLICABLE:
                continue
            if spec.requires_dependency_kind in (None, *dependency_kinds):
                reporting.add(service.id)
    return reporting


def test_default_baseline_covers_every_service_with_applicable_metrics(topology):
    expected = _services_with_applicable_metrics(topology)

    assert expected  # guard against a vacuous comparison
    assert set(DEFAULT_HEALTHY_BASELINE.service_metrics) == expected


def test_default_baseline_covers_every_topology_service_except_those_without_metrics(topology):
    topology_ids = {service.id for service in topology.services}
    without_metrics = topology_ids - _services_with_applicable_metrics(topology)

    assert set(DEFAULT_HEALTHY_BASELINE.service_metrics) == topology_ids - without_metrics
    assert without_metrics.isdisjoint(DEFAULT_HEALTHY_BASELINE.service_metrics)


def test_default_utilisation_is_consistent_with_counts():
    database = DEFAULT_HEALTHY_BASELINE.metrics_for("database")

    assert database[MetricName.DB_CONNECTION_UTILISATION] == pytest.approx(
        database[MetricName.DB_CONNECTIONS_ACTIVE] / database[MetricName.DB_CONNECTIONS_MAX],
        abs=1e-9,
    )


def test_services_are_sorted_regardless_of_input_order():
    baseline = _baseline({"b-service": {"error_rate": 0.1}, "a-service": {"error_rate": 0.2}})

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
        DEFAULT_HEALTHY_BASELINE.metrics_for("database")[MetricName.DB_QUERIES_PER_S] = 1.0  # type: ignore[index]


def test_mutating_input_after_construction_does_not_change_baseline():
    inner = {"error_rate": 0.1}
    outer = {"a-service": inner}
    baseline = _baseline(outer)

    inner["error_rate"] = 0.9
    inner["latency_p99_ms"] = 2.0
    outer["b-service"] = {"error_rate": 0.1}

    assert _plain(baseline) == {"a-service": {"error_rate": 0.1}}


def test_dump_is_a_fresh_plain_copy():
    dumped = DEFAULT_HEALTHY_BASELINE.model_dump()
    dumped["service_metrics"]["database"]["db_queries_per_s"] = 1.0

    assert type(dumped["service_metrics"]) is dict
    assert DEFAULT_HEALTHY_BASELINE.metrics_for("database")[MetricName.DB_QUERIES_PER_S] == 163.2


def test_json_round_trip_preserves_baseline():
    restored = HealthyBaseline.model_validate_json(DEFAULT_HEALTHY_BASELINE.model_dump_json())

    assert restored == DEFAULT_HEALTHY_BASELINE
    assert isinstance(restored.metrics_for("database"), MappingProxyType)


# --- Input validation (domain metric contract) ------------------------------------


@pytest.mark.parametrize(
    "service_metrics",
    [
        pytest.param({}, id="no-services"),
        pytest.param({"database": {}}, id="service-without-metrics"),
        pytest.param({"Database": {"error_rate": 0.1}}, id="invalid-service-id"),
        pytest.param({"database": {"x": 1}}, id="unknown-metric-name"),
        pytest.param({"database": {"active_connections": 35}}, id="retired-metric-name"),
        pytest.param({"database": {"error_rate": True}}, id="bool-value"),
        pytest.param({"database": {"error_rate": "1.0"}}, id="string-value"),
        pytest.param({"database": {"error_rate": Decimal("1.0")}}, id="decimal-value"),
        pytest.param({"database": {"error_rate": math.inf}}, id="infinite-value"),
        pytest.param({"database": {"error_rate": math.nan}}, id="nan-value"),
        pytest.param({"database": {"error_rate": -1}}, id="negative-value"),
        pytest.param({"database": {"db_connections_active": 3.5}}, id="fractional-count"),
        pytest.param(
            {"database": {"db_connections_active": 5, "db_connections_max": 4}},
            id="active-above-max",
        ),
        pytest.param({"database": [("error_rate", 1)]}, id="metrics-not-mapping"),
        pytest.param([("database", {"error_rate": 1})], id="services-not-mapping"),
    ],
)
def test_invalid_service_metrics_are_rejected(service_metrics):
    with pytest.raises(ValidationError):
        _baseline(service_metrics)


def test_int_values_are_stored_as_float():
    baseline = _baseline({"database": {"db_connections_max": 100}})

    assert type(baseline.metrics_for("database")[MetricName.DB_CONNECTIONS_MAX]) is float


@pytest.mark.parametrize("profile", ["", "Upper", "1starts-with-digit", "has space", b"bytes"])
def test_invalid_profile_is_rejected(profile):
    with pytest.raises(ValidationError):
        HealthyBaseline(profile=profile, service_metrics={"database": {"error_rate": 0.1}})


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        HealthyBaseline(profile="p", service_metrics={"database": {"error_rate": 0.1}}, extra=1)


def test_metrics_for_unknown_service_raises_key_error():
    with pytest.raises(KeyError):
        DEFAULT_HEALTHY_BASELINE.metrics_for("redis-cache")


# --- Topology compatibility (evidence validator, ADR-013 D10) ---------------------


def test_validate_against_rejects_non_topology():
    with pytest.raises(TypeError):
        DEFAULT_HEALTHY_BASELINE.validate_against({})  # type: ignore[arg-type]


def test_validate_against_rejects_missing_applicable_metric(topology):
    metrics = {k: dict(v) for k, v in APPROVED_BASELINE.items()}
    del metrics["database"]["db_connection_wait_ms"]

    with pytest.raises(MissingApplicableMetricsError, match="db_connection_wait_ms"):
        _baseline(metrics).validate_against(topology)


def test_validate_against_rejects_unexpected_metric(topology):
    metrics = {k: dict(v) for k, v in APPROVED_BASELINE.items()}
    metrics["payment-service"]["cache_fallback_requests_per_s"] = 0.0

    with pytest.raises(UnexpectedMetricsError, match="cache_fallback_requests_per_s"):
        _baseline(metrics).validate_against(topology)


def test_validate_against_rejects_cache_entry(topology):
    metrics = {**APPROVED_BASELINE, "redis-cache": {"cache_hit_ratio": 0.9}}

    with pytest.raises(UnexpectedMetricsError, match="redis-cache"):
        _baseline(metrics).validate_against(topology)


def test_validate_against_rejects_service_outside_topology(topology):
    # Audit L6: unknown baseline service IDs are rejected, not ignored.
    metrics = {**APPROVED_BASELINE, "search-service": {"error_rate": 0.1}}

    with pytest.raises(UnknownMetricServiceError, match="search-service") as raised:
        _baseline(metrics).validate_against(topology)

    assert raised.value.service_id == "search-service"
    assert raised.value.metric_names == ()


def test_validate_against_accepts_baseline_for_known_services_only(topology):
    _baseline({"payment-service": APPROVED_BASELINE["payment-service"]}).validate_against(topology)
