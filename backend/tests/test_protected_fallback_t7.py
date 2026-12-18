"""T7: protected redis fallback acceptance tests (ADR-013 M7 Stage 4).

DOMAIN_MODEL.md §3.5 names test T7 for the protected-fallback redis scenario.
This module is that spec-named acceptance test. ``test_propagation.py`` (Stage 3)
checks the propagation arithmetic and exact values at chosen sample times; these
tests instead assert the §3.5 *properties* over every sample of the run produced
from the real fixture, with nothing about the scenario written into the test:

- T7.1  database query rate and active connections are higher during the outage
        than in every pre-fault sample;
- T7.2  every database utilisation sample is at or below the configured ceiling
        and below 1.0;
- T7.3  **deferred** (ADR-013 D31): no ``PoolTimeoutError`` logs and database
        readiness never unhealthy need log and health-check generation, which
        do not exist yet. No placeholder test is written;
- T7.4  every cache caller reports fallback requests in every outage sample;
- T7.5  the hidden ``PropagationRecord`` shows added load and a peak within the
        ceiling;
- T7.6  a scenario whose ceiling is below the computed peak is rejected.

Also, per the approved Stage 4 decisions: the hidden record must agree with what
the observable snapshots show, two runs give equal output, and the observable
snapshots carry no scenario labels or the ceiling.

Decisions applied (Stage 4 plan, approved 2026-12-06):

- the incident ID is ``generate_incident_id(scenario_id, seed)`` (DOMAIN_MODEL §5.3);
- "pre-incident samples" are the samples inside the incident window before the
  resolved ``fault.start_at``. Using the hidden fault start here is legitimate:
  this is a test with ground-truth access, not the evidence validator (D24);
- the ceiling is always read from the resolved configuration, never written here;
- cache callers are derived from the topology, never listed by service ID.
"""

import json
import math
from fractions import Fraction
from pathlib import Path

import pytest

from sentinelops.domain.enums import DependencyKind, ServiceKind
from sentinelops.domain.identifiers import generate_incident_id
from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.generator import generate_metric_snapshots
from sentinelops.simulation.propagation import compute_redis_outage_propagation
from sentinelops.simulation.scenarios.config import ScenarioConfigurationError
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import FaultCategory
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import resolve_scenario_config

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = REPO_ROOT / "simulation" / "scenarios"
REDIS_FIXTURE = SCENARIOS_DIR / "redis_outage_protected_fallback" / "scenario.json"
SCENARIO_ID = "redis-outage-protected-fallback-01"

DATABASE_KIND = ServiceKind.DATABASE

# Label values that must never appear in observable output. Written literally so
# the test does not depend on the hidden modules it guards (ADR-013 D25 lists).
EVIDENCE_ROLE_VALUES = (
    "root_cause_signal",
    "propagated_symptom",
    "background_noise",
    "misleading",
    "adversarial",
)
EXPECTED_OUTCOME_VALUES = ("diagnose", "abstain")
FAULT_CATEGORY_VALUES = (
    "database_connection_exhaustion",
    "redis_outage",
    "payment_service_failure",
    "application_latency_regression",
)
CONFIGURATION_KEYS = ("fallback_protection", "failing_fraction")


# --- Pipeline (test-only; no production runner, decision 1) -------------------------


def _run(topology, scenarios_dir: Path = SCENARIOS_DIR, baseline=DEFAULT_HEALTHY_BASELINE):
    """Load, resolve, propagate and generate the protected redis scenario.

    Returns the scenario, its resolved configuration, the propagation result
    (effects + hidden record) and the observable snapshots.
    """

    scenario = load_scenarios(scenarios_dir, ScenarioRegistry()).get(SCENARIO_ID)
    config = resolve_scenario_config(scenario)
    result = compute_redis_outage_propagation(config, baseline)
    snapshots = generate_metric_snapshots(
        incident_id=generate_incident_id(scenario.scenario_id, scenario.seed),
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        baseline=baseline,
        effects=result.effects,
    )
    return scenario, config, result, snapshots


@pytest.fixture
def run(topology):
    return _run(topology)


def _database_ids(topology) -> list[str]:
    ids = sorted(s.id for s in topology.services if s.kind is DATABASE_KIND)
    assert ids, "the topology has no database service"
    return ids


def _cache_callers(topology) -> list[str]:
    """Application services with at least one cache dependency (D5), from the topology."""

    callers = sorted(
        service.id
        for service in topology.services
        if service.kind is ServiceKind.APPLICATION
        and any(d.kind is DependencyKind.CACHE for d in topology.dependencies_of(service.id))
    )
    assert callers, "the topology has no cache caller"
    return callers


def _non_cache_applications(topology) -> list[str]:
    return sorted(
        service.id
        for service in topology.services
        if service.kind is ServiceKind.APPLICATION and service.id not in _cache_callers(topology)
    )


def _split(snapshots, service_id: str, fault_start):
    """(pre-fault, outage) value mappings for one service, both non-empty."""

    own = [s for s in snapshots if s.service_id == service_id]
    pre = [s.values for s in own if s.timestamp < fault_start]
    outage = [s.values for s in own if s.timestamp >= fault_start]
    assert pre, f"no pre-fault samples for {service_id}"
    assert outage, f"no outage samples for {service_id}"
    return pre, outage


# --- Sample sets --------------------------------------------------------------------


def test_incident_id_is_derived_from_scenario_id_and_seed(run):
    scenario, _, _, snapshots = run
    expected = generate_incident_id(scenario.scenario_id, scenario.seed)

    assert {s.incident_id for s in snapshots} == {expected}


def test_pre_fault_and_outage_sample_sets_are_non_empty_and_cover_the_window(run, topology):
    _, config, _, snapshots = run
    times = sorted({s.timestamp for s in snapshots})

    assert times[0] == config.window_start
    # The inclusive final sample at window_end belongs to the outage (G3).
    assert times[-1] == config.window_end
    assert config.fault.end_at == config.window_end

    for database in _database_ids(topology):
        pre, outage = _split(snapshots, database, config.fault.start_at)
        assert len(pre) + len(outage) == len(times)


# --- T7.1 ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "metric", [MetricName.DB_QUERIES_PER_S, MetricName.DB_CONNECTIONS_ACTIVE], ids=str
)
def test_t7_1_database_load_is_higher_in_every_outage_sample(run, topology, metric):
    _, config, _, snapshots = run

    for database in _database_ids(topology):
        pre, outage = _split(snapshots, database, config.fault.start_at)
        highest_before = max(values[metric] for values in pre)

        for values in outage:
            assert values[metric] > highest_before


# --- T7.2 ---------------------------------------------------------------------------


def test_t7_2_every_utilisation_sample_is_within_the_ceiling_and_below_one(run, topology):
    _, config, _, snapshots = run
    ceiling = config.fallback_protection.db_connection_utilisation_ceiling

    assert config.fallback_protection.enabled
    assert ceiling is not None

    databases = _database_ids(topology)
    samples = [
        s.values[MetricName.DB_CONNECTION_UTILISATION]
        for s in snapshots
        if s.service_id in databases
    ]
    assert samples

    for utilisation in samples:
        assert utilisation <= ceiling
        assert utilisation < 1.0


def _scenarios_dir_with(tmp_path: Path, change) -> Path:
    """A scenario directory holding only a modified copy of the protected fixture."""

    data = json.loads(REDIS_FIXTURE.read_text(encoding="utf-8"))
    change(data)
    target = tmp_path / "scenarios" / "redis_outage_protected_fallback"
    target.mkdir(parents=True)
    (target / "scenario.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return tmp_path / "scenarios"


def _baseline_with_pool(connections_max: int) -> HealthyBaseline:
    """The default baseline with a different pool size (G5 requires them to match)."""

    service_metrics = {
        service_id: dict(metrics)
        for service_id, metrics in DEFAULT_HEALTHY_BASELINE.service_metrics.items()
    }
    database = service_metrics["database"]
    database[MetricName.DB_CONNECTIONS_MAX] = float(connections_max)
    database[MetricName.DB_CONNECTION_UTILISATION] = (
        database[MetricName.DB_CONNECTIONS_ACTIVE] / connections_max
    )
    return HealthyBaseline(profile="t7-pool-baseline", service_metrics=service_metrics)


def test_t7_2_a_run_reaching_full_utilisation_is_rejected(run, topology, tmp_path):
    """Utilisation < 1.0 holds because a pool at its limit is rejected (G6).

    The pool is sized to the protected run's peak active connections as observed
    in its snapshots (not taken from the hidden record), so the peak would be
    exactly 100 %. The ceiling is lifted so only the pool limit can reject it.
    Run through the loader, resolver and propagation path.
    """

    _, _, _, snapshots = run
    databases = _database_ids(topology)
    observed_peak = max(
        s.values[MetricName.DB_CONNECTIONS_ACTIVE] for s in snapshots if s.service_id in databases
    )
    peak_active = int(observed_peak)
    assert peak_active == observed_peak, "active connections are whole numbers"

    def full_pool(data: dict) -> None:
        data["resources"] = {"database": {"db_connections_max": peak_active}}
        data["fallback_protection"] = {"enabled": False}

    scenarios_dir = _scenarios_dir_with(tmp_path, full_pool)

    with pytest.raises(ScenarioConfigurationError, match="reach db_connections_max"):
        _run(topology, scenarios_dir, _baseline_with_pool(peak_active))


# --- T7.4 ---------------------------------------------------------------------------


def test_t7_4_every_cache_caller_falls_back_in_every_outage_sample(run, topology):
    _, config, _, snapshots = run

    for caller in _cache_callers(topology):
        _, outage = _split(snapshots, caller, config.fault.start_at)

        for values in outage:
            assert values[MetricName.CACHE_FALLBACK_REQUESTS_PER_S] > 0


def test_t7_4_services_without_a_cache_dependency_report_no_fallback_metric(run, topology):
    _, _, _, snapshots = run
    without_cache = _non_cache_applications(topology)

    # In the approved topology this is payment-service (D5).
    assert without_cache == ["payment-service"]

    for service_id in without_cache:
        own = [s for s in snapshots if s.service_id == service_id]
        assert own, f"{service_id} reports no snapshots"
        for snapshot in own:
            assert MetricName.CACHE_FALLBACK_REQUESTS_PER_S not in snapshot.values


# --- T7.5 ---------------------------------------------------------------------------


def test_t7_5_hidden_record_shows_added_load_within_the_ceiling(run):
    _, config, result, _ = run
    record = result.record
    ceiling = config.fallback_protection.db_connection_utilisation_ceiling

    assert record.added_db_queries_per_s > 0
    assert record.added_db_connections_active > 0
    assert record.db_connection_utilisation_ceiling == ceiling
    assert record.peak_db_connection_utilisation <= ceiling
    assert record.peak_db_connection_utilisation < 1.0
    assert all(edge.fallback_requests_per_s > 0 for edge in record.edges.values())


# --- T7.6 ---------------------------------------------------------------------------


def test_t7_6_scenario_with_ceiling_below_the_peak_is_rejected(run, topology, tmp_path):
    _, _, result, _ = run
    peak = result.record.peak_db_connection_utilisation
    below_peak = math.nextafter(peak, 0.0)

    def lower_ceiling(data: dict) -> None:
        data["fallback_protection"]["db_connection_utilisation_ceiling"] = below_peak

    scenarios_dir = _scenarios_dir_with(tmp_path, lower_ceiling)

    with pytest.raises(ScenarioConfigurationError) as raised:
        _run(topology, scenarios_dir)

    # The reject-don't-clamp check in propagation reports the computed peak (R11).
    message = str(raised.value)
    assert f"peak db_connection_utilisation {peak} exceeds the configured ceiling" in message
    assert repr(below_peak) in message


def test_t7_6_scenario_with_ceiling_equal_to_the_peak_is_accepted(run, topology, tmp_path):
    _, _, result, _ = run
    peak = result.record.peak_db_connection_utilisation

    def ceiling_at_peak(data: dict) -> None:
        data["fallback_protection"]["db_connection_utilisation_ceiling"] = peak

    _, config, accepted, snapshots = _run(topology, _scenarios_dir_with(tmp_path, ceiling_at_peak))
    ceiling = config.fallback_protection.db_connection_utilisation_ceiling

    assert ceiling == peak
    assert accepted.record.peak_db_connection_utilisation == peak
    assert accepted.record.db_connection_utilisation_ceiling == peak

    # T7.2 at the boundary: the observed samples reach the ceiling, never exceed it.
    databases = _database_ids(topology)
    utilisation = [
        s.values[MetricName.DB_CONNECTION_UTILISATION]
        for s in snapshots
        if s.service_id in databases
    ]
    assert utilisation
    for value in utilisation:
        assert value <= ceiling
    assert max(utilisation) == ceiling


# --- Record versus observation (decision 5) ----------------------------------------


def _exact(value: float) -> Fraction:
    """Shortest-decimal exact value, as in propagation (G7)."""

    return Fraction(repr(value))


def test_observed_query_increase_equals_the_recorded_added_load(run, topology):
    _, config, result, snapshots = run

    for database in _database_ids(topology):
        pre, outage = _split(snapshots, database, config.fault.start_at)
        before = {_exact(values[MetricName.DB_QUERIES_PER_S]) for values in pre}
        assert len(before) == 1  # flat healthy baseline before the fault
        (baseline_queries,) = before

        for values in outage:
            increase = _exact(values[MetricName.DB_QUERIES_PER_S]) - baseline_queries
            assert increase == _exact(result.record.added_db_queries_per_s)


def test_observed_connection_increase_equals_the_recorded_added_connections(run, topology):
    _, config, result, snapshots = run

    for database in _database_ids(topology):
        pre, outage = _split(snapshots, database, config.fault.start_at)
        (baseline_active,) = {values[MetricName.DB_CONNECTIONS_ACTIVE] for values in pre}

        for values in outage:
            increase = values[MetricName.DB_CONNECTIONS_ACTIVE] - baseline_active
            assert increase == result.record.added_db_connections_active


def test_maximum_observed_utilisation_equals_the_recorded_peak(run, topology):
    _, _, result, snapshots = run
    databases = _database_ids(topology)
    observed = max(
        s.values[MetricName.DB_CONNECTION_UTILISATION]
        for s in snapshots
        if s.service_id in databases
    )

    assert observed == result.record.peak_db_connection_utilisation


# --- Determinism --------------------------------------------------------------------


def test_two_runs_give_equal_snapshots_and_records(topology):
    _, _, first_result, first_snapshots = _run(topology)
    _, _, second_result, second_snapshots = _run(topology)

    assert first_snapshots == second_snapshots
    assert [s.model_dump_json() for s in first_snapshots] == [
        s.model_dump_json() for s in second_snapshots
    ]
    assert first_result.record == second_result.record
    assert first_result.record.model_dump_json() == second_result.record.model_dump_json()


# --- Narrow content leakage (decision 4) -------------------------------------------


def test_fault_category_list_matches_the_enum():
    assert set(FAULT_CATEGORY_VALUES) == {category.value for category in FaultCategory}


def _observable_payload(snapshots) -> str:
    """The serialized observable snapshots, as an investigator tool would see them."""

    return "\n".join(s.model_dump_json() for s in snapshots)


def _forbidden_labels(scenario) -> tuple[str, ...]:
    """Every label the observable snapshots must not contain."""

    return (
        scenario.scenario_id,
        *FAULT_CATEGORY_VALUES,
        *CONFIGURATION_KEYS,
        *EVIDENCE_ROLE_VALUES,
        *EXPECTED_OUTCOME_VALUES,
    )


def _find_labels(payload: str, forbidden) -> list[str]:
    """The forbidden labels that occur in the payload, in the order given."""

    return [label for label in forbidden if label in payload]


def test_observable_snapshots_carry_no_scenario_labels(run):
    scenario, _, _, snapshots = run

    exposed = _find_labels(_observable_payload(snapshots), _forbidden_labels(scenario))

    assert exposed == [], f"observable snapshots expose {exposed!r}"


def test_leakage_check_detects_a_planted_label(run):
    """Self-test of the shared scan used by the leakage test above.

    The expected label set is written out here on purpose, independently of the
    module constants: if a label is dropped from the scan's list, the set
    comparison fails. Each label is then planted on its own in the real payload,
    and the shared helper must report it, so a broken helper fails too.
    """

    scenario, _, _, snapshots = run
    payload = _observable_payload(snapshots)
    forbidden = _forbidden_labels(scenario)
    expected = {
        scenario.scenario_id,
        *(category.value for category in FaultCategory),
        "fallback_protection",
        "failing_fraction",
        "root_cause_signal",
        "propagated_symptom",
        "background_noise",
        "misleading",
        "adversarial",
        "diagnose",
        "abstain",
    }

    assert set(forbidden) == expected
    assert len(forbidden) == len(expected), "a label is listed twice"
    assert _find_labels(payload, forbidden) == []

    for label in sorted(expected):
        planted = payload + "\n" + json.dumps({"note": label})
        assert _find_labels(planted, forbidden) == [label], f"scan missed planted {label!r}"


def test_observable_snapshots_do_not_report_the_configured_ceiling(run):
    """No observable metric value equals the configured fallback ceiling.

    A narrow, value-based check on the real fixture, not a general leakage
    guarantee (that is T3). It catches the ceiling copied into a metric, and a
    utilisation clamped to the ceiling instead of rejected (ADR-004 R1). It does
    not exclude utilisation, because that is where a clamp would show.

    Equal floats say nothing about where a value came from, so the
    preconditions first rule out the two legitimate ways the ceiling could
    appear: a peak exactly at the ceiling (accepted, see T7.6) and a healthy
    baseline value that happens to equal it.
    """

    _, config, result, snapshots = run
    ceiling = config.fallback_protection.db_connection_utilisation_ceiling
    assert ceiling is not None

    assert result.record.peak_db_connection_utilisation != ceiling, (
        "precondition failed: the fixture's peak utilisation equals its ceiling, "
        "so a metric equal to the ceiling would be legitimate, not a leak"
    )
    baseline_values = {
        value
        for metrics in DEFAULT_HEALTHY_BASELINE.service_metrics.values()
        for value in metrics.values()
    }
    assert ceiling not in baseline_values, (
        "precondition failed: the ceiling equals a healthy baseline value, so a "
        "metric equal to the ceiling would be legitimate, not a leak"
    )

    for snapshot in snapshots:
        assert ceiling not in snapshot.values.values(), (
            f"{snapshot.service_id} at {snapshot.timestamp} reports the configured "
            f"ceiling {ceiling} as a metric value"
        )


# --- Regression: fixtures -----------------------------------------------------------


def test_exactly_the_four_scenario_fixtures_are_loaded():
    # S11 added the latency and payment fixtures (one per approved category).
    scenarios = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).all()

    assert [s.scenario_id for s in scenarios] == [
        "application-latency-regression-01",
        "database-connection-exhaustion-01",
        "payment-service-failure-01",
        SCENARIO_ID,
    ]
