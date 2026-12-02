import pytest

from sentinelops.simulation.scenarios.models import FaultCategory


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        (
            FaultCategory.DATABASE_CONNECTION_EXHAUSTION,
            "database_connection_exhaustion",
        ),
        (FaultCategory.REDIS_OUTAGE, "redis_outage"),
        (
            FaultCategory.APPLICATION_LATENCY_REGRESSION,
            "application_latency_regression",
        ),
        (FaultCategory.PAYMENT_SERVICE_FAILURE, "payment_service_failure"),
    ],
)
def test_fault_category_values(category, expected):
    assert category.value == expected


def test_fault_category_is_string_enum():
    assert isinstance(FaultCategory.REDIS_OUTAGE, str)


def test_unsupported_fault_category_is_rejected():
    with pytest.raises(ValueError):
        FaultCategory("unknown_fault")
