"""Redis outage health-check planner (M8.3): cadence, status matrix, rejections.

Expected timestamps, counts and statuses are written literally here.
"""

import ast
import inspect
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

import sentinelops.simulation.health_specs.planner as planner_module
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.health.generator import generate_health_checks
from sentinelops.simulation.health_specs import errors as errors_module
from sentinelops.simulation.health_specs.errors import HealthPlanningError
from sentinelops.simulation.health_specs.planner import (
    database_readiness,
    plan_cache_outage_health_checks,
)
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect, OverlappingMetricEffectsError
from sentinelops.simulation.metrics.generator import InvalidSamplingIntervalError
from sentinelops.simulation.propagation import compute_redis_outage_propagation
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import ScenarioDefinition
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import resolve_scenario_config

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = REPO_ROOT / "simulation" / "scenarios"
SCENARIO_ID = "redis-outage-protected-fallback-01"
INCIDENT_ID = "INC-AB4B24"
W0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
W1 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
LIVENESS = HealthCheckType.LIVENESS
READINESS = HealthCheckType.READINESS
DEPENDENCY = HealthCheckType.DEPENDENCY
HEALTHY = HealthStatus.HEALTHY
UNHEALTHY = HealthStatus.UNHEALTHY

# (service_id, check_type, target) for the 17 checks at every sampling time.
ALL_CHECKS = {
    ("order-service", "liveness", None),
    ("order-service", "readiness", None),
    ("payment-service", "liveness", None),
    ("payment-service", "readiness", None),
    ("inventory-service", "liveness", None),
    ("inventory-service", "readiness", None),
    ("database", "liveness", None),
    ("database", "readiness", None),
    ("redis-cache", "liveness", None),
    ("redis-cache", "readiness", None),
    ("order-service", "dependency", "payment-service"),  # E1
    ("order-service", "dependency", "inventory-service"),  # E2
    ("order-service", "dependency", "database"),  # E3
    ("payment-service", "dependency", "database"),  # E4
    ("inventory-service", "dependency", "database"),  # E5
    ("inventory-service", "dependency", "redis-cache"),  # E6
    ("order-service", "dependency", "redis-cache"),  # E7
}
OUTAGE_UNHEALTHY = {
    ("redis-cache", "liveness", None),
    ("redis-cache", "readiness", None),
    ("inventory-service", "dependency", "redis-cache"),
    ("order-service", "dependency", "redis-cache"),
}


def at(minutes: float = 0, seconds: float = 0) -> datetime:
    return W0 + timedelta(minutes=minutes, seconds=seconds)


def _scenario(fault: dict | None = None) -> ScenarioDefinition:
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    if fault is None:
        return scenario
    data = scenario.model_dump(mode="json")
    data["fault"] = fault
    return ScenarioDefinition.model_validate_json(json.dumps(data))


def _effects(fault: dict | None = None) -> tuple[MetricEffect, ...]:
    config = resolve_scenario_config(_scenario(fault))
    return compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE).effects


def _replace(effects, service_id, metric, **changes):
    out = []
    for effect in effects:
        if (effect.service_id, effect.metric_name) == (service_id, metric):
            values = effect.model_dump()
            values.update(changes)
            effect = MetricEffect(**values)
        out.append(effect)
    return tuple(out)


@pytest.fixture
def plan(topology):
    def _plan(**overrides):
        arguments = {
            "incident_id": INCIDENT_ID,
            "window_start": W0,
            "window_end": W1,
            "topology": topology,
            "baseline": DEFAULT_HEALTHY_BASELINE,
            "effects": _effects(),
            "sampling_interval": timedelta(minutes=5),
        }
        arguments.update(overrides)
        return plan_cache_outage_health_checks(**arguments)

    return _plan


def _key(spec):
    return (spec.service_id, spec.check_type.value, spec.target_service_id)


def _statuses_at(specs, timestamp):
    return {_key(s): s.status for s in specs if s.timestamp == timestamp}


def _unhealthy_times(specs):
    return sorted({s.timestamp for s in specs if s.status is UNHEALTHY})


# --- Cadence and coverage ---------------------------------------------------------------


def test_fixture_plan_has_25_rounds_of_17_checks(plan):
    specs = plan()

    assert len(specs) == 425
    assert sorted({s.timestamp for s in specs}) == [at(5 * k) for k in range(25)]
    for timestamp in {s.timestamp for s in specs}:
        assert set(_statuses_at(specs, timestamp)) == ALL_CHECKS
        assert sum(1 for s in specs if s.timestamp == timestamp) == 17


def test_window_end_is_sampled_only_on_the_grid(plan):
    off_grid = plan(window_end=at(119, 59), effects=())

    assert max(s.timestamp for s in off_grid) == at(115)
    assert len(off_grid) == 24 * 17


def test_no_dependency_checks_from_database_or_cache(plan):
    for spec in plan():
        if spec.check_type is DEPENDENCY:
            assert spec.service_id not in {"database", "redis-cache"}


# --- Status matrix ------------------------------------------------------------------------


def test_fixture_status_at_10_25_is_all_healthy(plan):
    assert set(_statuses_at(plan(), at(25)).values()) == {HEALTHY}


def test_fixture_status_at_10_30_is_the_outage_matrix(plan):
    statuses = _statuses_at(plan(), at(30))

    assert {key for key, status in statuses.items() if status is UNHEALTHY} == OUTAGE_UNHEALTHY
    assert {key for key, status in statuses.items() if status is HEALTHY} == (
        ALL_CHECKS - OUTAGE_UNHEALTHY
    )


def test_fixture_outage_lasts_to_the_inclusive_window_end(plan):
    specs = plan()

    assert _unhealthy_times(specs) == [at(30 + 5 * k) for k in range(19)]
    assert sum(1 for s in specs if s.status is UNHEALTHY) == 76
    assert sum(1 for s in specs if s.status is HEALTHY) == 349
    assert {_key(s) for s in specs if s.status is UNHEALTHY} == OUTAGE_UNHEALTHY


def test_no_effects_gives_all_healthy(plan):
    specs = plan(effects=())

    assert len(specs) == 425
    assert {s.status for s in specs} == {HEALTHY}


def test_response_times_and_details_are_none(plan):
    for spec in plan():
        assert spec.response_time_ms is None
        assert spec.detail is None


def test_only_healthy_and_unhealthy_statuses_are_used(plan):
    assert {s.status for s in plan()} == {HEALTHY, UNHEALTHY}


# --- Transitions ---------------------------------------------------------------------------


def test_off_grid_onset_switches_at_the_next_sample(plan):
    specs = plan(effects=_effects({"start_at": "2026-12-03T10:32:30Z", "failing_fraction": 1.0}))

    assert set(_statuses_at(specs, at(30)).values()) == {HEALTHY}
    assert _unhealthy_times(specs)[0] == at(35)
    assert _unhealthy_times(specs)[-1] == W1


def test_early_recovery_is_healthy_from_the_next_sample(plan):
    specs = plan(
        effects=_effects(
            {
                "start_at": "2026-12-03T10:30:00Z",
                "end_at": "2026-12-03T11:47:10Z",
                "failing_fraction": 1.0,
            }
        )
    )

    assert _unhealthy_times(specs) == [at(30 + 5 * k) for k in range(16)]  # 10:30-11:45
    assert set(_statuses_at(specs, at(110)).values()) == {HEALTHY}  # 11:50
    assert set(_statuses_at(specs, W1).values()) == {HEALTHY}


def test_end_exactly_on_a_sample_is_healthy_at_that_sample(plan):
    specs = plan(
        effects=_effects(
            {
                "start_at": "2026-12-03T10:30:00Z",
                "end_at": "2026-12-03T11:45:00Z",
                "failing_fraction": 1.0,
            }
        )
    )

    assert _unhealthy_times(specs)[-1] == at(100)  # 11:40
    assert set(_statuses_at(specs, at(105)).values()) == {HEALTHY}  # 11:45


# --- Database readiness from observable utilisation -----------------------------------------


def _with_utilisation(effects, value, start, end=None):
    effects = tuple(
        e
        for e in effects
        if (e.service_id, e.metric_name) != ("database", MetricName.DB_CONNECTION_UTILISATION)
    )
    return (
        *effects,
        MetricEffect(
            service_id="database",
            metric_name=MetricName.DB_CONNECTION_UTILISATION,
            value=value,
            start_at=start,
            end_at=end,
        ),
    )


# The exhaustion rule itself, independent of the redis planner's scope check.
@pytest.mark.parametrize(
    ("utilisation", "expected"),
    [
        (1.0, UNHEALTHY),
        (1, UNHEALTHY),
        (1.5, UNHEALTHY),
        (0.999999, HEALTHY),
        (0.35, HEALTHY),
        (0.0, HEALTHY),
    ],
)
def test_database_readiness_rule_classifies_exhaustion(utilisation, expected):
    assert database_readiness(utilisation) is expected


@pytest.mark.parametrize("utilisation", [True, "1.0", None])
def test_database_readiness_rule_rejects_non_numbers(utilisation):
    with pytest.raises(TypeError):
        database_readiness(utilisation)


def test_planner_feeds_each_sample_utilisation_to_the_readiness_rule(plan, monkeypatch):
    # A spy rule marks 0.6 as "unhealthy", so the planner's use of the active
    # effect (else the baseline) at each sampling time is observable without
    # entering the rejected exhausted state.
    seen = []

    def spy(utilisation):
        seen.append(utilisation)
        return UNHEALTHY if utilisation == 0.6 else HEALTHY

    monkeypatch.setattr(planner_module, "database_readiness", spy)
    specs = plan(effects=_with_utilisation(_effects(), 0.6, at(60), at(70)))

    def readiness(timestamp):
        return _statuses_at(specs, timestamp)[("database", "readiness", None)]

    assert readiness(at(55)) is HEALTHY  # baseline 0.35
    assert readiness(at(60)) is UNHEALTHY
    assert readiness(at(65)) is UNHEALTHY
    assert readiness(at(70)) is HEALTHY  # half-open end
    assert _statuses_at(specs, at(60))[("database", "liveness", None)] is HEALTHY
    assert len(seen) == 25 and seen.count(0.6) == 2 and seen.count(0.35) == 23


@pytest.mark.parametrize("value", [1.0, 1.25])
def test_exhausted_utilisation_effect_is_rejected(plan, value):
    with pytest.raises(HealthPlanningError, match="exhausted pool"):
        plan(effects=_with_utilisation(_effects(), value, at(60), at(70)))


def test_exhausted_utilisation_effect_between_samples_is_rejected(plan):
    # Active only between two sampling times, yet still an exhausted pool.
    with pytest.raises(HealthPlanningError, match="exhausted pool"):
        plan(effects=_with_utilisation(_effects(), 1.0, at(61), at(64)))


@pytest.mark.parametrize("value", [0.48, 0.85, 0.999999])
def test_database_readiness_is_healthy_below_exhaustion(plan, value):
    specs = plan(effects=_with_utilisation(_effects(), value, at(30)))

    assert {s.status for s in specs if _key(s) == ("database", "readiness", None)} == {HEALTHY}


def test_exhausted_baseline_utilisation_is_rejected(plan):
    exhausted = HealthyBaseline(
        profile="exhausted",
        service_metrics={"database": {MetricName.DB_CONNECTION_UTILISATION: 1.0}},
    )
    with pytest.raises(HealthPlanningError, match=r"1\.0 \(baseline\).*exhausted pool"):
        plan(baseline=exhausted, effects=())


def test_database_readiness_needs_a_baseline_utilisation(plan):
    no_database = HealthyBaseline(
        profile="no-database",
        service_metrics={"order-service": {MetricName.REQUEST_RATE_RPS: 120.0}},
    )

    with pytest.raises(HealthPlanningError, match="db_connection_utilisation"):
        plan(baseline=no_database, effects=())


def test_fixture_database_readiness_is_never_unhealthy(plan):
    readiness = [s for s in plan() if _key(s) == ("database", "readiness", None)]

    assert len(readiness) == 25
    assert {s.status for s in readiness} == {HEALTHY}


# --- Rejections ----------------------------------------------------------------------------


@pytest.mark.parametrize("fraction", [0.37, 0.5, 0.999])
def test_partial_outage_is_rejected(plan, fraction):
    effects = _effects({"start_at": "2026-12-03T10:30:00Z", "failing_fraction": fraction})

    with pytest.raises(HealthPlanningError, match="partial cache outage"):
        plan(effects=effects)


def test_different_caller_spans_are_rejected(plan):
    effects = _effects()
    for metric in (
        MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
        MetricName.CACHE_CONNECTION_ERRORS_PER_S,
        MetricName.CACHE_HIT_RATIO,
    ):
        effects = _replace(effects, "order-service", metric, start_at=at(35))

    with pytest.raises(HealthPlanningError, match="share one outage span"):
        plan(effects=effects)


def test_outage_on_only_one_caller_is_rejected(plan):
    effects = tuple(e for e in _effects() if e.service_id != "order-service")

    with pytest.raises(HealthPlanningError, match="every cache caller"):
        plan(effects=effects)


@pytest.mark.parametrize("metric", [MetricName.REQUEST_RATE_RPS, MetricName.ERROR_RATE])
def test_request_and_error_rate_effects_are_rejected(plan, metric):
    effect = MetricEffect(
        service_id="order-service", metric_name=metric, value=0.5, start_at=at(30)
    )

    with pytest.raises(HealthPlanningError, match="not supported"):
        plan(effects=(*_effects(), effect))


@pytest.mark.parametrize(
    ("metric", "changes"),
    [
        (MetricName.CACHE_CONNECTION_ERRORS_PER_S, {"value": 64.0}),
        (MetricName.CACHE_CONNECTION_ERRORS_PER_S, {"start_at": at(31)}),
        (MetricName.CACHE_CONNECTION_ERRORS_PER_S, {"end_at": at(90)}),
        (MetricName.CACHE_HIT_RATIO, {"start_at": at(31)}),
        (MetricName.CACHE_HIT_RATIO, {"end_at": at(90)}),
    ],
    ids=["errors-value", "errors-start", "errors-end", "hit-start", "hit-end"],
)
def test_mismatched_outage_effects_are_rejected(plan, metric, changes):
    effects = _replace(_effects(), "inventory-service", metric, **changes)

    with pytest.raises(HealthPlanningError, match="does not match"):
        plan(effects=effects)


@pytest.mark.parametrize(
    "dropped",
    [
        MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
        MetricName.CACHE_CONNECTION_ERRORS_PER_S,
        MetricName.CACHE_HIT_RATIO,
    ],
)
def test_missing_outage_effect_is_rejected(plan, dropped):
    effects = tuple(
        e for e in _effects() if (e.service_id, e.metric_name) != ("inventory-service", dropped)
    )

    with pytest.raises(HealthPlanningError, match="needs"):
        plan(effects=effects)


def test_zero_fallback_full_outage_is_rejected(plan):
    effects = _replace(
        _effects(), "order-service", MetricName.CACHE_FALLBACK_REQUESTS_PER_S, value=0.0
    )
    effects = _replace(
        effects, "order-service", MetricName.CACHE_CONNECTION_ERRORS_PER_S, value=0.0
    )

    with pytest.raises(HealthPlanningError, match="must show fallback"):
        plan(effects=effects)


def test_duplicate_outage_effects_for_one_service_are_rejected(plan):
    effects = _replace(_effects(), "order-service", MetricName.CACHE_HIT_RATIO, end_at=at(60))
    extra = MetricEffect(
        service_id="order-service",
        metric_name=MetricName.CACHE_HIT_RATIO,
        value=0.0,
        start_at=at(60),
    )

    with pytest.raises(HealthPlanningError, match="more than one"):
        plan(effects=(*effects, extra))


def test_overlapping_effects_are_rejected_by_the_effect_contract(plan):
    extra = MetricEffect(
        service_id="order-service",
        metric_name=MetricName.CACHE_HIT_RATIO,
        value=0.0,
        start_at=at(60),
    )

    with pytest.raises(OverlappingMetricEffectsError):
        plan(effects=(*_effects(), extra))


def test_outage_effects_on_a_non_caller_are_rejected(plan):
    extra = MetricEffect(
        service_id="payment-service",
        metric_name=MetricName.CACHE_HIT_RATIO,
        value=0.0,
        start_at=at(30),
    )

    with pytest.raises(HealthPlanningError, match="every cache caller"):
        plan(effects=(*_effects(), extra))


@pytest.mark.parametrize(
    ("start", "end"),
    [(W0 - timedelta(seconds=1), None), (W1, None), (at(30), W1 + timedelta(seconds=1))],
)
def test_effects_outside_the_window_are_rejected(plan, start, end):
    effect = MetricEffect(
        service_id="database",
        metric_name=MetricName.DB_QUERIES_PER_S,
        value=300.0,
        start_at=start,
        end_at=end,
    )

    with pytest.raises(HealthPlanningError):
        plan(effects=(effect,))


def test_effects_on_unknown_services_are_rejected(plan):
    effect = MetricEffect(
        service_id="billing", metric_name=MetricName.DB_QUERIES_PER_S, value=1.0, start_at=at(30)
    )

    with pytest.raises(HealthPlanningError, match="unknown service"):
        plan(effects=(effect,))


@pytest.mark.parametrize(
    ("start", "end"), [(W1, W0), (W0, W0), (W0, W0 + timedelta(hours=6, seconds=1))]
)
def test_invalid_windows_are_rejected(plan, start, end):
    with pytest.raises(HealthPlanningError):
        plan(window_start=start, window_end=end, effects=())


@pytest.mark.parametrize("interval", [timedelta(0), timedelta(seconds=300, microseconds=5)])
def test_invalid_sampling_intervals_are_rejected(plan, interval):
    with pytest.raises(InvalidSamplingIntervalError):
        plan(sampling_interval=interval)


def test_budget_is_checked_before_any_spec_is_built(plan, monkeypatch):
    def no_specs(**_):
        raise AssertionError("a HealthCheckSpec was built before the budget check")

    monkeypatch.setattr(planner_module, "HealthCheckSpec", no_specs)

    # 6 hours at 30 s: 721 rounds x 17 = 12,257 checks > 9,999.
    with pytest.raises(HealthPlanningError, match="12257 HC evidence IDs"):
        plan(
            window_end=W0 + timedelta(hours=6), effects=(), sampling_interval=timedelta(seconds=30)
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"topology": "topology"},
        {"baseline": {}},
        {"effects": []},
        {"sampling_interval": 300},
    ],
)
def test_argument_types_are_checked(plan, overrides):
    with pytest.raises(TypeError):
        plan(**overrides)


def test_invalid_incident_id_is_rejected(plan):
    with pytest.raises(ValidationError):
        plan(incident_id="INC-xyz")


# --- End to end with the generator ---------------------------------------------------------


def test_planned_specs_pass_the_generator_and_topology_validator(plan, topology):
    results = generate_health_checks(
        incident_id=INCIDENT_ID,
        window_start=W0,
        window_end=W1,
        topology=topology,
        specs=plan(),
    )

    assert len(results) == 425
    assert [r.id for r in results] == [f"{INCIDENT_ID}-HC-{n:04d}" for n in range(1, 426)]


def test_output_does_not_depend_on_effect_order(plan):
    effects = _effects()

    assert plan(effects=effects) == plan(effects=tuple(reversed(effects)))


# --- Leakage and boundaries ----------------------------------------------------------------


def test_no_configuration_values_or_labels_in_specs(plan):
    payload = json.dumps([s.model_dump(mode="json") for s in plan()], sort_keys=True)

    for label in (
        SCENARIO_ID,
        "redis_outage",
        "fallback_protection",
        "failing_fraction",
        "timeout",
        "request_share",
        "hit_ratio",
        "ceiling",
        "propagation",
    ):
        assert label not in payload

    numbers = {
        value
        for s in plan()
        for value in s.model_dump().values()
        if isinstance(value, int | float) and not isinstance(value, bool)
    }
    assert numbers == set()


_MODULES = (planner_module, errors_module)
_FORBIDDEN_IMPORTS = (
    "random",
    "secrets",
    "uuid",
    "sentinelops.simulation.scenarios",
    "sentinelops.simulation.propagation",
    "sentinelops.simulation.ground_truth",
    "sentinelops.simulation.run",
    "sentinelops.simulation.log_specs",
)
_FORBIDDEN_CALLS = {
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("datetime", "today"),
    ("date", "today"),
    ("time", "time"),
    ("uuid", "uuid4"),
    ("uuid", "uuid1"),
    ("os", "urandom"),
}


def _tree(module) -> ast.Module:
    return ast.parse(Path(inspect.getfile(module)).read_text(encoding="utf-8"))


@pytest.mark.parametrize("module", _MODULES, ids=lambda m: m.__name__)
def test_planner_imports_nothing_hidden_or_random(module):
    for node in ast.walk(_tree(module)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            names = [node.module or "", *(f"{node.module}.{a.name}" for a in node.names)]
        for name in names:
            for forbidden in _FORBIDDEN_IMPORTS:
                assert name != forbidden and not name.startswith(f"{forbidden}.")


@pytest.mark.parametrize("module", _MODULES, ids=lambda m: m.__name__)
def test_planner_uses_no_clock_or_randomness(module):
    for node in ast.walk(_tree(module)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) not in _FORBIDDEN_CALLS


def test_planner_never_names_the_fault_or_failing_fraction():
    for node in ast.walk(_tree(planner_module)):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"failing_fraction", "fault"}
        if isinstance(node, ast.Name):
            assert node.id not in {"failing_fraction", "fault"}


def test_planner_signature_takes_observable_inputs_only():
    assert set(inspect.signature(plan_cache_outage_health_checks).parameters) == {
        "incident_id",
        "window_start",
        "window_end",
        "topology",
        "baseline",
        "effects",
        "sampling_interval",
    }


# --- Zero baseline hit ratio (audit correction, 2026-12-12) -----------------------------


def _zero_hit_ratio_inputs(fraction: float):
    """A valid scenario and baseline whose cache edges have a baseline hit ratio of 0.

    Propagation accepts them (G5 holds with database queries 340.8); with h = 0
    the observed hit ratio is (1 - f) x 0 = 0 for every failing fraction.
    """

    data = _scenario().model_dump(mode="json")
    data["edges"] = {
        "E6": {"baseline_cache_hit_ratio": 0.0},
        "E7": {"baseline_cache_hit_ratio": 0.0},
    }
    data["fault"] = {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": fraction}
    scenario = ScenarioDefinition.model_validate_json(json.dumps(data))
    metrics = {
        service: dict(DEFAULT_HEALTHY_BASELINE.metrics_for(service))
        for service in DEFAULT_HEALTHY_BASELINE.service_metrics
    }
    for caller in ("order-service", "inventory-service"):
        metrics[caller][MetricName.CACHE_HIT_RATIO] = 0.0
    metrics["database"][MetricName.DB_QUERIES_PER_S] = 340.8
    baseline = HealthyBaseline(profile="zero-hit-ratio", service_metrics=metrics)
    config = resolve_scenario_config(scenario)
    effects = compute_redis_outage_propagation(config, baseline).effects
    return scenario, baseline, effects


def test_zero_hit_ratio_partial_outage_looks_like_a_full_outage():
    # Precondition: the bypass the audit found. The observable effects of a 50 %
    # outage show hit ratio 0, as a full outage would, but half the fallback.
    _, _, effects = _zero_hit_ratio_inputs(0.5)
    by_key = {(e.service_id, e.metric_name): e.value for e in effects}

    assert by_key[("inventory-service", MetricName.CACHE_HIT_RATIO)] == 0.0
    assert by_key[("inventory-service", MetricName.CACHE_FALLBACK_REQUESTS_PER_S)] == 32.4


@pytest.mark.parametrize("fraction", [0.5, 1.0])
def test_zero_baseline_hit_ratio_is_rejected(plan, fraction):
    _, baseline, effects = _zero_hit_ratio_inputs(fraction)

    with pytest.raises(HealthPlanningError, match="cannot be distinguished"):
        plan(baseline=baseline, effects=effects)


def test_zero_hit_ratio_on_one_caller_is_rejected(plan):
    metrics = {
        service: dict(DEFAULT_HEALTHY_BASELINE.metrics_for(service))
        for service in DEFAULT_HEALTHY_BASELINE.service_metrics
    }
    metrics["order-service"][MetricName.CACHE_HIT_RATIO] = 0.0
    baseline = HealthyBaseline(profile="one-zero", service_metrics=metrics)

    with pytest.raises(HealthPlanningError, match="'order-service' has a baseline"):
        plan(baseline=baseline)


def test_missing_baseline_hit_ratio_is_rejected(plan):
    metrics = {
        service: dict(DEFAULT_HEALTHY_BASELINE.metrics_for(service))
        for service in DEFAULT_HEALTHY_BASELINE.service_metrics
    }
    del metrics["inventory-service"][MetricName.CACHE_HIT_RATIO]
    baseline = HealthyBaseline(profile="no-hit-ratio", service_metrics=metrics)

    with pytest.raises(HealthPlanningError, match="has no 'cache_hit_ratio'"):
        plan(baseline=baseline)


def test_default_baseline_full_outage_is_still_accepted(plan):
    assert DEFAULT_HEALTHY_BASELINE.metrics_for("order-service")[MetricName.CACHE_HIT_RATIO] > 0
    assert DEFAULT_HEALTHY_BASELINE.metrics_for("inventory-service")[MetricName.CACHE_HIT_RATIO] > 0
    assert len(plan()) == 425
