"""Healthy baseline metric values for the simulated services.

The baseline describes each service in its normal, fault-free state. It never
contains fault effects; those are applied separately by
``sentinelops.simulation.metrics.effects``.

``DEFAULT_HEALTHY_BASELINE`` is ``healthy-baseline-v3`` (ADR-013 D23, replacing
v2 from D15). Its values are **designed simulation values, not measured
production values**: they are synthetic assumptions chosen to be consistent
with the approved E1–E7 topology, the default edge configuration and the
cache-path read semantics (DOMAIN_MODEL.md §3.2, §5.6; ADR-013 D22).

Each service's values use the domain metric contract (``MetricValues``), so the
snapshot-only rules apply here too. Which metrics a service must have is checked
against the topology by ``validate_against`` (ADR-013 D10).
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    PlainSerializer,
    Strict,
    StringConstraints,
)

from sentinelops.domain.identifiers import ServiceId
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricValues
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.validation import validate_metric_names_for_service


def _freeze_service_metrics(
    value: Mapping[str, Mapping[MetricName, float]],
) -> Mapping[str, Mapping[MetricName, float]]:
    """Require at least one service, then freeze.

    Each service's mapping is already validated, non-empty and read-only
    (``MetricValues``).
    """

    if not value:
        raise ValueError("baseline must define at least one service")

    # Sort services so the mapping's iteration order does not depend on input order.
    return MappingProxyType({service_id: value[service_id] for service_id in sorted(value)})


def _serialize_service_metrics(
    value: Mapping[str, Mapping[MetricName, float]],
) -> dict[str, dict[str, float]]:
    return {
        service_id: {name.value: number for name, number in metrics.items()}
        for service_id, metrics in value.items()
    }


ServiceMetricValues = Annotated[
    Mapping[ServiceId, MetricValues],
    AfterValidator(_freeze_service_metrics),
    PlainSerializer(_serialize_service_metrics, return_type=dict),
]


class HealthyBaseline(BaseModel):
    """Immutable, named set of healthy metric values per service."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: Annotated[
        str,
        Strict(),
        StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$"),
    ]
    service_metrics: ServiceMetricValues

    def metrics_for(self, service_id: str) -> Mapping[MetricName, float]:
        """Return the read-only healthy metrics for ``service_id``.

        Raises ``KeyError`` if the baseline does not define the service.
        """

        return self.service_metrics[service_id]

    def validate_against(self, topology: ServiceTopology) -> None:
        """Check every baseline entry against ``topology`` (ADR-013 D10).

        Each baseline service must be in the topology (``UnknownMetricServiceError``
        otherwise; unknown IDs are never ignored) and must define exactly the
        metrics applicable to it. A service with no applicable metric (D16) must
        therefore not appear. Whether every topology service that needs metrics
        has a baseline is the generator's check. Raises a
        ``MetricApplicabilityError`` subclass on the first violation, checking
        services in sorted order.
        """

        if not isinstance(topology, ServiceTopology):
            raise TypeError("topology must be a ServiceTopology")

        for service_id, metrics in self.service_metrics.items():
            validate_metric_names_for_service(service_id, metrics.keys(), topology)


# healthy-baseline-v3 (ADR-013 D22, D23; DOMAIN_MODEL.md §5.6). Designed
# simulation values, not measured production values. redis-cache has no entry
# because no metric applies to the cache kind (D16, D21); payment-service has no
# cache metrics because it has no cache dependency (D5, D21).
DEFAULT_HEALTHY_BASELINE = HealthyBaseline(
    profile="healthy-baseline-v3",
    service_metrics={
        "order-service": {
            MetricName.REQUEST_RATE_RPS: 120.0,  # entry point
            MetricName.ERROR_RATE: 0.002,
            MetricName.LATENCY_P50_MS: 120.0,
            MetricName.LATENCY_P99_MS: 450.0,
            MetricName.CACHE_HIT_RATIO: 0.70,  # E7 default hit ratio
            MetricName.CACHE_CONNECTION_ERRORS_PER_S: 0.0,
            MetricName.CACHE_FALLBACK_REQUESTS_PER_S: 0.0,  # a normal miss is no fallback
        },
        "payment-service": {
            MetricName.REQUEST_RATE_RPS: 36.0,  # 0.30 x 120 (E1)
            MetricName.ERROR_RATE: 0.001,  # replaces payment_failure_rate (D13)
            MetricName.LATENCY_P50_MS: 150.0,
            MetricName.LATENCY_P99_MS: 400.0,  # 2x stays below the 2000 ms E1 timeout
        },
        "inventory-service": {
            MetricName.REQUEST_RATE_RPS: 72.0,  # 0.60 x 120 (E2)
            MetricName.ERROR_RATE: 0.002,
            MetricName.LATENCY_P50_MS: 40.0,
            MetricName.LATENCY_P99_MS: 150.0,  # 2x stays below the 1000 ms E2 timeout
            MetricName.CACHE_HIT_RATIO: 0.90,  # E6 default hit ratio
            MetricName.CACHE_CONNECTION_ERRORS_PER_S: 0.0,
            MetricName.CACHE_FALLBACK_REQUESTS_PER_S: 0.0,
        },
        "database": {
            MetricName.LATENCY_P99_MS: 20.0,
            MetricName.DB_CONNECTIONS_ACTIVE: 35.0,
            MetricName.DB_CONNECTIONS_MAX: 100.0,
            MetricName.DB_CONNECTION_WAIT_MS: 1.0,
            MetricName.DB_CONNECTION_UTILISATION: 0.35,  # 35 / 100
            # D22 cache-path reads, one query per database access:
            # order 120 x 1.00 + 120 x 0.40 x (1 - 0.70) = 134.4
            # payment 36 x 1.00 = 36
            # inventory 72 x 1.00 + 72 x 0.90 x (1 - 0.90) = 78.48
            MetricName.DB_QUERIES_PER_S: 248.88,
        },
    },
)
