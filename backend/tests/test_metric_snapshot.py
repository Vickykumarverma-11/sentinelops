from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sentinelops.simulation.metrics.models import MetricSnapshot


@pytest.fixture
def valid_snapshot():
    return MetricSnapshot(
        id="INC-ABC123-MET-0001",
        incident_id="INC-ABC123",
        service_id="database",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={
            "connection_utilisation": 0.96,
            "pool_timeout_count": 18,
            "query_latency_ms": 850.0,
        },
    )


def test_valid_metric_snapshot(valid_snapshot):
    assert valid_snapshot.metrics["connection_utilisation"] == 0.96
    assert valid_snapshot.metrics["pool_timeout_count"] == 18


def test_empty_metrics_are_allowed():
    snapshot = MetricSnapshot(
        id="INC-ABC123-MET-0001",
        incident_id="INC-ABC123",
        service_id="database",
        timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        metrics={},
    )

    assert dict(snapshot.metrics) == {}


@pytest.mark.parametrize("value", [-1, -0.1])
def test_negative_metric_is_rejected(value):
    with pytest.raises(ValidationError):
        MetricSnapshot(
            id="INC-ABC123-MET-0001",
            incident_id="INC-ABC123",
            service_id="database",
            timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
            metrics={"query_latency_ms": value},
        )


@pytest.mark.parametrize("value", [True, False, "850", None])
def test_invalid_metric_types_are_rejected(value):
    with pytest.raises(ValidationError):
        MetricSnapshot(
            id="INC-ABC123-MET-0001",
            incident_id="INC-ABC123",
            service_id="database",
            timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
            metrics={"query_latency_ms": value},
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_metrics_are_rejected(value):
    with pytest.raises(ValidationError):
        MetricSnapshot(
            id="INC-ABC123-MET-0001",
            incident_id="INC-ABC123",
            service_id="database",
            timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
            metrics={"query_latency_ms": value},
        )


def test_metrics_mapping_is_immutable(valid_snapshot):
    with pytest.raises(TypeError):
        valid_snapshot.metrics["query_latency_ms"] = 1000.0


def test_wrong_evidence_type_is_rejected():
    with pytest.raises(ValidationError):
        MetricSnapshot(
            id="INC-ABC123-LOG-0001",
            incident_id="INC-ABC123",
            service_id="database",
            timestamp=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
            metrics={"query_latency_ms": 850.0},
        )


def test_json_roundtrip(valid_snapshot):
    restored = MetricSnapshot.model_validate_json(valid_snapshot.model_dump_json())

    assert restored == valid_snapshot


def test_model_dump_does_not_mutate_snapshot(valid_snapshot):
    dumped = valid_snapshot.model_dump()
    dumped["metrics"]["query_latency_ms"] = 9999.0

    assert valid_snapshot.metrics["query_latency_ms"] == 850.0


def test_metric_snapshot_uses_immutable_mapping(valid_snapshot):
    from types import MappingProxyType

    assert isinstance(valid_snapshot.metrics, MappingProxyType)
