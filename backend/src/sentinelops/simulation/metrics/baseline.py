"""Healthy baseline metric values for the simulated services.

The baseline describes each service in its normal, fault-free state. It never
contains fault effects; those are applied separately by
``sentinelops.simulation.metrics.effects``.

The default values are synthetic simulation assumptions chosen for the approved
E1–E7 topology. They are not real-world measurements or benchmarks.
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
from sentinelops.simulation.metrics.models import MetricValues
from sentinelops.simulation.metrics.registry import MetricRegistry


def _freeze_service_metrics(
    value: Mapping[str, Mapping[str, int | float]],
) -> Mapping[str, Mapping[str, int | float]]:
    """Require at least one service with at least one metric, then freeze."""

    if not value:
        raise ValueError("baseline must define at least one service")

    for service_id, metrics in value.items():
        if not metrics:
            raise ValueError(f"baseline for service '{service_id}' must define metrics")

    # Inner mappings are already read-only (MetricValues); sort services so the
    # mapping's iteration order does not depend on input order.
    return MappingProxyType({service_id: value[service_id] for service_id in sorted(value)})


def _serialize_service_metrics(
    value: Mapping[str, Mapping[str, int | float]],
) -> dict[str, dict[str, int | float]]:
    return {service_id: dict(metrics) for service_id, metrics in value.items()}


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

    def metrics_for(self, service_id: str) -> Mapping[str, int | float]:
        """Return the read-only healthy metrics for ``service_id``.

        Raises ``KeyError`` if the baseline does not define the service.
        """

        return self.service_metrics[service_id]

    def validate_against(self, registry: MetricRegistry) -> None:
        """Check every service's baseline against the metric registry.

        Each service must provide exactly its registered metrics, with values of
        the registered type and within the registered bounds. Raises a
        ``MetricRegistryError`` subclass on the first violation.
        """

        if not isinstance(registry, MetricRegistry):
            raise TypeError("registry must be a MetricRegistry")

        for service_id, metrics in self.service_metrics.items():
            registry.validate(service_id, metrics)


DEFAULT_HEALTHY_BASELINE = HealthyBaseline(
    profile="healthy-baseline-v1",
    service_metrics={
        "order-service": {
            "request_rate": 120.0,
            "error_rate": 0.002,
            "p95_latency_ms": 180.0,
        },
        "payment-service": {
            "payment_failure_rate": 0.001,
            "p95_latency_ms": 250.0,
        },
        "inventory-service": {
            # 0.60 x order-service request_rate: the default E2 request share.
            "request_rate": 72.0,
            "error_rate": 0.002,
        },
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
    },
)
