"""Approved metric vocabulary (DOMAIN_MODEL.md §5.6; ADR-013 D2, D4, D8).

Exactly the MVP ``MetricName`` set of ADR-013. Not included:

- ``cpu_utilization`` and ``memory_utilization``: deferred from the MVP (D8).
- ``pool_timeout_count``, ``query_latency_ms`` and the cache ``availability`` /
  ``latency_ms`` metrics: not part of the contract (D4).
- ``payment_failure_rate``: dropped (D13); payment-service failures are reported
  through ``error_rate``.
"""

from enum import StrEnum


class MetricName(StrEnum):
    """Closed set of metric names a ``MetricSnapshot`` may report."""

    REQUEST_RATE_RPS = "request_rate_rps"
    ERROR_RATE = "error_rate"
    LATENCY_P50_MS = "latency_p50_ms"
    LATENCY_P99_MS = "latency_p99_ms"
    DB_CONNECTIONS_ACTIVE = "db_connections_active"
    DB_CONNECTIONS_MAX = "db_connections_max"
    DB_CONNECTION_WAIT_MS = "db_connection_wait_ms"
    DB_CONNECTION_UTILISATION = "db_connection_utilisation"
    DB_QUERIES_PER_S = "db_queries_per_s"
    CACHE_HIT_RATIO = "cache_hit_ratio"
    CACHE_CONNECTION_ERRORS_PER_S = "cache_connection_errors_per_s"
    CACHE_FALLBACK_REQUESTS_PER_S = "cache_fallback_requests_per_s"
