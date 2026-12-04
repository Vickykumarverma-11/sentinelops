"""Tests for generic metric effects (simulation/metrics/effects.py)."""

import math
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.metrics.effects import (
    MetricEffect,
    OverlappingMetricEffectsError,
    apply_metric_effects,
    validate_metric_effects,
)

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def _effect(**overrides: object) -> MetricEffect:
    data: dict[str, object] = {
        "service_id": "database",
        "metric_name": "db_connection_wait_ms",
        "value": 90,
        "start_at": T0,
    }
    data.update(overrides)
    return MetricEffect(**data)


# --- Model validation -------------------------------------------------------------


def test_valid_effect_is_constructed():
    effect = _effect(end_at=T0 + timedelta(minutes=10))

    assert effect.value == 90
    assert effect.end_at == T0 + timedelta(minutes=10)


def test_int_too_large_for_float_is_a_validation_error():
    # Audit M1: float(10**400) raises OverflowError; it must surface as a
    # ValidationError, never as a raw OverflowError.
    with pytest.raises(ValidationError, match="effect value must be finite") as raised:
        _effect(value=10**400)

    assert not isinstance(raised.value, OverflowError)


def test_largest_convertible_int_is_accepted():
    assert _effect(value=10**300).value == float(10**300)


def test_end_at_defaults_to_none():
    assert _effect().end_at is None


def test_effect_is_frozen():
    with pytest.raises(ValidationError):
        _effect().value = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(True, id="bool"),
        pytest.param("1", id="str"),
        pytest.param(Decimal("1"), id="decimal"),
        pytest.param(math.inf, id="inf"),
        pytest.param(math.nan, id="nan"),
        pytest.param(-1, id="negative-int"),
        pytest.param(-0.5, id="negative-float"),
        pytest.param(None, id="none"),
    ],
)
def test_invalid_value_is_rejected(value):
    with pytest.raises(ValidationError):
        _effect(value=value)


@pytest.mark.parametrize("value", [0, 0.0, 1, 0.75])
def test_valid_value_is_stored_as_float(value):
    # ADR-013 D12: accepted ints are normalised to float, like snapshot values.
    effect = _effect(value=value)

    assert effect.value == value
    assert type(effect.value) is float


def test_metric_name_is_a_metric_name_member():
    assert _effect().metric_name is MetricName.DB_CONNECTION_WAIT_MS
    assert _effect(metric_name=MetricName.ERROR_RATE).metric_name is MetricName.ERROR_RATE


@pytest.mark.parametrize(
    "field,value",
    [
        pytest.param("start_at", datetime(2026, 12, 3, 10, 0), id="naive-start"),
        pytest.param(
            "start_at",
            datetime(2026, 12, 3, 10, 0, tzinfo=timezone(timedelta(hours=1))),
            id="offset-start",
        ),
        pytest.param("start_at", "2026-12-03T10:00:00Z", id="string-start"),
        pytest.param("end_at", datetime(2026, 12, 3, 11, 0), id="naive-end"),
        pytest.param("service_id", "Database", id="invalid-service-id"),
        pytest.param("metric_name", "", id="empty-metric-name"),
        pytest.param("metric_name", b"db_connection_wait_ms", id="bytes-metric-name"),
        pytest.param("metric_name", "active_connections", id="retired-metric-name"),
        pytest.param("metric_name", "payment_failure_rate", id="dropped-metric-name"),
        pytest.param("metric_name", "unknown_metric", id="unknown-metric-name"),
    ],
)
def test_invalid_fields_are_rejected(field, value):
    with pytest.raises(ValidationError):
        _effect(**{field: value})


@pytest.mark.parametrize("delta", [timedelta(0), timedelta(minutes=-5)])
def test_end_must_be_after_start(delta):
    with pytest.raises(ValidationError, match="end_at must be after start_at"):
        _effect(end_at=T0 + delta)


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        _effect(fault_category="database_connection_exhaustion")


def test_effect_has_no_label_fields():
    forbidden = {"scenario_id", "seed", "fault_category", "category", "root_cause", "role"}

    assert forbidden.isdisjoint(MetricEffect.model_fields)


# --- Activity interval ------------------------------------------------------------


def test_interval_is_half_open():
    effect = _effect(end_at=T0 + timedelta(minutes=10))

    assert not effect.is_active_at(T0 - timedelta(seconds=1))
    assert effect.is_active_at(T0)
    assert effect.is_active_at(T0 + timedelta(minutes=9, seconds=59))
    assert not effect.is_active_at(T0 + timedelta(minutes=10))


def test_open_ended_effect_stays_active():
    assert _effect().is_active_at(T0 + timedelta(days=365))


# --- validate_metric_effects ------------------------------------------------------


def test_empty_effects_are_valid():
    validate_metric_effects(())


def test_effects_must_be_a_tuple():
    with pytest.raises(TypeError):
        validate_metric_effects([_effect()])  # type: ignore[arg-type]


def test_effects_items_must_be_metric_effects():
    with pytest.raises(TypeError):
        validate_metric_effects(({"service_id": "database"},))  # type: ignore[arg-type]


def test_adjacent_effects_on_same_metric_are_allowed():
    first = _effect(end_at=T0 + timedelta(minutes=10))
    second = _effect(start_at=T0 + timedelta(minutes=10), value=50)

    validate_metric_effects((first, second))
    validate_metric_effects((second, first))


@pytest.mark.parametrize(
    "first,second",
    [
        pytest.param(
            {"end_at": T0 + timedelta(minutes=10)},
            {"start_at": T0 + timedelta(minutes=5)},
            id="partial-overlap",
        ),
        pytest.param({}, {"start_at": T0 + timedelta(hours=1)}, id="open-ended-first"),
        pytest.param({}, {}, id="identical"),
        pytest.param(
            {"end_at": T0 + timedelta(hours=1)},
            {"start_at": T0 + timedelta(minutes=10), "end_at": T0 + timedelta(minutes=20)},
            id="contained",
        ),
    ],
)
def test_overlapping_effects_on_same_metric_are_rejected(first, second):
    with pytest.raises(OverlappingMetricEffectsError):
        validate_metric_effects((_effect(**first), _effect(**second)))

    with pytest.raises(OverlappingMetricEffectsError):
        validate_metric_effects((_effect(**second), _effect(**first)))


def test_overlapping_effects_on_different_metrics_are_allowed():
    validate_metric_effects((_effect(), _effect(metric_name="db_queries_per_s")))


def test_overlapping_effects_on_different_services_are_allowed():
    validate_metric_effects((_effect(), _effect(service_id="order-service")))


# --- apply_metric_effects ---------------------------------------------------------

BASE = MappingProxyType({"db_connection_wait_ms": 35, "db_queries_per_s": 0})


def test_apply_returns_read_only_copy_and_keeps_input():
    result = apply_metric_effects("database", T0, BASE, (_effect(),))

    assert dict(result) == {"db_connection_wait_ms": 90, "db_queries_per_s": 0}
    assert isinstance(result, MappingProxyType)
    assert dict(BASE) == {"db_connection_wait_ms": 35, "db_queries_per_s": 0}


def test_apply_without_active_effect_returns_equal_values():
    result = apply_metric_effects("database", T0 - timedelta(minutes=5), BASE, (_effect(),))

    assert dict(result) == dict(BASE)


def test_apply_ignores_effects_for_other_services():
    result = apply_metric_effects("order-service", T0, BASE, (_effect(),))

    assert dict(result) == dict(BASE)


def test_apply_does_not_mutate_plain_dict_input():
    metrics = {"db_connection_wait_ms": 35}

    apply_metric_effects("database", T0, metrics, (_effect(),))

    assert metrics == {"db_connection_wait_ms": 35}


def test_apply_is_independent_of_effect_order():
    effects = (_effect(), _effect(metric_name="db_queries_per_s", value=7))

    assert apply_metric_effects("database", T0, BASE, effects) == apply_metric_effects(
        "database", T0, BASE, effects[::-1]
    )
