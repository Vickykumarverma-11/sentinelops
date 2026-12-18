"""S11 (ADR-019, MULTI_FAULT_SIMULATION.md): the three non-redis scenarios.

Determinism and pinned fingerprints, GroundTruth consistency and store
integrity, the propagated values the design specifies (§4), the root-cause
evidence, the contradicting observations a careless investigator would
miss, unaffected services, and the configurations the planners refuse.
The redis scenario's own pins live in ``test_ground_truth`` and
``test_simulation_output``; here it is only checked to be byte-identical
through the new ``simulate_scenario`` dispatcher.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from conftest import approved_topology
from test_diagnostics import BACKEND_DIR, SCENARIOS_DIR

from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.metric_name import MetricName
from sentinelops.evidence.canonical import fingerprint
from sentinelops.simulation.ground_truth import (
    DatabaseExhaustionRecord,
    LatencyRegressionRecord,
    PaymentFailureRecord,
    validate_ground_truth,
)
from sentinelops.simulation.log_specs.streams import LogPlanningError
from sentinelops.simulation.run import simulate_cache_outage, simulate_scenario
from sentinelops.simulation.scenarios.config import ScenarioConfigurationError
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

DB, LATENCY, PAYMENT = (
    "database-connection-exhaustion-01",
    "application-latency-regression-01",
    "payment-service-failure-01",
)
REDIS = "redis-outage-protected-fallback-01"
PINS = {  # scenario: (incident, store fingerprint, GroundTruth fingerprint)
    DB: (
        "INC-4C4B7E",
        "fc689b7fe6b4d68e55d5f5724ef4a6b0b78579ccea41a2e6f80aff6eece661e4",
        "c9a5ec691eb8ca09dc1dfbc20ee98ae05b8f5d4b35584cc74f4e6a64b781397b",
    ),
    LATENCY: (
        "INC-1D23BF",
        "0d7903c806a72facacbbf295396ceb8808e4eba029463d11d69114f848f0b7dd",
        "22aed4e0975d14edf3c6d0e524620b5be1e48360cec73033f202db48c961a4ef",
    ),
    PAYMENT: (
        "INC-012104",
        "59bdce5da1977462e3f19ff27a25bbf20de666d0faec7d3947443f1e9ec45be8",
        "dd5ac2fb8262c78bd029d663c1310c6d96a77fe197dab01500d5f98352599641",
    ),
}
FAULT_START = {
    DB: datetime(2026, 12, 3, 10, 20, tzinfo=UTC),
    LATENCY: datetime(2026, 12, 3, 10, 25, tzinfo=UTC),
    PAYMENT: datetime(2026, 12, 3, 10, 30, tzinfo=UTC),
}


@pytest.fixture(scope="module")
def registry():
    return load_scenarios(SCENARIOS_DIR, ScenarioRegistry())


@pytest.fixture(scope="module")
def outputs(registry):
    return {
        sid: simulate_scenario(scenario=registry.get(sid), topology=approved_topology())
        for sid in PINS
    }


def metric(store, service, name, at=None):
    """The service's values of one metric, in time order (or the value at ``at``)."""

    points = [
        (m.timestamp, m.values[name])
        for m in store.metric_snapshots
        if m.service_id == service and name in m.values
    ]
    return dict(points)[at] if at is not None else [v for _, v in sorted(points)]


def checks(store, service, check_type, target=None):
    return [
        h
        for h in store.health_checks
        if h.service_id == service
        and h.check_type is check_type
        and (target is None or h.target_service_id == target)
    ]


def after(items, start):
    return [i for i in items if i.timestamp >= start]


def before(items, start):
    return [i for i in items if i.timestamp < start]


# --- determinism and pins ------------------------------------------------------------------


@pytest.mark.parametrize("sid", sorted(PINS))
def test_each_scenario_is_pinned(outputs, sid):
    incident, store_pin, truth_pin = PINS[sid]
    output = outputs[sid]
    assert output.store.incident.id == incident
    assert output.store.fingerprint == store_pin
    assert output.ground_truth.store_fingerprint == store_pin
    assert fingerprint(output.ground_truth.model_dump(mode="json")) == truth_pin


@pytest.mark.parametrize("sid", sorted(PINS))
def test_a_second_run_is_byte_identical(registry, outputs, sid):
    again = simulate_scenario(scenario=registry.get(sid), topology=approved_topology())
    assert again.store.canonical_bytes() == outputs[sid].store.canonical_bytes()
    assert again.ground_truth == outputs[sid].ground_truth


_HASH_SEED_SCRIPT = """
import sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from conftest import approved_topology
from sentinelops.simulation.run import simulate_scenario
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from test_diagnostics import SCENARIOS_DIR
registry = load_scenarios(SCENARIOS_DIR, ScenarioRegistry())
for sid in sys.argv[3:]:
    output = simulate_scenario(scenario=registry.get(sid), topology=approved_topology())
    print(output.store.fingerprint)
"""


@pytest.mark.parametrize("seed", ["0", "4242"])
def test_fingerprints_do_not_depend_on_the_hash_seed(seed):
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONDONTWRITEBYTECODE": "1"}
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            _HASH_SEED_SCRIPT,
            str(BACKEND_DIR / "src"),
            str(BACKEND_DIR / "tests"),
            *sorted(PINS),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert completed.stdout.split() == [PINS[sid][1] for sid in sorted(PINS)]


def test_redis_is_unchanged_through_the_dispatcher(registry):
    scenario = registry.get(REDIS)
    direct = simulate_cache_outage(scenario=scenario, topology=approved_topology())
    dispatched = simulate_scenario(scenario=scenario, topology=approved_topology())
    assert dispatched.store.canonical_bytes() == direct.store.canonical_bytes()
    assert dispatched.store.fingerprint == (
        "3dd2dd35319695c40b8fd22fc2e8b42cbc29f5e7a5dc27ca6b9517a56b2a523a"
    )


# --- GroundTruth and store integrity --------------------------------------------------------


@pytest.mark.parametrize("sid", sorted(PINS))
def test_ground_truth_is_consistent_with_its_store(outputs, sid):
    output = outputs[sid]
    output.store.verify()
    validate_ground_truth(output.ground_truth, store=output.store, topology=approved_topology())
    truth = output.ground_truth
    assert set(truth.evidence_roles) == set(output.store.evidence_ids)
    assert truth.propagation.root_component() == truth.root_cause.component_id
    propagated = {s for s, r in truth.component_roles.items() if r.value == "propagated"}
    assert propagated == set(truth.propagation.impacts)


def test_component_roles_follow_the_dependency_graph(outputs):
    roles = {
        sid: {s: r.value for s, r in o.ground_truth.component_roles.items()}
        for sid, o in outputs.items()
    }
    assert roles[DB] == {
        "database": "root_cause",
        "order-service": "propagated",
        "payment-service": "propagated",
        "inventory-service": "propagated",
        "redis-cache": "unaffected",
    }
    assert roles[LATENCY] == {
        "inventory-service": "root_cause",
        "order-service": "propagated",
        "payment-service": "unaffected",
        "database": "unaffected",
        "redis-cache": "unaffected",
    }
    assert roles[PAYMENT] == {
        "payment-service": "root_cause",
        "order-service": "propagated",
        "inventory-service": "unaffected",
        "database": "unaffected",
        "redis-cache": "unaffected",
    }


@pytest.mark.parametrize("sid", sorted(PINS))
def test_unaffected_services_hold_only_background_evidence(outputs, sid):
    truth = outputs[sid].ground_truth
    store = outputs[sid].store
    unaffected = {s for s, r in truth.component_roles.items() if r.value == "unaffected"}
    for item in (*store.metric_snapshots, *store.log_events):
        if item.service_id in unaffected:
            assert truth.evidence_roles[item.id].value == "background_noise", item.id
    for item in store.health_checks:
        if item.service_id in unaffected:
            assert item.status is HealthStatus.HEALTHY, item.id


# --- database connection exhaustion ---------------------------------------------------------


def test_database_record_matches_the_design(outputs):
    record = outputs[DB].ground_truth.propagation
    assert type(record) is DatabaseExhaustionRecord
    assert (record.leaked_connections, record.working_connections) == (72, 28)
    assert record.connection_demand == 35
    assert record.acquisition_failure_share == 0.2  # 1 - 28/35
    assert record.served_db_queries_per_s == 199.104  # 248.88 x 0.8


def test_database_metrics_show_the_exhausted_pool(outputs):
    store, start = outputs[DB].store, FAULT_START[DB]
    assert metric(store, "database", MetricName.DB_CONNECTION_UTILISATION, start) == 1.0
    assert metric(store, "database", MetricName.DB_CONNECTIONS_ACTIVE, start) == 100
    assert metric(store, "database", MetricName.DB_CONNECTION_WAIT_MS, start) == 100.8
    assert metric(store, "database", MetricName.DB_QUERIES_PER_S, start) == 199.104
    assert metric(store, "database", MetricName.LATENCY_P99_MS, start) == 20  # queries stay fast
    assert metric(store, "payment-service", MetricName.ERROR_RATE, start) == 0.2008
    assert metric(store, "inventory-service", MetricName.ERROR_RATE, start) == 0.2016
    assert metric(store, "order-service", MetricName.ERROR_RATE, start) == 0.33956352
    before_start = datetime(2026, 12, 3, 10, 15, tzinfo=UTC)
    assert metric(store, "database", MetricName.DB_CONNECTION_UTILISATION, before_start) == 0.35


def test_database_health_is_not_ready_but_alive(outputs):
    store, start = outputs[DB].store, FAULT_START[DB]
    readiness = checks(store, "database", HealthCheckType.READINESS)
    assert {h.status for h in after(readiness, start)} == {HealthStatus.UNHEALTHY}
    assert {h.status for h in before(readiness, start)} == {HealthStatus.HEALTHY}
    assert len(after(readiness, start)) == 21
    # The contradiction a "database is down" reading misses: liveness stays healthy.
    liveness = checks(store, "database", HealthCheckType.LIVENESS)
    assert {h.status for h in liveness} == {HealthStatus.HEALTHY}
    for caller in ("order-service", "payment-service", "inventory-service"):
        on_db = after(checks(store, caller, HealthCheckType.DEPENDENCY, "database"), start)
        assert {h.status for h in on_db} == {HealthStatus.UNHEALTHY}
    for target in ("payment-service", "inventory-service"):
        on_app = after(checks(store, "order-service", HealthCheckType.DEPENDENCY, target), start)
        assert {h.status for h in on_app} == {HealthStatus.DEGRADED}


def test_database_logs_attribute_timeouts_to_the_pool(outputs):
    store = outputs[DB].store
    pool = [e for e in store.log_events if e.error_type == "PoolTimeoutError"]
    assert {e.service_id for e in pool} == {"order-service", "payment-service", "inventory-service"}
    assert {e.attributes.get("dependency") for e in pool} == {"database"}
    assert all(e.level is LogLevel.ERROR for e in pool)
    # The database itself logs no error: the pool, not the engine, is the failure.
    assert not [e for e in store.log_events if e.service_id == "database" and e.error_type]


# --- application latency regression ---------------------------------------------------------


def test_latency_record_and_metrics(outputs):
    record = outputs[LATENCY].ground_truth.propagation
    assert type(record) is LatencyRegressionRecord
    assert (record.component_id, record.added_latency_ms) == ("inventory-service", 300.0)
    store, start = outputs[LATENCY].store, FAULT_START[LATENCY]
    assert metric(store, "inventory-service", MetricName.LATENCY_P50_MS, start) == 340
    assert metric(store, "inventory-service", MetricName.LATENCY_P99_MS, start) == 450
    assert metric(store, "order-service", MetricName.LATENCY_P50_MS, start) == 300  # +0.6 x 300
    assert metric(store, "order-service", MetricName.LATENCY_P99_MS, start) == 630
    # The contradiction to a failure reading: no error rate moves.
    for service in ("inventory-service", "order-service", "payment-service"):
        assert len(set(metric(store, service, MetricName.ERROR_RATE))) == 1


def test_latency_health_and_change_marker(outputs):
    store, start = outputs[LATENCY].store, FAULT_START[LATENCY]
    on_inventory = checks(store, "order-service", HealthCheckType.DEPENDENCY, "inventory-service")
    assert {h.status for h in after(on_inventory, start)} == {HealthStatus.DEGRADED}
    assert len(after(on_inventory, start)) == 20
    degraded = [h for h in store.health_checks if h.status is not HealthStatus.HEALTHY]
    assert {(h.service_id, h.target_service_id) for h in degraded} == {
        ("order-service", "inventory-service")
    }
    (marker,) = [e for e in store.log_events if "change" in e.attributes]
    assert (marker.service_id, marker.level, marker.timestamp) == (
        "inventory-service",
        LogLevel.INFO,
        start,
    )
    assert outputs[LATENCY].ground_truth.evidence_roles[marker.id].value == "root_cause_signal"
    assert not [e for e in store.log_events if e.error_type]  # no errors anywhere


# --- payment service failure ---------------------------------------------------------------


def test_payment_record_and_metrics(outputs):
    record = outputs[PAYMENT].ground_truth.propagation
    assert type(record) is PaymentFailureRecord
    assert (record.component_id, record.error_fraction) == ("payment-service", 0.6)
    store, start = outputs[PAYMENT].store, FAULT_START[PAYMENT]
    assert metric(store, "payment-service", MetricName.ERROR_RATE, start) == 0.6004
    assert metric(store, "order-service", MetricName.ERROR_RATE, start) == 0.18164
    assert set(metric(store, "inventory-service", MetricName.ERROR_RATE)) == {0.002}


def test_payment_errors_are_its_own_and_its_dependencies_are_healthy(outputs):
    store, start = outputs[PAYMENT].store, FAULT_START[PAYMENT]
    own = [e for e in store.log_events if e.error_type == "PaymentProcessingError"]
    assert {e.service_id for e in own} == {"payment-service"}
    assert all("dependency" not in e.attributes for e in own)
    caller = [e for e in store.log_events if e.error_type == "DependencyUnavailableError"]
    assert {(e.service_id, e.attributes["dependency"]) for e in caller} == {
        ("order-service", "payment-service")
    }
    on_payment = checks(store, "order-service", HealthCheckType.DEPENDENCY, "payment-service")
    assert {h.status for h in after(on_payment, start)} == {HealthStatus.UNHEALTHY}
    # The evidence against a database fault: payment's own check on the database stays healthy.
    on_db = checks(store, "payment-service", HealthCheckType.DEPENDENCY, "database")
    assert {h.status for h in on_db} == {HealthStatus.HEALTHY}
    assert {h.status for h in checks(store, "payment-service", HealthCheckType.READINESS)} == {
        HealthStatus.HEALTHY
    }


# --- configurations the planners refuse -----------------------------------------------------


def _with_fault(registry, sid, **changes):
    scenario = registry.get(sid)
    fault = type(scenario.fault).model_validate({**scenario.fault.model_dump(), **changes})
    return scenario.model_copy(update={"fault": fault})


@pytest.mark.parametrize(
    ("sid", "changes", "error", "message"),
    [
        (
            DB,
            {"leaked_connections": 65},
            ScenarioConfigurationError,
            "does not exhaust the pool",
        ),
        (
            LATENCY,
            {"added_latency_ms": 900},
            ScenarioConfigurationError,
            "timeout-inducing regressions are not supported",
        ),
        (
            LATENCY,
            {"component_id": "redis-cache"},
            ScenarioConfigurationError,
            "not an application service",
        ),
        (
            DB,
            {"start_at": datetime(2026, 12, 3, 10, 22, tzinfo=UTC)},
            LogPlanningError,
            "effects must lie on the interval grid",
        ),
        (
            PAYMENT,
            {"start_at": datetime(2026, 12, 3, 10, 31, tzinfo=UTC)},
            LogPlanningError,
            "effects must lie on the interval grid",
        ),
    ],
    ids=[
        "no-exhaustion",
        "latency-reaches-timeout",
        "latency-on-cache",
        "db-off-grid",
        "pay-off-grid",
    ],
)
def test_unsupported_configurations_are_refused(registry, sid, changes, error, message):
    with pytest.raises(error, match=message):
        simulate_scenario(
            scenario=_with_fault(registry, sid, **changes), topology=approved_topology()
        )
