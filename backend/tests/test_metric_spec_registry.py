"""Tests for the domain metric registry (ADR-013 D2, D5, D7; DOMAIN_MODEL.md §5.6)."""

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import DependencyKind, ServiceKind
from sentinelops.domain.errors import DomainError
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_registry import (
    METRIC_REGISTRY,
    Applicability,
    DuplicateMetricSpecError,
    MetricBounds,
    MetricSpec,
    MetricSpecNotFoundError,
    MetricSpecRegistry,
    MetricSpecRegistryError,
    UnknownMetricNameError,
)

SRC_DIR = Path(__file__).resolve().parents[1] / "src"

A = "applicable"
N = "not_applicable"
T = "tbd"

# Written literally from the ADR-013 MetricName table (DOMAIN_MODEL.md §5.6), as
# amended by D11 (minimum 0 for all), D14 (whole-number counts, max >= 1),
# D19 (applicability), D20 (units, upper bounds) and D21 (cache metrics on callers):
# name: (unit, (minimum, maximum), whole_number, application, database, cache)
APPROVED_TABLE = {
    "request_rate_rps": ("req/s", (0.0, None), False, A, N, N),
    "error_rate": ("ratio", (0.0, 1.0), False, A, N, N),
    "latency_p50_ms": ("ms", (0.0, None), False, A, N, N),
    "latency_p99_ms": ("ms", (0.0, None), False, A, A, N),
    "db_connections_active": ("connections", (0.0, None), True, N, A, N),
    "db_connections_max": ("connections", (1.0, None), True, N, A, N),
    "db_connection_wait_ms": ("ms", (0.0, None), False, N, A, N),
    "db_connection_utilisation": ("ratio", (0.0, 1.0), False, N, A, N),
    "db_queries_per_s": ("queries/s", (0.0, None), False, N, A, N),
    "cache_hit_ratio": ("ratio", (0.0, 1.0), False, A, N, N),
    "cache_connection_errors_per_s": ("errors/s", (0.0, None), False, A, N, N),
    "cache_fallback_requests_per_s": ("req/s", (0.0, None), False, A, N, N),
}


def _spec(**overrides: object) -> MetricSpec:
    data: dict[str, object] = {
        "name": MetricName.ERROR_RATE,
        "unit": None,
        "bounds": MetricBounds(minimum=0.0),
        "application": Applicability.TBD,
        "database": Applicability.TBD,
        "cache": Applicability.TBD,
    }
    data.update(overrides)
    return MetricSpec(**data)


# --- Approved registry content ----------------------------------------------------


def test_registry_covers_every_metric_name_once_in_declaration_order():
    assert METRIC_REGISTRY.names() == tuple(MetricName)
    assert len(METRIC_REGISTRY) == 12


@pytest.mark.parametrize("name", list(APPROVED_TABLE))
def test_registry_matches_approved_table(name):
    unit, bounds, whole_number, application, database, cache = APPROVED_TABLE[name]
    spec = METRIC_REGISTRY.get(name)

    assert spec.unit == unit
    assert (spec.bounds.minimum, spec.bounds.maximum) == bounds
    assert spec.whole_number is whole_number
    assert (spec.application, spec.database, spec.cache) == (application, database, cache)


def test_every_metric_has_a_unit():
    # D20: no unit is left undecided.
    assert [s.name for s in METRIC_REGISTRY.specs if s.unit is None] == []


def test_r1_units_are_unchanged():
    # D20 keeps the three approved R1 units as they were.
    assert METRIC_REGISTRY.get("db_connection_utilisation").unit == "ratio"
    assert METRIC_REGISTRY.get("db_queries_per_s").unit == "queries/s"
    assert METRIC_REGISTRY.get("cache_fallback_requests_per_s").unit == "req/s"


def test_every_metric_is_non_negative_by_registry_metadata():
    # D11 / issue D: explicit validity metadata, not a hidden rule.
    for spec in METRIC_REGISTRY.specs:
        assert spec.bounds.minimum is not None, spec.name
        assert spec.bounds.minimum >= 0.0, spec.name


def test_only_the_three_ratios_have_a_maximum_of_one():
    # D20: every other metric is unbounded above, by decision.
    with_maximum = {s.name: s.bounds.maximum for s in METRIC_REGISTRY.specs if s.bounds.maximum}

    assert with_maximum == {
        MetricName.ERROR_RATE: 1.0,
        MetricName.DB_CONNECTION_UTILISATION: 1.0,
        MetricName.CACHE_HIT_RATIO: 1.0,
    }


def test_every_bounded_metric_has_unit_ratio():
    for spec in METRIC_REGISTRY.specs:
        if spec.bounds.maximum is not None:
            assert spec.unit == "ratio", spec.name


def test_only_connection_counts_are_whole_numbers():
    whole = {spec.name for spec in METRIC_REGISTRY.specs if spec.whole_number}

    assert whole == {MetricName.DB_CONNECTIONS_ACTIVE, MetricName.DB_CONNECTIONS_MAX}


def test_connections_max_minimum_encodes_positive_whole_number():
    # D14: whole and > 0 is recorded as minimum 1.
    spec = METRIC_REGISTRY.get(MetricName.DB_CONNECTIONS_MAX)

    assert spec.whole_number is True
    assert spec.bounds.minimum == 1.0


@pytest.mark.parametrize(
    "name",
    [
        MetricName.CACHE_HIT_RATIO,  # D21
        MetricName.CACHE_CONNECTION_ERRORS_PER_S,  # D21
        MetricName.CACHE_FALLBACK_REQUESTS_PER_S,  # D5
    ],
)
def test_cache_metrics_require_cache_dependency(name):
    spec = METRIC_REGISTRY.get(name)

    assert spec.requires_dependency_kind is DependencyKind.CACHE
    assert spec.application is Applicability.APPLICABLE


def test_no_other_metric_has_a_dependency_condition():
    conditional = [s.name for s in METRIC_REGISTRY.specs if s.requires_dependency_kind]

    assert conditional == [
        MetricName.CACHE_HIT_RATIO,
        MetricName.CACHE_CONNECTION_ERRORS_PER_S,
        MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
    ]


def test_tbd_is_distinct_from_not_applicable():
    # D19: TBD stays a supported state for future metric definitions.
    assert Applicability.TBD != Applicability.NOT_APPLICABLE
    assert _spec(database=Applicability.TBD).database is Applicability.TBD
    assert METRIC_REGISTRY.get("db_queries_per_s").application is Applicability.NOT_APPLICABLE


def test_no_registry_cell_is_tbd():
    # D19: all 36 cells are decided.
    for spec in METRIC_REGISTRY.specs:
        for kind in ServiceKind:
            assert spec.applicability_for(kind) is not Applicability.TBD, (spec.name, kind)


def test_cache_service_has_no_applicable_metric():
    # D16, D21: redis-cache keeps no metric snapshot.
    assert all(spec.cache is Applicability.NOT_APPLICABLE for spec in METRIC_REGISTRY.specs)


def test_spec_has_no_healthy_range_field():
    # Validity bounds only; "normal bounds" (§5.4.1) is unresolved (Q-M7).
    assert set(MetricSpec.model_fields) == {
        "name",
        "unit",
        "bounds",
        "application",
        "database",
        "cache",
        "requires_dependency_kind",
        "whole_number",
    }
    assert set(MetricBounds.model_fields) == {"minimum", "maximum"}


def test_applicability_fields_cover_every_service_kind():
    spec = METRIC_REGISTRY.get(MetricName.DB_CONNECTION_UTILISATION)

    assert {kind: spec.applicability_for(kind) for kind in ServiceKind} == {
        ServiceKind.APPLICATION: Applicability.NOT_APPLICABLE,
        ServiceKind.DATABASE: Applicability.APPLICABLE,
        ServiceKind.CACHE: Applicability.NOT_APPLICABLE,
    }


@pytest.mark.parametrize("kind", ["application", None, 1])
def test_applicability_for_requires_service_kind(kind):
    with pytest.raises(TypeError):
        METRIC_REGISTRY.get(MetricName.ERROR_RATE).applicability_for(kind)


# --- Registry lookup and errors ---------------------------------------------------


def test_get_by_enum_and_by_string_value_return_same_spec():
    assert METRIC_REGISTRY.get(MetricName.ERROR_RATE) is METRIC_REGISTRY.get("error_rate")


@pytest.mark.parametrize(
    "name",
    ["payment_failure_rate", "cpu_utilization", "pool_timeout_count", "ERROR_RATE", ""],
)
def test_unknown_name_raises_clear_error(name):
    with pytest.raises(UnknownMetricNameError, match="Unknown metric name") as raised:
        METRIC_REGISTRY.get(name)

    assert raised.value.name == name


@pytest.mark.parametrize("name", [None, 1, True, b"error_rate"])
def test_non_string_lookup_raises_type_error(name):
    with pytest.raises(TypeError):
        METRIC_REGISTRY.get(name)


def test_valid_name_missing_from_registry_raises_not_found():
    registry = MetricSpecRegistry(specs=(_spec(name=MetricName.LATENCY_P99_MS),))

    with pytest.raises(MetricSpecNotFoundError, match="'error_rate'") as raised:
        registry.get(MetricName.ERROR_RATE)

    assert raised.value.name is MetricName.ERROR_RATE


def test_errors_are_domain_errors_not_key_or_value_errors():
    for error in (DuplicateMetricSpecError, UnknownMetricNameError, MetricSpecNotFoundError):
        assert issubclass(error, MetricSpecRegistryError)
        assert issubclass(error, DomainError)
        assert not issubclass(error, (KeyError, ValueError))


def test_contains():
    assert MetricName.ERROR_RATE in METRIC_REGISTRY
    assert "error_rate" in METRIC_REGISTRY
    assert "payment_failure_rate" not in METRIC_REGISTRY
    assert 1 not in METRIC_REGISTRY


# --- Duplicates, ordering and immutability ----------------------------------------


def test_duplicate_spec_is_rejected():
    with pytest.raises(DuplicateMetricSpecError, match="'error_rate'") as raised:
        MetricSpecRegistry(specs=(_spec(), _spec(unit="ratio", bounds=MetricBounds())))

    assert raised.value.name is MetricName.ERROR_RATE


def test_duplicate_spec_is_rejected_on_json_load():
    payload = MetricSpecRegistry(specs=(_spec(),)).model_dump(mode="json")
    payload["specs"] = payload["specs"] * 2

    with pytest.raises(DuplicateMetricSpecError):
        MetricSpecRegistry.model_validate(payload)


def test_order_is_independent_of_input_order():
    reversed_registry = MetricSpecRegistry(specs=METRIC_REGISTRY.specs[::-1])

    assert reversed_registry == METRIC_REGISTRY
    assert reversed_registry.names() == tuple(MetricName)


def test_empty_registry_is_allowed_and_finds_nothing():
    registry = MetricSpecRegistry(specs=())

    assert len(registry) == 0
    with pytest.raises(MetricSpecNotFoundError):
        registry.get(MetricName.ERROR_RATE)


def test_registry_is_frozen():
    with pytest.raises(ValidationError):
        METRIC_REGISTRY.specs = ()  # type: ignore[misc]

    assert isinstance(METRIC_REGISTRY.specs, tuple)
    assert not hasattr(METRIC_REGISTRY, "register")


@pytest.mark.parametrize("field", ["name", "unit", "bounds", "application"])
def test_spec_is_frozen(field):
    with pytest.raises(ValidationError):
        setattr(METRIC_REGISTRY.get(MetricName.ERROR_RATE), field, None)


def test_bounds_are_frozen():
    with pytest.raises(ValidationError):
        METRIC_REGISTRY.get(MetricName.DB_QUERIES_PER_S).bounds.minimum = 5.0  # type: ignore[union-attr,misc]


def test_specs_are_hashable_values():
    assert len(set(METRIC_REGISTRY.specs)) == 12


def test_json_round_trip():
    restored = MetricSpecRegistry.model_validate_json(METRIC_REGISTRY.model_dump_json())

    assert restored == METRIC_REGISTRY


def test_registry_rejects_non_spec_items_and_extra_fields():
    with pytest.raises(ValidationError):
        MetricSpecRegistry(specs=("error_rate",))

    with pytest.raises(ValidationError):
        MetricSpecRegistry(specs=(), version=1)


# --- MetricSpec and MetricBounds validation ---------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"name": "payment_failure_rate"}, id="unknown-name"),
        pytest.param({"unit": ""}, id="empty-unit"),
        pytest.param({"unit": b"ratio"}, id="bytes-unit"),
        pytest.param({"application": "yes"}, id="bad-applicability"),
        pytest.param({"extra": 1}, id="extra-field"),
        pytest.param(
            {"requires_dependency_kind": DependencyKind.CACHE},
            id="dependency-condition-without-application",
        ),
        pytest.param(
            {
                "application": Applicability.NOT_APPLICABLE,
                "requires_dependency_kind": DependencyKind.CACHE,
            },
            id="dependency-condition-not-applicable",
        ),
    ],
)
def test_invalid_spec_is_rejected(overrides):
    with pytest.raises(ValidationError):
        _spec(**overrides)


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_whole_number_must_be_a_bool(value):
    with pytest.raises(ValidationError):
        _spec(whole_number=value)


def test_whole_number_defaults_to_false():
    assert _spec().whole_number is False


def test_bounds_cannot_be_none():
    # D11: every metric carries explicit validity bounds.
    with pytest.raises(ValidationError):
        _spec(bounds=None)


def test_unit_and_bounds_are_required_fields():
    # TBD must be stated explicitly as None, never defaulted.
    with pytest.raises(ValidationError):
        MetricSpec(
            name=MetricName.ERROR_RATE,
            application=Applicability.TBD,
            database=Applicability.TBD,
            cache=Applicability.TBD,
        )


@pytest.mark.parametrize(
    "bounds",
    [
        pytest.param({"minimum": True}, id="bool"),
        pytest.param({"minimum": Decimal("1")}, id="decimal"),
        pytest.param({"minimum": "0"}, id="string"),
        pytest.param({"maximum": float("inf")}, id="inf"),
        pytest.param({"minimum": float("nan")}, id="nan"),
        pytest.param({"minimum": 2.0, "maximum": 1.0}, id="min-above-max"),
        pytest.param({"lower": 0.0}, id="extra-field"),
    ],
)
def test_invalid_bounds_are_rejected(bounds):
    with pytest.raises(ValidationError):
        MetricBounds(**bounds)


def test_bounds_accept_int_and_store_float():
    bounds = MetricBounds(minimum=0, maximum=1)

    assert (bounds.minimum, bounds.maximum) == (0.0, 1.0)
    assert type(bounds.minimum) is float


def test_unbounded_sides_are_none():
    assert MetricBounds() == MetricBounds(minimum=None, maximum=None)


# --- Import isolation -------------------------------------------------------------


def test_registry_import_does_not_load_simulation_or_evaluation():
    code = (
        "import sys\n"
        "import sentinelops.domain.metric_registry\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('sentinelops.'))\n"
        "print('\\n'.join(loaded))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC_DIR)}
    result = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    loaded = result.stdout.split()

    assert "sentinelops.domain.metric_registry" in loaded
    assert all(module.startswith("sentinelops.domain") for module in loaded), loaded
