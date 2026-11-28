import pytest

from sentinelops.domain.enums import HealthCheckType, HealthStatus


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (HealthCheckType.LIVENESS, "liveness"),
        (HealthCheckType.READINESS, "readiness"),
        (HealthCheckType.DEPENDENCY, "dependency"),
    ],
)
def test_health_check_type_values(member, expected):
    assert member.value == expected


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (HealthStatus.HEALTHY, "healthy"),
        (HealthStatus.DEGRADED, "degraded"),
        (HealthStatus.UNHEALTHY, "unhealthy"),
        (HealthStatus.UNKNOWN, "unknown"),
    ],
)
def test_health_status_values(member, expected):
    assert member.value == expected


def test_health_check_type_has_exactly_three_members():
    assert len(HealthCheckType) == 3


def test_health_status_has_exactly_four_members():
    assert len(HealthStatus) == 4
