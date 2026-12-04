"""Immutable metric snapshot evidence (DOMAIN_MODEL.md §5.6; ADR-013 D3, D6, D11–D14).

This module enforces the rules that need only the snapshot itself:

- keys are ``MetricName`` members (or their exact string values);
- values are ``int`` or ``float``, finite, and stored as ``float`` (D12);
- each value lies within its metric's validity bounds from ``METRIC_REGISTRY``
  (D11) and is a whole number where the registry requires it (D14);
- the D6 consistency rules between metrics of one snapshot.

Which metrics a service must report depends on the topology, so applicability
and completeness are checked in ``evidence/validation.py`` (D10, D17).
"""

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, ClassVar

from pydantic import PlainSerializer, PlainValidator

from sentinelops.domain.evidence import Evidence
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_registry import METRIC_REGISTRY

# ADR-013 D6 / DOMAIN_MODEL.md R12.
UTILISATION_TOLERANCE = 1e-9

_DECLARATION_ORDER = tuple(MetricName)


def _metric_name(key: object) -> MetricName:
    if not isinstance(key, str):
        raise ValueError("metric names must be strings")

    try:
        return MetricName(key)
    except ValueError:
        raise ValueError(f"Unknown metric name: {key!r}") from None


def _metric_value(name: MetricName, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"metric '{name.value}' must be an int or float")

    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"metric '{name.value}' must be finite") from None

    if not math.isfinite(number):
        raise ValueError(f"metric '{name.value}' must be finite")

    spec = METRIC_REGISTRY.get(name)

    if spec.bounds.minimum is not None and number < spec.bounds.minimum:
        raise ValueError(
            f"metric '{name.value}' is below its minimum {spec.bounds.minimum}: {number}"
        )

    if spec.bounds.maximum is not None and number > spec.bounds.maximum:
        raise ValueError(
            f"metric '{name.value}' is above its maximum {spec.bounds.maximum}: {number}"
        )

    if spec.whole_number and not number.is_integer():
        raise ValueError(f"metric '{name.value}' must be a whole number: {number}")

    return number


def _check_consistency(values: Mapping[MetricName, float]) -> None:
    p50 = values.get(MetricName.LATENCY_P50_MS)
    p99 = values.get(MetricName.LATENCY_P99_MS)

    if p50 is not None and p99 is not None and p50 > p99:
        raise ValueError("latency_p50_ms cannot exceed latency_p99_ms")

    active = values.get(MetricName.DB_CONNECTIONS_ACTIVE)
    maximum = values.get(MetricName.DB_CONNECTIONS_MAX)

    if active is not None and maximum is not None and active > maximum:
        raise ValueError("db_connections_active cannot exceed db_connections_max")

    utilisation = values.get(MetricName.DB_CONNECTION_UTILISATION)

    if utilisation is not None and active is not None and maximum is not None:
        # db_connections_max >= 1 by its validity bound, so the division is safe.
        expected = active / maximum

        if abs(utilisation - expected) > UTILISATION_TOLERANCE:
            raise ValueError(
                "db_connection_utilisation must equal db_connections_active / "
                f"db_connections_max within {UTILISATION_TOLERANCE}: "
                f"{utilisation} != {expected}"
            )


def validate_metric_values(values: object) -> Mapping[MetricName, float]:
    """Validate, normalise and freeze snapshot values.

    Returns a read-only mapping with ``MetricName`` keys in declaration order and
    ``float`` values. Raises ``ValueError`` (surfaced by Pydantic as a
    ``ValidationError``) on the first violation.
    """

    if not isinstance(values, Mapping):
        raise ValueError("metric values must be a mapping")

    if not values:
        raise ValueError("metric values must not be empty")

    validated: dict[MetricName, float] = {}

    for key, value in values.items():
        name = _metric_name(key)
        validated[name] = _metric_value(name, value)

    _check_consistency(validated)

    return MappingProxyType(
        {name: validated[name] for name in _DECLARATION_ORDER if name in validated}
    )


def _serialize_metric_values(values: Mapping[MetricName, float]) -> dict[str, float]:
    return {name.value: value for name, value in values.items()}


MetricValues = Annotated[
    Mapping[MetricName, float],
    PlainValidator(validate_metric_values, json_schema_input_type=dict[MetricName, float]),
    PlainSerializer(_serialize_metric_values, return_type=dict[str, float]),
]


class MetricSnapshot(Evidence):
    """Immutable metric observations for one service at one time."""

    EVIDENCE_TYPE: ClassVar[str] = "MET"

    values: MetricValues
