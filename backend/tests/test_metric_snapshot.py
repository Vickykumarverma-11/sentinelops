"""Tests for the MetricSnapshot domain contract (DOMAIN_MODEL.md §5.6; ADR-013 M4).

Snapshot-only rules: keys, value types and normalisation (D12), validity bounds
(D11), whole-number counts (D14) and the D6 consistency rules. Topology-aware
applicability and completeness are tested in ``test_metric_snapshot_topology.py``.
"""

import json
import math
from datetime import UTC, datetime
from decimal import Decimal
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricSnapshot

TIMESTAMP = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)

DATABASE_VALUES = {
    "db_connections_active": 35,
    "db_connections_max": 100,
    "db_connection_utilisation": 0.35,
    "db_connection_wait_ms": 1.0,
    "db_queries_per_s": 163.2,
}


def _snapshot(values: object, **overrides: object) -> MetricSnapshot:
    data: dict[str, object] = {
        "id": "INC-ABC123-MET-0001",
        "incident_id": "INC-ABC123",
        "service_id": "database",
        "timestamp": TIMESTAMP,
        "values": values,
    }
    data.update(overrides)
    return MetricSnapshot(**data)


@pytest.fixture
def valid_snapshot() -> MetricSnapshot:
    return _snapshot(DATABASE_VALUES)


# --- Field shape ------------------------------------------------------------------


def test_field_is_named_values_not_metrics():
    assert "values" in MetricSnapshot.model_fields
    assert "metrics" not in MetricSnapshot.model_fields


def test_old_metrics_keyword_is_rejected():
    with pytest.raises(ValidationError):
        MetricSnapshot(
            id="INC-ABC123-MET-0001",
            incident_id="INC-ABC123",
            service_id="database",
            timestamp=TIMESTAMP,
            metrics=DATABASE_VALUES,
        )


def test_keys_are_metric_name_members(valid_snapshot):
    assert all(type(key) is MetricName for key in valid_snapshot.values)


def test_lookup_by_enum_and_by_string_value(valid_snapshot):
    assert valid_snapshot.values[MetricName.DB_CONNECTIONS_ACTIVE] == 35.0
    assert valid_snapshot.values["db_connections_active"] == 35.0


def test_keys_are_in_metric_name_declaration_order_regardless_of_input_order():
    reversed_input = dict(reversed(list(DATABASE_VALUES.items())))

    assert list(_snapshot(reversed_input).values) == [
        MetricName.DB_CONNECTIONS_ACTIVE,
        MetricName.DB_CONNECTIONS_MAX,
        MetricName.DB_CONNECTION_WAIT_MS,
        MetricName.DB_CONNECTION_UTILISATION,
        MetricName.DB_QUERIES_PER_S,
    ]


def test_enum_keys_are_accepted():
    snapshot = _snapshot({MetricName.ERROR_RATE: 0.002}, service_id="order-service")

    assert dict(snapshot.values) == {MetricName.ERROR_RATE: 0.002}


# --- D12: numeric input and normalisation -----------------------------------------


def test_int_values_are_stored_as_float(valid_snapshot):
    assert valid_snapshot.values[MetricName.DB_CONNECTIONS_ACTIVE] == 35.0
    assert all(type(value) is float for value in valid_snapshot.values.values())


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(True, id="true"),
        pytest.param(False, id="false"),
        pytest.param("0.5", id="numeric-string"),
        pytest.param(b"0.5", id="bytes"),
        pytest.param(Decimal("0.5"), id="decimal"),
        pytest.param(None, id="none"),
        pytest.param([0.5], id="list"),
    ],
)
def test_non_numeric_values_are_rejected(value):
    with pytest.raises(ValidationError, match="must be an int or float"):
        _snapshot({"error_rate": value}, service_id="order-service")


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_values_are_rejected(value):
    with pytest.raises(ValidationError, match="must be finite"):
        _snapshot({"error_rate": value}, service_id="order-service")


def test_int_too_large_for_float_is_rejected():
    with pytest.raises(ValidationError, match="must be finite"):
        _snapshot({"db_queries_per_s": 10**400})


# --- Keys -------------------------------------------------------------------------


def test_empty_values_are_rejected():
    with pytest.raises(ValidationError, match="must not be empty"):
        _snapshot({})


@pytest.mark.parametrize(
    "name",
    [
        "payment_failure_rate",  # D13
        "pool_timeout_count",  # D4
        "query_latency_ms",  # D4
        "availability",  # D4
        "latency_ms",  # D4
        "cpu_utilization",  # D8
        "memory_utilization",  # D8
        "p95_latency_ms",  # never documented
        "connection_utilisation",  # old name
        "ERROR_RATE",
        "",
    ],
)
def test_names_outside_the_contract_are_rejected(name):
    with pytest.raises(ValidationError, match="Unknown metric name"):
        _snapshot({name: 0.0})


@pytest.mark.parametrize("key", [1, None, b"error_rate", ("error_rate",)])
def test_non_string_keys_are_rejected(key):
    with pytest.raises(ValidationError, match="metric names must be strings"):
        _snapshot({key: 0.0})


@pytest.mark.parametrize("values", [[("error_rate", 0.1)], "error_rate", 0.1, None])
def test_values_must_be_a_mapping(values):
    with pytest.raises(ValidationError, match="must be a mapping"):
        _snapshot(values)


# --- D11: validity bounds ---------------------------------------------------------


@pytest.mark.parametrize("name", [name.value for name in MetricName])
def test_every_metric_rejects_negative_values(name):
    with pytest.raises(ValidationError, match="below its minimum"):
        _snapshot({name: -0.001})


@pytest.mark.parametrize("value", [-1, -0.1])
def test_negative_integer_and_float_are_rejected(value):
    with pytest.raises(ValidationError, match="below its minimum"):
        _snapshot({"db_queries_per_s": value})


@pytest.mark.parametrize(
    "name",
    [
        name.value
        for name in MetricName
        if name not in {MetricName.DB_CONNECTIONS_MAX}  # minimum 1 (D14)
    ],
)
def test_zero_is_valid_for_every_metric_with_minimum_zero(name):
    assert _snapshot({name: 0}).values[name] == 0.0


def test_utilisation_above_one_is_rejected():
    with pytest.raises(ValidationError, match="above its maximum"):
        _snapshot({"db_connection_utilisation": 1.000001})


@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
def test_utilisation_bounds_are_inclusive(value):
    assert (
        _snapshot({"db_connection_utilisation": value}).values[MetricName.DB_CONNECTION_UTILISATION]
        == value
    )


RATIO_METRICS = ("error_rate", "cache_hit_ratio", "db_connection_utilisation")


@pytest.mark.parametrize(
    "name",
    [
        name.value
        for name in MetricName
        if name.value not in RATIO_METRICS
        and name not in {MetricName.DB_CONNECTIONS_ACTIVE, MetricName.DB_CONNECTIONS_MAX}
    ],
)
def test_unbounded_metrics_accept_large_values(name):
    # D20: no upper bound, by decision; only the minimum is enforced.
    assert _snapshot({name: 1e12}).values[name] == 1e12


@pytest.mark.parametrize("name", ["db_connections_active", "db_connections_max"])
def test_connection_counts_have_no_upper_validity_bound(name):
    # Only D6 (active <= max) relates them; neither has a maximum of its own.
    assert _snapshot({name: 10**9}).values[name] == float(10**9)


@pytest.mark.parametrize("name", ["error_rate", "cache_hit_ratio"])
@pytest.mark.parametrize("value", [0, 0.0, 0.5, 1, 1.0])
def test_new_ratio_bounds_are_inclusive(name, value):
    # D20: maximum 1, inclusive; int input is stored as float (D12).
    assert _snapshot({name: value}).values[name] == float(value)


@pytest.mark.parametrize("name", ["error_rate", "cache_hit_ratio"])
@pytest.mark.parametrize("value", [1.000001, 1.0000000001, 2, 1e12])
def test_new_ratios_above_one_are_rejected(name, value):
    with pytest.raises(ValidationError, match="above its maximum"):
        _snapshot({name: value})


@pytest.mark.parametrize("name", ["error_rate", "cache_hit_ratio"])
def test_new_ratios_below_zero_are_rejected(name):
    with pytest.raises(ValidationError, match="below its minimum"):
        _snapshot({name: -0.000001})


# --- D14: connection counts -------------------------------------------------------


@pytest.mark.parametrize("name", ["db_connections_active", "db_connections_max"])
@pytest.mark.parametrize("value", [35.5, 1.000001, 99.999])
def test_connection_counts_must_be_whole_numbers(name, value):
    with pytest.raises(ValidationError, match="must be a whole number"):
        _snapshot({name: value})


@pytest.mark.parametrize("name", ["db_connections_active", "db_connections_max"])
def test_whole_float_count_is_accepted(name):
    assert _snapshot({name: 35.0}).values[name] == 35.0


@pytest.mark.parametrize("value", [0, 0.0])
def test_connections_max_must_be_positive(value):
    with pytest.raises(ValidationError, match="below its minimum"):
        _snapshot({"db_connections_max": value})


def test_connections_max_of_one_is_valid():
    assert _snapshot({"db_connections_max": 1}).values[MetricName.DB_CONNECTIONS_MAX] == 1.0


def test_zero_active_connections_is_valid():
    snapshot = _snapshot(
        {"db_connections_active": 0, "db_connections_max": 10, "db_connection_utilisation": 0.0}
    )

    assert snapshot.values[MetricName.DB_CONNECTIONS_ACTIVE] == 0.0


@pytest.mark.parametrize(
    "name", [name.value for name in MetricName if "connections" not in name.value]
)
def test_other_metrics_accept_fractional_values(name):
    assert _snapshot({name: 0.25}).values[name] == 0.25


# --- D6: consistency within one snapshot ------------------------------------------


def test_active_above_max_is_rejected():
    with pytest.raises(ValidationError, match="db_connections_active cannot exceed"):
        _snapshot({"db_connections_active": 101, "db_connections_max": 100})


def test_active_equal_to_max_is_valid():
    snapshot = _snapshot(
        {"db_connections_active": 100, "db_connections_max": 100, "db_connection_utilisation": 1.0}
    )

    assert snapshot.values[MetricName.DB_CONNECTION_UTILISATION] == 1.0


def test_utilisation_must_match_active_over_max():
    with pytest.raises(ValidationError, match="db_connection_utilisation must equal"):
        _snapshot({**DATABASE_VALUES, "db_connection_utilisation": 0.36})


def test_utilisation_within_tolerance_is_accepted():
    snapshot = _snapshot({**DATABASE_VALUES, "db_connection_utilisation": 0.35 + 5e-10})

    assert snapshot.values[MetricName.DB_CONNECTION_UTILISATION] == 0.35 + 5e-10


def test_utilisation_just_outside_tolerance_is_rejected():
    with pytest.raises(ValidationError, match="db_connection_utilisation must equal"):
        _snapshot({**DATABASE_VALUES, "db_connection_utilisation": 0.35 + 2e-9})


@pytest.mark.parametrize(
    "values",
    [
        pytest.param({"db_connections_active": 35, "db_connection_utilisation": 0.9}, id="no-max"),
        pytest.param({"db_connections_max": 100, "db_connection_utilisation": 0.9}, id="no-active"),
    ],
)
def test_utilisation_rule_needs_all_three(values):
    assert _snapshot(values).values[MetricName.DB_CONNECTION_UTILISATION] == 0.9


def test_p50_above_p99_is_rejected():
    with pytest.raises(ValidationError, match="latency_p50_ms cannot exceed latency_p99_ms"):
        _snapshot({"latency_p50_ms": 200.0, "latency_p99_ms": 199.0}, service_id="order-service")


def test_p50_equal_to_p99_is_valid():
    snapshot = _snapshot(
        {"latency_p50_ms": 200.0, "latency_p99_ms": 200.0}, service_id="order-service"
    )

    assert snapshot.values[MetricName.LATENCY_P50_MS] == 200.0


def test_p50_alone_is_valid():
    assert _snapshot({"latency_p50_ms": 200.0}).values[MetricName.LATENCY_P50_MS] == 200.0


# --- Immutability and serialisation -----------------------------------------------


def test_values_mapping_is_read_only(valid_snapshot):
    assert isinstance(valid_snapshot.values, MappingProxyType)

    with pytest.raises(TypeError):
        valid_snapshot.values[MetricName.DB_QUERIES_PER_S] = 1.0  # type: ignore[index]


def test_snapshot_is_frozen(valid_snapshot):
    with pytest.raises(ValidationError):
        valid_snapshot.values = {}  # type: ignore[misc]


def test_mutating_input_after_construction_does_not_change_snapshot():
    data = dict(DATABASE_VALUES)
    snapshot = _snapshot(data)

    data["db_queries_per_s"] = 9999.0

    assert snapshot.values[MetricName.DB_QUERIES_PER_S] == 163.2


def test_wrong_evidence_type_is_rejected():
    with pytest.raises(ValidationError):
        _snapshot(DATABASE_VALUES, id="INC-ABC123-LOG-0001")


def test_json_round_trip(valid_snapshot):
    restored = MetricSnapshot.model_validate_json(valid_snapshot.model_dump_json())

    assert restored == valid_snapshot
    assert isinstance(restored.values, MappingProxyType)
    assert all(type(key) is MetricName for key in restored.values)


def test_json_uses_string_keys_and_float_values(valid_snapshot):
    dumped = json.loads(valid_snapshot.model_dump_json())

    assert dumped["values"]["db_connections_active"] == 35.0
    assert isinstance(dumped["values"]["db_connections_active"], float)
    assert list(dumped["values"]) == [
        "db_connections_active",
        "db_connections_max",
        "db_connection_wait_ms",
        "db_connection_utilisation",
        "db_queries_per_s",
    ]


def test_json_integer_input_is_stored_as_float():
    payload = json.dumps(
        {
            "id": "INC-ABC123-MET-0001",
            "incident_id": "INC-ABC123",
            "service_id": "database",
            "timestamp": "2026-12-03T10:00:00Z",
            "values": {"db_queries_per_s": 12},
        }
    )

    snapshot = MetricSnapshot.model_validate_json(payload)

    assert type(snapshot.values[MetricName.DB_QUERIES_PER_S]) is float


@pytest.mark.parametrize(
    "raw",
    ['"12.5"', "true", "null", "NaN", "Infinity", "-Infinity", "-1"],
)
def test_json_invalid_values_are_rejected(raw):
    payload = (
        '{"id":"INC-ABC123-MET-0001","incident_id":"INC-ABC123","service_id":"database",'
        f'"timestamp":"2026-12-03T10:00:00Z","values":{{"db_queries_per_s":{raw}}}}}'
    )

    with pytest.raises(ValidationError):
        MetricSnapshot.model_validate_json(payload)


@pytest.mark.parametrize("key", ["pool_timeout_count", "payment_failure_rate", "ERROR_RATE", ""])
def test_json_unknown_metric_key_is_rejected(key):
    payload = (
        '{"id":"INC-ABC123-MET-0001","incident_id":"INC-ABC123","service_id":"database",'
        f'"timestamp":"2026-12-03T10:00:00Z","values":{{"{key}":1.0}}}}'
    )

    with pytest.raises(ValidationError, match="Unknown metric name"):
        MetricSnapshot.model_validate_json(payload)


def test_negative_zero_is_preserved_by_the_model():
    # Audit M2 (developer decision): the model does not normalise -0.0.
    # DOMAIN_MODEL §6.5 assigns -0.0 -> 0.0 to canonical serialization, which is
    # not implemented yet; its test is deferred to the sealed EvidenceStore milestone.
    snapshot = _snapshot({"db_queries_per_s": -0.0})

    assert math.copysign(1.0, snapshot.values[MetricName.DB_QUERIES_PER_S]) == -1.0
    assert snapshot == _snapshot({"db_queries_per_s": 0.0})


def test_python_round_trip(valid_snapshot):
    assert MetricSnapshot.model_validate(valid_snapshot.model_dump()) == valid_snapshot


def test_model_dump_does_not_mutate_snapshot(valid_snapshot):
    dumped = valid_snapshot.model_dump()
    dumped["values"]["db_queries_per_s"] = 9999.0

    assert valid_snapshot.values[MetricName.DB_QUERIES_PER_S] == 163.2


def test_json_schema_is_generated():
    schema = MetricSnapshot.model_json_schema()

    assert "values" in schema["properties"]
