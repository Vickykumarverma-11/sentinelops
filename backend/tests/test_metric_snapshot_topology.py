"""Topology-aware metric validation (evidence/validation.py; ADR-013 D5, D7, D10, D17).

The expected applicable sets are written literally from the ADR-013 table for
the approved E1–E7 topology, not derived from production code.
"""

from datetime import UTC, datetime

import pytest

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import Criticality, DependencyKind, ServiceKind
from sentinelops.domain.errors import (
    DomainError,
    MetricApplicabilityError,
    MissingApplicableMetricsError,
    UnexpectedMetricsError,
    UnknownMetricServiceError,
)
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.validation import (
    applicable_metric_names,
    validate_metric_names_for_service,
    validate_metric_snapshot_topology,
)

TIMESTAMP = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)

M = MetricName

EXPECTED_APPLICABLE = {
    "order-service": (M.ERROR_RATE, M.LATENCY_P99_MS, M.CACHE_FALLBACK_REQUESTS_PER_S),
    "payment-service": (M.ERROR_RATE, M.LATENCY_P99_MS),
    "inventory-service": (M.ERROR_RATE, M.LATENCY_P99_MS, M.CACHE_FALLBACK_REQUESTS_PER_S),
    "database": (
        M.DB_CONNECTIONS_ACTIVE,
        M.DB_CONNECTIONS_MAX,
        M.DB_CONNECTION_WAIT_MS,
        M.DB_CONNECTION_UTILISATION,
        M.DB_QUERIES_PER_S,
    ),
    "redis-cache": (),
}

VALID_VALUES = {
    "order-service": {
        "error_rate": 0.002,
        "latency_p99_ms": 450.0,
        "cache_fallback_requests_per_s": 0.0,
    },
    "payment-service": {"error_rate": 0.001, "latency_p99_ms": 400.0},
    "inventory-service": {
        "error_rate": 0.002,
        "latency_p99_ms": 150.0,
        "cache_fallback_requests_per_s": 0.0,
    },
    "database": {
        "db_connections_active": 35,
        "db_connections_max": 100,
        "db_connection_utilisation": 0.35,
        "db_connection_wait_ms": 1.0,
        "db_queries_per_s": 163.2,
    },
}


def _snapshot(service_id: str, values: dict[str, float]) -> MetricSnapshot:
    return MetricSnapshot(
        id="INC-ABC123-MET-0001",
        incident_id="INC-ABC123",
        service_id=service_id,
        timestamp=TIMESTAMP,
        values=values,
    )


def _app(service_id: str) -> Service:
    return Service(id=service_id, display_name=service_id, kind=ServiceKind.APPLICATION)


# --- Applicable sets --------------------------------------------------------------


@pytest.mark.parametrize("service_id", list(EXPECTED_APPLICABLE))
def test_applicable_metrics_match_approved_table(service_id, topology):
    assert applicable_metric_names(service_id, topology) == EXPECTED_APPLICABLE[service_id]


def test_payment_service_does_not_report_fallback_metric(topology):
    # D5: payment-service has no cache dependency.
    assert M.CACHE_FALLBACK_REQUESTS_PER_S not in applicable_metric_names(
        "payment-service", topology
    )


def test_cache_service_has_no_applicable_metric(topology):
    # Every cache cell is TBD or "no" (D16).
    assert applicable_metric_names("redis-cache", topology) == ()


def test_fallback_rule_follows_topology_not_service_id():
    # D5 is kind + dependency condition, never a list of IDs.
    cache = Service(id="cache-a", display_name="Cache", kind=ServiceKind.CACHE)
    topology = ServiceTopology(
        services=(_app("payment-service"), _app("order-service"), cache),
        dependencies=(
            Dependency(
                source_id="payment-service",
                target_id="cache-a",
                kind=DependencyKind.CACHE,
                criticality=Criticality.SOFT,
            ),
        ),
    )

    assert M.CACHE_FALLBACK_REQUESTS_PER_S in applicable_metric_names("payment-service", topology)
    assert M.CACHE_FALLBACK_REQUESTS_PER_S not in applicable_metric_names("order-service", topology)


def test_dependent_on_cache_does_not_count_only_outgoing_edges():
    # A service that *is depended on* by a cache-using caller gets no fallback metric.
    cache = Service(id="cache-a", display_name="Cache", kind=ServiceKind.CACHE)
    topology = ServiceTopology(
        services=(_app("caller-a"), _app("callee-a"), cache),
        dependencies=(
            Dependency(
                source_id="caller-a",
                target_id="callee-a",
                kind=DependencyKind.SYNC_RPC,
                criticality=Criticality.HARD,
            ),
            Dependency(
                source_id="caller-a",
                target_id="cache-a",
                kind=DependencyKind.CACHE,
                criticality=Criticality.SOFT,
            ),
        ),
    )

    assert applicable_metric_names("callee-a", topology) == (M.ERROR_RATE, M.LATENCY_P99_MS)


def test_applicable_names_are_in_declaration_order(topology):
    for service_id in EXPECTED_APPLICABLE:
        names = applicable_metric_names(service_id, topology)
        assert list(names) == sorted(names, key=list(MetricName).index)


def test_unknown_service_is_rejected(topology):
    with pytest.raises(UnknownMetricServiceError, match="search-service") as raised:
        applicable_metric_names("search-service", topology)

    assert raised.value.service_id == "search-service"
    assert raised.value.metric_names == ()


@pytest.mark.parametrize("service_id", [None, 1, b"database", ("database",)])
def test_non_string_service_id_is_rejected(service_id, topology):
    with pytest.raises(TypeError, match="service_id must be a str"):
        applicable_metric_names(service_id, topology)

    with pytest.raises(TypeError, match="service_id must be a str"):
        validate_metric_names_for_service(service_id, ["error_rate"], topology)


@pytest.mark.parametrize("topology_value", [None, {}, "topology"])
def test_non_topology_is_rejected(topology_value):
    with pytest.raises(TypeError):
        applicable_metric_names("database", topology_value)


# --- Valid snapshots --------------------------------------------------------------


@pytest.mark.parametrize("service_id", list(VALID_VALUES))
def test_complete_snapshot_is_accepted(service_id, topology):
    validate_metric_snapshot_topology(_snapshot(service_id, VALID_VALUES[service_id]), topology)


# --- D10: missing and unexpected metrics ------------------------------------------


@pytest.mark.parametrize(
    "service_id,missing",
    [
        ("order-service", "cache_fallback_requests_per_s"),
        ("order-service", "latency_p99_ms"),
        ("payment-service", "error_rate"),
        ("inventory-service", "cache_fallback_requests_per_s"),
        ("database", "db_connection_wait_ms"),
        ("database", "db_queries_per_s"),
    ],
)
def test_missing_applicable_metric_is_rejected(service_id, missing, topology):
    values = {k: v for k, v in VALID_VALUES[service_id].items() if k != missing}

    with pytest.raises(MissingApplicableMetricsError, match=missing) as raised:
        validate_metric_snapshot_topology(_snapshot(service_id, values), topology)

    assert raised.value.service_id == service_id
    assert raised.value.metric_names == (missing,)


@pytest.mark.parametrize(
    "service_id,extra,value",
    [
        # Documented "no" cells.
        ("order-service", "db_queries_per_s", 1.0),
        ("database", "cache_fallback_requests_per_s", 0.0),
        # D5: payment-service has no cache dependency.
        ("payment-service", "cache_fallback_requests_per_s", 0.0),
        # TBD cells are undocumented, so unexpected (D10).
        ("order-service", "request_rate_rps", 120.0),
        ("order-service", "latency_p50_ms", 100.0),
        ("database", "error_rate", 0.0),
        ("database", "latency_p99_ms", 20.0),
        ("inventory-service", "cache_hit_ratio", 0.9),
        ("order-service", "cache_connection_errors_per_s", 0.0),
    ],
)
def test_unexpected_metric_is_rejected(service_id, extra, value, topology):
    values = {**VALID_VALUES[service_id], extra: value}

    with pytest.raises(UnexpectedMetricsError, match=extra) as raised:
        validate_metric_snapshot_topology(_snapshot(service_id, values), topology)

    assert raised.value.metric_names == (extra,)


@pytest.mark.parametrize(
    "values",
    [
        {"cache_hit_ratio": 0.9},
        {"cache_connection_errors_per_s": 0.0},
        {"request_rate_rps": 1000.0},
        {"latency_p99_ms": 2.0},
    ],
)
def test_any_cache_snapshot_is_rejected(values, topology):
    with pytest.raises(UnexpectedMetricsError, match="redis-cache"):
        validate_metric_snapshot_topology(_snapshot("redis-cache", values), topology)


def test_unexpected_is_reported_before_missing(topology):
    values = {"error_rate": 0.001, "request_rate_rps": 10.0}

    with pytest.raises(UnexpectedMetricsError):
        validate_metric_snapshot_topology(_snapshot("payment-service", values), topology)


def test_all_missing_names_are_reported_in_declaration_order(topology):
    with pytest.raises(MissingApplicableMetricsError) as raised:
        validate_metric_snapshot_topology(
            _snapshot("database", {"db_queries_per_s": 1.0}), topology
        )

    assert raised.value.metric_names == (
        "db_connections_active",
        "db_connections_max",
        "db_connection_wait_ms",
        "db_connection_utilisation",
    )


def test_snapshot_for_unknown_service_is_rejected(topology):
    with pytest.raises(UnknownMetricServiceError):
        validate_metric_snapshot_topology(
            _snapshot("search-service", {"error_rate": 0.0}), topology
        )


def test_non_snapshot_is_rejected(topology):
    with pytest.raises(TypeError):
        validate_metric_snapshot_topology({"values": {}}, topology)


# --- validate_metric_names_for_service --------------------------------------------


def test_name_validation_accepts_exact_set_in_any_order(topology):
    names = list(reversed(EXPECTED_APPLICABLE["database"]))

    validate_metric_names_for_service("database", names, topology)


def test_name_validation_accepts_string_values(topology):
    validate_metric_names_for_service("payment-service", ["latency_p99_ms", "error_rate"], topology)


def test_name_validation_rejects_missing_and_unexpected(topology):
    with pytest.raises(MissingApplicableMetricsError):
        validate_metric_names_for_service("payment-service", ["error_rate"], topology)

    with pytest.raises(UnexpectedMetricsError):
        validate_metric_names_for_service(
            "payment-service", ["error_rate", "latency_p99_ms", "latency_p50_ms"], topology
        )


@pytest.mark.parametrize(
    "metric_names",
    [
        pytest.param("error_rate", id="bare-str"),
        pytest.param(b"error_rate", id="bytes"),
        pytest.param(None, id="none"),
        pytest.param(1, id="int"),
        pytest.param(["error_rate", 1], id="non-str-item"),
        pytest.param([b"error_rate"], id="bytes-item"),
    ],
)
def test_name_validation_rejects_invalid_name_collections(metric_names, topology):
    with pytest.raises(TypeError, match="metric_names must be"):
        validate_metric_names_for_service("payment-service", metric_names, topology)


def test_name_validation_accepts_any_iterable_of_strings(topology):
    names = ("error_rate", "latency_p99_ms")

    validate_metric_names_for_service("payment-service", names, topology)
    validate_metric_names_for_service("payment-service", iter(names), topology)
    validate_metric_names_for_service("payment-service", frozenset(names), topology)
    validate_metric_names_for_service(
        "payment-service",
        {MetricName.ERROR_RATE: 0.0, MetricName.LATENCY_P99_MS: 1.0}.keys(),
        topology,
    )


def test_unknown_service_name_validation_carries_no_metric_names(topology):
    with pytest.raises(UnknownMetricServiceError) as raised:
        validate_metric_names_for_service("search-service", ["error_rate"], topology)

    assert raised.value.metric_names == ()


def test_name_validation_rejects_unknown_name(topology):
    with pytest.raises(UnexpectedMetricsError, match="payment_failure_rate"):
        validate_metric_names_for_service(
            "payment-service", ["error_rate", "latency_p99_ms", "payment_failure_rate"], topology
        )


# --- Error hierarchy --------------------------------------------------------------


@pytest.mark.parametrize(
    "error", [UnknownMetricServiceError, MissingApplicableMetricsError, UnexpectedMetricsError]
)
def test_errors_are_domain_errors_not_value_errors(error):
    assert issubclass(error, MetricApplicabilityError)
    assert issubclass(error, DomainError)
    assert not issubclass(error, (ValueError, KeyError))
