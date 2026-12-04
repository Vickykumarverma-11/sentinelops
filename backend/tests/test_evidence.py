from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot

TIMESTAMP = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)


def create_evidence(**overrides):
    data = {
        "id": "INC-ABCDEF-HC-0001",
        "incident_id": "INC-ABCDEF",
        "service_id": "order-service",
        "timestamp": TIMESTAMP,
    }
    data.update(overrides)

    return Evidence(**data)


def test_valid_evidence_is_created():
    evidence = create_evidence()

    assert evidence.id == "INC-ABCDEF-HC-0001"
    assert evidence.incident_id == "INC-ABCDEF"
    assert evidence.service_id == "order-service"
    assert evidence.timestamp == TIMESTAMP


def test_evidence_id_must_belong_to_same_incident():
    with pytest.raises(ValidationError, match="belong to the specified incident"):
        create_evidence(
            id="INC-123456-HC-0001",
        )


@pytest.mark.parametrize(
    "field",
    ["id", "incident_id", "service_id", "timestamp"],
)
def test_evidence_fields_are_immutable(field):
    evidence = create_evidence()

    with pytest.raises(ValidationError):
        setattr(evidence, field, None)


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        create_evidence(unexpected_field="not-allowed")


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValidationError):
        create_evidence(timestamp=datetime(2026, 11, 27, 10, 0))


def test_non_utc_timestamp_is_rejected():
    from datetime import timedelta, timezone

    non_utc = datetime(
        2026,
        11,
        27,
        15,
        30,
        tzinfo=timezone(timedelta(hours=5, minutes=30)),
    )

    with pytest.raises(ValidationError):
        create_evidence(timestamp=non_utc)


def test_health_check_rejects_log_evidence_id():
    with pytest.raises(ValidationError):
        HealthCheckResult(
            id="INC-ABCDEF-LOG-0001",
            incident_id="INC-ABCDEF",
            service_id="order-service",
            timestamp=TIMESTAMP,
            check_type=HealthCheckType.LIVENESS,
            status=HealthStatus.HEALTHY,
        )


def test_log_event_rejects_health_check_evidence_id():
    with pytest.raises(ValidationError):
        LogEvent(
            id="INC-ABCDEF-HC-0001",
            incident_id="INC-ABCDEF",
            service_id="order-service",
            timestamp=TIMESTAMP,
            level=LogLevel.INFO,
            message="Service is healthy",
        )


@pytest.mark.parametrize("evidence_type", ["LOG", "HC"])
def test_metric_snapshot_rejects_other_evidence_type_ids(evidence_type):
    with pytest.raises(ValidationError, match="must use the MET evidence type"):
        MetricSnapshot(
            id=f"INC-ABCDEF-{evidence_type}-0001",
            incident_id="INC-ABCDEF",
            service_id="database",
            timestamp=TIMESTAMP,
            values={"db_connections_active": 35},
        )


def test_metric_snapshot_rejects_foreign_incident_id():
    with pytest.raises(ValidationError, match="belong to the specified incident"):
        MetricSnapshot(
            id="INC-123456-MET-0001",
            incident_id="INC-ABCDEF",
            service_id="database",
            timestamp=TIMESTAMP,
            values={"db_connections_active": 35},
        )


@pytest.mark.parametrize(
    "evidence_class,evidence_id",
    [
        (HealthCheckResult, "INC-ABCDEF-MET-0001"),
        (LogEvent, "INC-ABCDEF-MET-0001"),
    ],
)
def test_other_evidence_types_reject_metric_evidence_id(evidence_class, evidence_id):
    extra = (
        {"check_type": HealthCheckType.LIVENESS, "status": HealthStatus.HEALTHY}
        if evidence_class is HealthCheckResult
        else {"level": LogLevel.INFO, "message": "ok"}
    )

    with pytest.raises(ValidationError, match="evidence type"):
        evidence_class(
            id=evidence_id,
            incident_id="INC-ABCDEF",
            service_id="order-service",
            timestamp=TIMESTAMP,
            **extra,
        )


def test_metric_snapshot_is_domain_evidence():
    assert issubclass(MetricSnapshot, Evidence)
    assert MetricSnapshot.EVIDENCE_TYPE == "MET"
    assert MetricSnapshot.__module__ == "sentinelops.domain.metric_snapshot"


def test_metric_snapshot_has_no_simulation_location():
    # ADR-013 M2: moved without a compatibility re-export.
    with pytest.raises(ModuleNotFoundError):
        __import__("sentinelops.simulation.metrics.models")
