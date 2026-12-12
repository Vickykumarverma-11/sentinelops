"""M7 Stage 3: redis outage propagation (simulation/propagation.py).

ADR-013 D26, D29–D31 and the Stage 3 decisions G1–G7; DOMAIN_MODEL.md §3.2,
§3.3, §3.5. Expected numbers are written literally, from the approved formulas,
not computed with the code under test.
"""

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.ground_truth import PropagationRecord
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect
from sentinelops.simulation.metrics.generator import generate_metric_snapshots
from sentinelops.simulation.propagation import (
    RedisOutagePropagation,
    compute_redis_outage_propagation,
    validate_baseline_matches_config,
)
from sentinelops.simulation.scenarios.config import ScenarioConfigurationError
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import ScenarioDefinition
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import resolve_scenario_config

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
SCENARIOS_DIR = REPO_ROOT / "simulation" / "scenarios"
REDIS_FIXTURE = SCENARIOS_DIR / "redis_outage_protected_fallback" / "scenario.json"

WINDOW_START = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
WINDOW_END = WINDOW_START + timedelta(hours=2)
FAULT_START = WINDOW_START + timedelta(minutes=30)
INCIDENT_ID = "INC-A1B2C3"

# The nine (service, metric) pairs a redis outage changes, in output order
# (service ID, then MetricName declaration order).
CHANGED_METRICS = (
    ("database", "db_connections_active"),
    ("database", "db_connection_utilisation"),
    ("database", "db_queries_per_s"),
    ("inventory-service", "cache_hit_ratio"),
    ("inventory-service", "cache_connection_errors_per_s"),
    ("inventory-service", "cache_fallback_requests_per_s"),
    ("order-service", "cache_hit_ratio"),
    ("order-service", "cache_connection_errors_per_s"),
    ("order-service", "cache_fallback_requests_per_s"),
)


def scenario(**overrides: object) -> ScenarioDefinition:
    data: dict[str, object] = {
        "scenario_id": "redis-outage-test-01",
        "name": "Redis outage",
        "description": "Test scenario.",
        "seed": 7,
        "severity": "sev3",
        "reported_service_id": "order-service",
        "window_start": "2026-12-03T10:00:00Z",
        "window_end": "2026-12-03T12:00:00Z",
        "fault_category": "redis_outage",
        "fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 0.85},
        "fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.0},
    }
    for key, value in overrides.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    # S5.1 metadata: detected at the fault start (or window start) unless given.
    data.setdefault("incident_title", "Elevated response times on order-service")
    data.setdefault("expected_outcome", "diagnose")
    if "detected_at" not in overrides:
        fault = data.get("fault")
        data["detected_at"] = fault["start_at"] if isinstance(fault, dict) else data["window_start"]
    return ScenarioDefinition.model_validate_json(json.dumps(data))


def propagate(baseline: HealthyBaseline = DEFAULT_HEALTHY_BASELINE, **overrides: object):
    return compute_redis_outage_propagation(
        resolve_scenario_config(scenario(**overrides)), baseline
    )


def effect_values(result: RedisOutagePropagation) -> dict[tuple[str, str], float]:
    return {(e.service_id, e.metric_name.value): e.value for e in result.effects}


def baseline_with(changes: dict[str, dict[MetricName, float]], drop: str | None = None):
    """A HealthyBaseline built from v3 with some values replaced (test-only)."""

    service_metrics = {
        service_id: dict(metrics)
        for service_id, metrics in DEFAULT_HEALTHY_BASELINE.service_metrics.items()
        if service_id != drop
    }
    for service_id, values in changes.items():
        service_metrics[service_id].update(values)
    return HealthyBaseline(profile="test-baseline", service_metrics=service_metrics)


# --- G1, D26: full outage of the protected scenario --------------------------------


def test_full_outage_record_matches_approved_values():
    record = propagate().record

    assert record.model_dump(mode="json") == {
        "edges": {
            "E6": {"fallback_requests_per_s": 64.8, "added_db_queries_per_s": 58.32},
            "E7": {"fallback_requests_per_s": 48.0, "added_db_queries_per_s": 33.6},
        },
        "added_db_queries_per_s": 91.92,
        # Little's law: ceil(91.92 x 35 / 248.88) = ceil(12.93) = 13
        "added_db_connections_active": 13,
        "peak_db_connection_utilisation": 0.48,
        "db_connection_utilisation_ceiling": 0.85,
    }


def test_full_outage_effect_values():
    assert effect_values(propagate()) == {
        ("database", "db_connections_active"): 48.0,  # 35 + 13
        ("database", "db_connection_utilisation"): 0.48,  # 48 / 100
        ("database", "db_queries_per_s"): 340.8,  # 248.88 + 91.92
        ("inventory-service", "cache_hit_ratio"): 0.0,
        ("inventory-service", "cache_connection_errors_per_s"): 64.8,
        ("inventory-service", "cache_fallback_requests_per_s"): 64.8,
        ("order-service", "cache_hit_ratio"): 0.0,
        ("order-service", "cache_connection_errors_per_s"): 48.0,
        ("order-service", "cache_fallback_requests_per_s"): 48.0,
    }


def test_effects_are_ordered_and_cover_exactly_the_changed_metrics():
    result = propagate()

    assert tuple((e.service_id, e.metric_name.value) for e in result.effects) == CHANGED_METRICS
    assert all(isinstance(e, MetricEffect) for e in result.effects)
    assert isinstance(result.record, PropagationRecord)


def test_unchanged_metrics_get_no_effect():
    # D30, D31: wait time, latency, request and error rates are not changed.
    touched = {e.metric_name.value for e in propagate().effects}

    for name in (
        "db_connection_wait_ms",
        "latency_p99_ms",
        "latency_p50_ms",
        "request_rate_rps",
        "error_rate",
        "db_connections_max",
    ):
        assert name not in touched


def test_effects_start_at_fault_start():
    assert {e.start_at for e in propagate().effects} == {FAULT_START}


# --- G1, G2: partial outages -------------------------------------------------------


def test_half_outage_values():
    result = propagate(fault={"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 0.5})

    assert result.record.model_dump(mode="json")["edges"] == {
        "E6": {"fallback_requests_per_s": 32.4, "added_db_queries_per_s": 29.16},
        "E7": {"fallback_requests_per_s": 24.0, "added_db_queries_per_s": 16.8},
    }
    assert result.record.added_db_queries_per_s == 45.96
    # ceil(45.96 x 35 / 248.88) = ceil(6.46) = 7
    assert result.record.added_db_connections_active == 7
    assert result.record.peak_db_connection_utilisation == 0.42

    values = effect_values(result)
    assert values[("database", "db_queries_per_s")] == 294.84
    assert values[("database", "db_connections_active")] == 42.0
    # G2: (1 - 0.5) x baseline hit ratio
    assert values[("order-service", "cache_hit_ratio")] == 0.35
    assert values[("inventory-service", "cache_hit_ratio")] == 0.45


def test_observed_hit_ratio_uses_all_attempted_reads():
    result = propagate(fault={"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 0.25})
    values = effect_values(result)

    assert values[("order-service", "cache_hit_ratio")] == 0.525  # 0.75 x 0.70
    assert values[("inventory-service", "cache_hit_ratio")] == 0.675  # 0.75 x 0.90
    assert values[("order-service", "cache_fallback_requests_per_s")] == 12.0
    assert values[("inventory-service", "cache_fallback_requests_per_s")] == 16.2


def test_cache_errors_equal_fallback_requests():
    # D30: cache_connection_errors_per_s counts failed cache attempts.
    for fraction in (0.1, 0.5, 1.0):
        values = effect_values(
            propagate(fault={"start_at": "2026-12-03T10:30:00Z", "failing_fraction": fraction})
        )
        for caller in ("order-service", "inventory-service"):
            assert (
                values[(caller, "cache_connection_errors_per_s")]
                == values[(caller, "cache_fallback_requests_per_s")]
            )


# --- G7: exact arithmetic ------------------------------------------------------------


def test_float_arithmetic_would_not_give_the_approved_values():
    # Guards the reason for Fraction arithmetic: plain floats drift.
    # (Checked cases; other products, e.g. 72 x 0.90 x 0.90, happen to round correctly.)
    assert 120 * 0.40 * 1.0 * 0.70 != 33.6  # E7 added queries, full outage
    assert 120 * 0.40 * 0.5 * 0.70 != 16.8  # E7 added queries, half outage
    assert 0.75 * 0.70 != 0.525  # order hit ratio at failing fraction 0.25


def test_values_are_exact_decimals_not_float_approximations():
    record = propagate().record

    assert record.edges["E7"].added_db_queries_per_s == 33.6
    assert record.edges["E6"].added_db_queries_per_s == 58.32
    assert record.added_db_queries_per_s == 91.92


# --- G3: fault end and the inclusive final sample -----------------------------------


def test_fault_to_window_end_is_open_ended():
    assert {e.end_at for e in propagate().effects} == {None}


def test_explicit_end_equal_to_window_end_is_open_ended():
    result = propagate(
        fault={
            "start_at": "2026-12-03T10:30:00Z",
            "end_at": "2026-12-03T12:00:00Z",
            "failing_fraction": 1.0,
        }
    )

    assert {e.end_at for e in result.effects} == {None}


def test_earlier_fault_end_is_kept():
    result = propagate(
        fault={
            "start_at": "2026-12-03T10:30:00Z",
            "end_at": "2026-12-03T11:00:00Z",
            "failing_fraction": 1.0,
        }
    )

    assert {e.end_at for e in result.effects} == {datetime(2026, 12, 3, 11, 0, tzinfo=UTC)}


def _database_queries_by_time(topology, effects) -> dict[datetime, float]:
    snapshots = generate_metric_snapshots(
        incident_id=INCIDENT_ID,
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
        effects=effects,
    )
    return {
        s.timestamp: s.values[MetricName.DB_QUERIES_PER_S]
        for s in snapshots
        if s.service_id == "database"
    }


def test_final_sample_at_window_end_is_in_fault_state(topology):
    queries = _database_queries_by_time(topology, propagate().effects)

    assert WINDOW_END in queries  # the generator samples window_end inclusively
    assert queries[WINDOW_END] == 340.8


def test_half_open_end_at_window_end_would_drop_the_final_sample(topology):
    # Why G3 uses end_at=None: with end_at=window_end the last sample reverts.
    closed = tuple(e.model_copy(update={"end_at": WINDOW_END}) for e in propagate().effects)
    queries = _database_queries_by_time(topology, closed)

    assert queries[WINDOW_END - timedelta(minutes=5)] == 340.8
    assert queries[WINDOW_END] == 248.88


def test_earlier_fault_end_restores_baseline(topology):
    result = propagate(
        fault={
            "start_at": "2026-12-03T10:30:00Z",
            "end_at": "2026-12-03T11:00:00Z",
            "failing_fraction": 1.0,
        }
    )
    queries = _database_queries_by_time(topology, result.effects)

    assert queries[datetime(2026, 12, 3, 10, 55, tzinfo=UTC)] == 340.8
    assert queries[datetime(2026, 12, 3, 11, 0, tzinfo=UTC)] == 248.88
    assert queries[WINDOW_END] == 248.88


# --- G4: category and fault requirements ----------------------------------------------


def test_redis_outage_without_fault_is_rejected():
    config = resolve_scenario_config(scenario(fault=None))

    with pytest.raises(ScenarioConfigurationError, match="needs fault parameters"):
        compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)


@pytest.mark.parametrize(
    "category",
    ["database_connection_exhaustion", "payment_service_failure", "application_latency_regression"],
)
def test_other_categories_are_rejected(category):
    config = resolve_scenario_config(
        scenario(fault_category=category, fault=None, fallback_protection=None)
    )

    with pytest.raises(ScenarioConfigurationError, match="only for redis_outage"):
        compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)


@pytest.mark.parametrize("bad", [None, "config", {"fault": None}])
def test_non_config_argument_is_rejected(bad):
    with pytest.raises(TypeError, match="ResolvedScenarioConfig"):
        compute_redis_outage_propagation(bad, DEFAULT_HEALTHY_BASELINE)

    with pytest.raises(TypeError, match="ResolvedScenarioConfig"):
        validate_baseline_matches_config(bad, DEFAULT_HEALTHY_BASELINE)


@pytest.mark.parametrize("bad", [None, {}, DEFAULT_HEALTHY_BASELINE.model_dump()])
def test_non_baseline_argument_is_rejected(bad):
    config = resolve_scenario_config(scenario())

    with pytest.raises(TypeError, match="HealthyBaseline"):
        compute_redis_outage_propagation(config, bad)

    with pytest.raises(TypeError, match="HealthyBaseline"):
        validate_baseline_matches_config(config, bad)


# --- G5: baseline and configuration must match ----------------------------------------


def test_default_baseline_matches_default_profile():
    validate_baseline_matches_config(resolve_scenario_config(scenario()), DEFAULT_HEALTHY_BASELINE)


@pytest.mark.parametrize(
    ("edges", "message"),
    [
        ({"E1": {"request_share": 0.35}}, "payment-service request_rate_rps"),
        ({"E2": {"request_share": 0.50}}, "inventory-service request_rate_rps"),
        ({"E7": {"baseline_cache_hit_ratio": 0.80}}, "order-service cache_hit_ratio"),
        ({"E6": {"baseline_cache_hit_ratio": 0.95}}, "inventory-service cache_hit_ratio"),
        ({"E7": {"request_share": 0.50}}, "database db_queries_per_s"),
        ({"E3": {"request_share": 0.90}}, "database db_queries_per_s"),
        ({"E4": {"request_share": 0.50}}, "database db_queries_per_s"),
    ],
)
def test_edge_override_that_breaks_the_baseline_is_rejected(edges, message):
    with pytest.raises(ScenarioConfigurationError, match=message):
        propagate(edges=edges)


def test_timeout_override_does_not_affect_the_baseline():
    # Timeouts do not enter the healthy values, so they cannot mismatch.
    assert propagate(edges={"E7": {"timeout_ms": 80}}).record == propagate().record


def test_pool_size_override_is_rejected():
    with pytest.raises(ScenarioConfigurationError, match="database db_connections_max"):
        propagate(resources={"database": {"db_connections_max": 200}})


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        # healthy-baseline-v2's inconsistent query rate (BUG-004)
        ({"database": {MetricName.DB_QUERIES_PER_S: 163.2}}, "db_queries_per_s"),
        ({"order-service": {MetricName.REQUEST_RATE_RPS: 100.0}}, "request_rate_rps"),
        (
            {"order-service": {MetricName.CACHE_FALLBACK_REQUESTS_PER_S: 1.0}},
            "cache_fallback_requests_per_s",
        ),
        (
            {"inventory-service": {MetricName.CACHE_CONNECTION_ERRORS_PER_S: 0.5}},
            "cache_connection_errors_per_s",
        ),
    ],
)
def test_baseline_that_does_not_match_is_rejected(changes, message):
    with pytest.raises(ScenarioConfigurationError, match=message):
        propagate(baseline=baseline_with(changes))


@pytest.mark.parametrize("service_id", ["order-service", "inventory-service", "database"])
def test_baseline_missing_a_service_is_rejected(service_id):
    with pytest.raises(ScenarioConfigurationError, match=service_id):
        propagate(baseline=baseline_with({}, drop=service_id))


def test_mismatch_is_exact_not_approximate():
    # A difference far below any float tolerance is still a mismatch.
    with pytest.raises(ScenarioConfigurationError, match="db_queries_per_s"):
        propagate(baseline=baseline_with({"database": {MetricName.DB_QUERIES_PER_S: 248.8800001}}))


# --- G6 and the ceiling: reject, don't clamp ------------------------------------------


def _small_pool(connections_max: int, protection: object = None):
    """Config and matching baseline with a smaller pool (no fallback ceiling)."""

    baseline = baseline_with(
        {
            "database": {
                MetricName.DB_CONNECTIONS_MAX: float(connections_max),
                MetricName.DB_CONNECTION_UTILISATION: 35 / connections_max,
            }
        }
    )
    overrides: dict[str, object] = {
        "resources": {"database": {"db_connections_max": connections_max}},
        "fallback_protection": protection,
    }
    return baseline, overrides


def test_peak_exactly_at_pool_size_is_rejected():
    # 35 + 13 = 48 active of 48: exactly 100 % utilisation.
    baseline, overrides = _small_pool(48)

    with pytest.raises(ScenarioConfigurationError, match="reach db_connections_max"):
        propagate(baseline=baseline, **overrides)


def test_peak_above_pool_size_is_rejected():
    baseline, overrides = _small_pool(40)

    with pytest.raises(ScenarioConfigurationError, match="reach db_connections_max"):
        propagate(baseline=baseline, **overrides)


def test_peak_one_below_pool_size_is_accepted_without_protection():
    baseline, overrides = _small_pool(49)
    record = propagate(baseline=baseline, **overrides).record

    assert record.added_db_connections_active == 13
    assert record.peak_db_connection_utilisation == 48 / 49
    assert record.db_connection_utilisation_ceiling is None


def test_pool_limit_applies_even_under_a_ceiling():
    baseline, overrides = _small_pool(
        48, {"enabled": True, "db_connection_utilisation_ceiling": 0.99}
    )

    with pytest.raises(ScenarioConfigurationError, match="reach db_connections_max"):
        propagate(baseline=baseline, **overrides)


def test_ceiling_below_peak_is_rejected_with_the_peak_in_the_message():
    with pytest.raises(ScenarioConfigurationError, match=r"0\.48 exceeds the configured ceiling"):
        propagate(fallback_protection={"enabled": True, "db_connection_utilisation_ceiling": 0.47})


def test_ceiling_equal_to_peak_is_accepted():
    record = propagate(
        fallback_protection={"enabled": True, "db_connection_utilisation_ceiling": 0.48}
    ).record

    assert record.peak_db_connection_utilisation == 0.48
    assert record.db_connection_utilisation_ceiling == 0.48


def test_disabled_protection_records_no_ceiling():
    record = propagate(fallback_protection={"enabled": False}).record

    assert record.db_connection_utilisation_ceiling is None
    assert record.peak_db_connection_utilisation == 0.48


# --- Determinism ---------------------------------------------------------------------


def test_same_input_gives_equal_output():
    first, second = propagate(), propagate()

    assert first == second
    assert first.model_dump_json() == second.model_dump_json()


def test_arguments_are_not_modified():
    config = resolve_scenario_config(scenario())
    config_json = config.model_dump_json()
    baseline_json = DEFAULT_HEALTHY_BASELINE.model_dump_json()

    compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)

    assert config.model_dump_json() == config_json
    assert DEFAULT_HEALTHY_BASELINE.model_dump_json() == baseline_json


# --- The protected fixture (D29) and the whole pipeline -----------------------------


def test_protected_fixture_content():
    assert json.loads(REDIS_FIXTURE.read_text(encoding="utf-8")) == {
        "scenario_id": "redis-outage-protected-fallback-01",
        "name": "Redis Outage With Protected Fallback",
        "description": (
            "A full redis-cache outage. Callers fall back to the database, which takes "
            "extra load but stays below its configured connection utilisation ceiling."
        ),
        "seed": 1042,
        "severity": "sev3",
        "reported_service_id": "order-service",
        "window_start": "2026-12-03T10:00:00Z",
        "window_end": "2026-12-03T12:00:00Z",
        "fault_category": "redis_outage",
        "fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 0.85},
        "fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.0},
        # S5.1 approved metadata.
        "incident_title": "Elevated response times on order-service",
        "detected_at": "2026-12-03T10:35:00Z",
        "expected_outcome": "diagnose",
    }


def _fixture_scenarios() -> ScenarioRegistry:
    return load_scenarios(SCENARIOS_DIR, ScenarioRegistry())


def test_protected_fixture_resolves_to_d29_settings():
    config = resolve_scenario_config(_fixture_scenarios().get("redis-outage-protected-fallback-01"))

    assert config.profile == "propagation-profile-v1"
    assert config.window_end - config.window_start == timedelta(hours=2)
    assert config.fault.start_at == config.window_start + timedelta(minutes=30)
    assert config.fault.end_at == config.window_end
    assert config.fault.failing_fraction == 1.0
    assert config.fallback_protection.db_connection_utilisation_ceiling == 0.85


def test_database_exhaustion_fixture_has_no_redis_propagation():
    config = resolve_scenario_config(_fixture_scenarios().get("database-connection-exhaustion-01"))

    with pytest.raises(ScenarioConfigurationError, match="only for redis_outage"):
        compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)


def _fixture_snapshots(topology):
    config = resolve_scenario_config(_fixture_scenarios().get("redis-outage-protected-fallback-01"))
    result = compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)
    return generate_metric_snapshots(
        incident_id=INCIDENT_ID,
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
        effects=result.effects,
    )


def test_fixture_pipeline_generates_valid_snapshots(topology):
    snapshots = _fixture_snapshots(topology)

    # 25 sample times (10:00-12:00 inclusive) x 4 reporting services; every
    # snapshot passed the model and topology checks inside the generator.
    assert len(snapshots) == 100
    assert snapshots[-1].id == "INC-A1B2C3-MET-0100"


def test_fixture_pipeline_before_and_during_the_fault(topology):
    by_key = {(s.timestamp, s.service_id): s.values for s in _fixture_snapshots(topology)}
    healthy = DEFAULT_HEALTHY_BASELINE

    for minutes in range(0, 30, 5):
        at = WINDOW_START + timedelta(minutes=minutes)
        for service_id in ("database", "order-service", "inventory-service", "payment-service"):
            assert by_key[(at, service_id)] == healthy.metrics_for(service_id)

    for at in (FAULT_START, WINDOW_END):
        database = by_key[(at, "database")]
        assert database[MetricName.DB_QUERIES_PER_S] == 340.8
        assert database[MetricName.DB_CONNECTIONS_ACTIVE] == 48.0
        assert database[MetricName.DB_CONNECTION_UTILISATION] == 0.48
        assert database[MetricName.DB_CONNECTION_WAIT_MS] == 1.0  # D30
        assert database[MetricName.LATENCY_P99_MS] == 20.0  # D31
        assert by_key[(at, "order-service")][MetricName.CACHE_FALLBACK_REQUESTS_PER_S] == 48.0
        assert by_key[(at, "inventory-service")][MetricName.CACHE_FALLBACK_REQUESTS_PER_S] == 64.8
        assert by_key[(at, "payment-service")] == healthy.metrics_for("payment-service")


_SUBPROCESS_SCRIPT = """
import hashlib
from pathlib import Path
from datetime import UTC, datetime

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE
from sentinelops.simulation.metrics.generator import generate_metric_snapshots
from sentinelops.simulation.propagation import compute_redis_outage_propagation
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import resolve_scenario_config

services = tuple(
    Service(id=i, display_name=i, kind=k)
    for i, k in [
        ("order-service", "application"),
        ("payment-service", "application"),
        ("inventory-service", "application"),
        ("database", "database"),
        ("redis-cache", "cache"),
    ]
)
edges = [
    ("order-service", "payment-service", "sync_rpc", "hard"),
    ("order-service", "inventory-service", "sync_rpc", "hard"),
    ("order-service", "database", "database", "hard"),
    ("payment-service", "database", "database", "hard"),
    ("inventory-service", "database", "database", "hard"),
    ("inventory-service", "redis-cache", "cache", "soft"),
    ("order-service", "redis-cache", "cache", "soft"),
]
topology = ServiceTopology(
    services=services,
    dependencies=tuple(
        Dependency(source_id=a, target_id=b, kind=k, criticality=c) for a, b, k, c in edges
    ),
)
registry = load_scenarios(Path(SCENARIOS_DIR), ScenarioRegistry())
config = resolve_scenario_config(registry.get("redis-outage-protected-fallback-01"))
result = compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)
snapshots = generate_metric_snapshots(
    incident_id="INC-A1B2C3", window_start=config.window_start, window_end=config.window_end,
    topology=topology, baseline=DEFAULT_HEALTHY_BASELINE, effects=result.effects,
)
payload = "\\n".join(s.model_dump_json() for s in snapshots).encode()
record = result.model_dump_json().encode()
print(hashlib.sha256(payload).hexdigest(), hashlib.sha256(record).hexdigest())
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    script = f"SCENARIOS_DIR = {str(SCENARIOS_DIR)!r}\n" + _SUBPROCESS_SCRIPT
    result = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_pipeline_output_is_identical_across_hash_seeds():
    outputs = {_run_with_hash_seed(seed) for seed in ("0", "1", "12345")}

    assert len(outputs) == 1
    snapshots_digest, propagation_digest = outputs.pop().split()
    assert len(snapshots_digest) == len(propagation_digest) == 64


def test_pipeline_digest_matches_in_process_run(topology):
    payload = "\n".join(s.model_dump_json() for s in _fixture_snapshots(topology)).encode()

    assert _run_with_hash_seed("0").split()[0] == hashlib.sha256(payload).hexdigest()
