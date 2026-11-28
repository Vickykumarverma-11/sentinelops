from datetime import UTC, datetime

import pytest

from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.errors import (
    DomainError,
    HealthCheckTopologyError,
    InvalidDependencyCheckCallerError,
    UnknownDependencyEdgeError,
    UnknownHealthCheckServiceError,
)
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.evidence.validation import validate_health_check_topology

TIMESTAMP = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)


def make_result(**overrides):
    data = {
        "id": "INC-ABCDEF-HC-0001",
        "incident_id": "INC-ABCDEF",
        "service_id": "order-service",
        "timestamp": TIMESTAMP,
        "check_type": HealthCheckType.LIVENESS,
        "status": HealthStatus.HEALTHY,
        "response_time_ms": 12.5,
    }
    data.update(overrides)
    return HealthCheckResult(**data)


def test_application_liveness_check_is_valid(topology):
    result = make_result()

    validate_health_check_topology(result, topology)


def test_database_readiness_check_is_valid(topology):
    result = make_result(
        service_id="database",
        check_type=HealthCheckType.READINESS,
    )

    validate_health_check_topology(result, topology)


@pytest.mark.parametrize(
    ("caller", "target"),
    [
        ("order-service", "database"),
        ("order-service", "payment-service"),
        ("order-service", "redis-cache"),
        ("inventory-service", "redis-cache"),
        ("payment-service", "database"),
    ],
)
def test_existing_dependency_edges_are_valid(topology, caller, target):
    result = make_result(
        service_id=caller,
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id=target,
    )

    validate_health_check_topology(result, topology)


def test_nonexistent_dependency_edge_is_rejected(topology):
    result = make_result(
        service_id="payment-service",
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="redis-cache",
    )

    with pytest.raises(UnknownDependencyEdgeError, match="Dependency edge does not exist"):
        validate_health_check_topology(result, topology)


def test_database_cannot_perform_dependency_check(topology):
    result = make_result(
        service_id="database",
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="redis-cache",
    )

    with pytest.raises(InvalidDependencyCheckCallerError, match="Only application services"):
        validate_health_check_topology(result, topology)


def test_unknown_caller_service_is_rejected(topology):
    result = make_result(service_id="unknown-service")

    with pytest.raises(UnknownHealthCheckServiceError, match="does not exist in topology"):
        validate_health_check_topology(result, topology)


def test_reverse_dependency_direction_is_rejected(topology):
    result = make_result(
        service_id="database",
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="order-service",
    )

    with pytest.raises(InvalidDependencyCheckCallerError, match="Only application services"):
        validate_health_check_topology(result, topology)


# ------------------------------------------------ domain error consistency


@pytest.mark.parametrize(
    ("overrides", "expected_error", "expected_message", "service_id", "target_service_id"),
    [
        pytest.param(
            {"service_id": "unknown-service"},
            UnknownHealthCheckServiceError,
            "Health-check service does not exist in topology: unknown-service",
            "unknown-service",
            None,
            id="unknown-caller",
        ),
        pytest.param(
            {
                "service_id": "database",
                "check_type": HealthCheckType.DEPENDENCY,
                "target_service_id": "redis-cache",
            },
            InvalidDependencyCheckCallerError,
            "Only application services can perform dependency checks",
            "database",
            "redis-cache",
            id="non-application-caller",
        ),
        pytest.param(
            {
                "service_id": "payment-service",
                "check_type": HealthCheckType.DEPENDENCY,
                "target_service_id": "redis-cache",
            },
            UnknownDependencyEdgeError,
            "Dependency edge does not exist: payment-service -> redis-cache",
            "payment-service",
            "redis-cache",
            id="unapproved-target",
        ),
    ],
)
def test_topology_violation_raises_specific_domain_error(
    topology, overrides, expected_error, expected_message, service_id, target_service_id
):
    with pytest.raises(DomainError) as excinfo:
        validate_health_check_topology(make_result(**overrides), topology)

    error = excinfo.value
    assert type(error) is expected_error
    assert isinstance(error, HealthCheckTopologyError)
    assert not isinstance(error, ValueError)
    assert str(error) == expected_message
    assert error.service_id == service_id
    assert error.target_service_id == target_service_id


def test_unknown_caller_is_reported_before_dependency_rules(topology):
    result = make_result(
        service_id="unknown-service",
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="database",
    )

    with pytest.raises(UnknownHealthCheckServiceError):
        validate_health_check_topology(result, topology)


def test_target_outside_topology_raises_unknown_dependency_edge(topology):
    result = make_result(
        service_id="order-service",
        check_type=HealthCheckType.DEPENDENCY,
        target_service_id="unknown-service",
    )

    with pytest.raises(UnknownDependencyEdgeError) as excinfo:
        validate_health_check_topology(result, topology)

    assert excinfo.value.target_service_id == "unknown-service"


@pytest.mark.parametrize(
    "error_type",
    [
        UnknownHealthCheckServiceError,
        InvalidDependencyCheckCallerError,
        UnknownDependencyEdgeError,
    ],
)
def test_health_check_topology_errors_share_a_domain_base(error_type):
    assert issubclass(error_type, HealthCheckTopologyError)
    assert issubclass(HealthCheckTopologyError, DomainError)
    assert not issubclass(error_type, ValueError)


@pytest.mark.parametrize(
    "service_id",
    ["order-service", "payment-service", "inventory-service", "database", "redis-cache"],
)
@pytest.mark.parametrize("check_type", [HealthCheckType.LIVENESS, HealthCheckType.READINESS])
def test_liveness_and_readiness_are_valid_for_every_topology_service(
    topology, service_id, check_type
):
    result = make_result(service_id=service_id, check_type=check_type)

    assert validate_health_check_topology(result, topology) is None
