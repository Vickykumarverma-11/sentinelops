"""Tests for the domain MetricName vocabulary (ADR-013 D2, D4, D8; DOMAIN_MODEL.md §5.6)."""

from enum import StrEnum

import pytest

from sentinelops.domain.metric_name import MetricName

# Written literally from the ADR-013 MVP table, in table order.
APPROVED_VALUES = (
    "request_rate_rps",
    "error_rate",
    "latency_p50_ms",
    "latency_p99_ms",
    "db_connections_active",
    "db_connections_max",
    "db_connection_wait_ms",
    "db_connection_utilisation",
    "db_queries_per_s",
    "cache_hit_ratio",
    "cache_connection_errors_per_s",
    "cache_fallback_requests_per_s",
)


def test_metric_name_is_str_enum():
    assert issubclass(MetricName, StrEnum)


def test_values_are_exactly_the_approved_mvp_set_in_table_order():
    assert tuple(member.value for member in MetricName) == APPROVED_VALUES


def test_member_names_match_values():
    for member in MetricName:
        assert member.name == member.value.upper()


@pytest.mark.parametrize(
    "excluded",
    [
        pytest.param("cpu_utilization", id="deferred-D8-cpu"),
        pytest.param("memory_utilization", id="deferred-D8-memory"),
        pytest.param("pool_timeout_count", id="removed-D4"),
        pytest.param("query_latency_ms", id="removed-D4"),
        pytest.param("availability", id="removed-D4"),
        pytest.param("latency_ms", id="removed-D4"),
        pytest.param("payment_failure_rate", id="unresolved-Q-M5"),
        pytest.param("request_rate", id="pre-ADR-013-name"),
        pytest.param("p95_latency_ms", id="pre-ADR-013-name"),
        pytest.param("active_connections", id="pre-ADR-013-name"),
        pytest.param("connection_utilisation", id="pre-ADR-013-name"),
        pytest.param("hit_rate", id="pre-ADR-013-name"),
        pytest.param("fallback_request_rate", id="pre-ADR-013-name"),
    ],
)
def test_excluded_names_are_not_members(excluded):
    assert excluded not in {member.value for member in MetricName}

    with pytest.raises(ValueError):
        MetricName(excluded)


def test_lookup_by_value():
    assert MetricName("db_queries_per_s") is MetricName.DB_QUERIES_PER_S


@pytest.mark.parametrize("value", ["Error_Rate", " error_rate", "", "error-rate"])
def test_lookup_is_exact(value):
    with pytest.raises(ValueError):
        MetricName(value)
