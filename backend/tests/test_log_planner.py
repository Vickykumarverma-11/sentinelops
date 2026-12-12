"""Cache outage log planner (M8.2): accounting, rejections, background, boundaries.

Expected counts are written literally or recomputed here with ``Fraction``.
"""

import ast
import inspect
import json
import math
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from pydantic import ValidationError

import sentinelops.simulation.log_specs.planner as planner_module
from sentinelops.domain.enums import LogLevel
from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.log_specs import accounting, errors, profile, trace
from sentinelops.simulation.log_specs.errors import LogPlanningError
from sentinelops.simulation.log_specs.planner import (
    BACKGROUND_MESSAGE,
    CACHE_ERROR_TYPE,
    FALLBACK_MESSAGE,
    FALLBACK_SUMMARY_MESSAGE,
    RECOVERY_MESSAGE,
    plan_cache_outage_logs,
)
from sentinelops.simulation.log_specs.profile import LOG_PROFILE_V1, LogProfile
from sentinelops.simulation.log_specs.trace import RequestIdentity, trace_id_for
from sentinelops.simulation.logs.generator import generate_log_events
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect, OverlappingMetricEffectsError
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
FALLBACK = MetricName.CACHE_FALLBACK_REQUESTS_PER_S
CACHE_ERRORS = MetricName.CACHE_CONNECTION_ERRORS_PER_S


def at(minutes: float = 0, seconds: float = 0, micros: int = 0) -> datetime:
    return W0 + timedelta(minutes=minutes, seconds=seconds, microseconds=micros)


def _fixture_scenario() -> ScenarioDefinition:
    return load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)


def _propagated_effects(scenario: ScenarioDefinition) -> tuple[MetricEffect, ...]:
    config = resolve_scenario_config(scenario)
    return compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE).effects


def _scenario_with_fault(fault: dict) -> ScenarioDefinition:
    data = _fixture_scenario().model_dump(mode="json")
    data["fault"] = fault
    return ScenarioDefinition.model_validate_json(json.dumps(data))


def _stream_effects(service_id, value, start, end=None, *, errors_value=None, errors_start=None):
    return (
        MetricEffect(
            service_id=service_id, metric_name=FALLBACK, value=value, start_at=start, end_at=end
        ),
        MetricEffect(
            service_id=service_id,
            metric_name=CACHE_ERRORS,
            value=value if errors_value is None else errors_value,
            start_at=start if errors_start is None else errors_start,
            end_at=end,
        ),
    )


@pytest.fixture
def plan(topology):
    def _plan(**overrides):
        arguments = {
            "incident_id": INCIDENT_ID,
            "window_start": W0,
            "window_end": W1,
            "topology": topology,
            "baseline": DEFAULT_HEALTHY_BASELINE,
            "effects": _propagated_effects(_fixture_scenario()),
            "profile": LOG_PROFILE_V1,
            "sampling_interval": timedelta(minutes=5),
        }
        arguments.update(overrides)
        return plan_cache_outage_logs(**arguments)

    return _plan


def _stream_lines(specs, service_id):
    lines = [s for s in specs if s.service_id == service_id and s.error_type == CACHE_ERROR_TYPE]
    individuals = sorted((s for s in lines if s.trace_id is not None), key=lambda s: s.timestamp)
    summaries = sorted((s for s in lines if s.trace_id is None), key=lambda s: s.timestamp)
    return individuals, summaries


def _background(specs, service_id):
    return sorted(
        (s for s in specs if s.service_id == service_id and s.message == BACKGROUND_MESSAGE),
        key=lambda s: s.timestamp,
    )


def _total(specs, service_id) -> int:
    individuals, summaries = _stream_lines(specs, service_id)
    return len(individuals) + sum(s.attributes["occurrences"] for s in summaries)


def _expected_total(value: float, start: datetime, end: datetime) -> int:
    micros = (end - start) // timedelta(microseconds=1)
    return math.ceil(Fraction(repr(value)) * Fraction(micros, 10**6))


# --- The protected fixture: literal values -------------------------------------------


def test_fixture_plan_has_128_lines(plan):
    specs = plan()

    assert len(specs) == 128
    assert sum(1 for s in specs if s.trace_id is not None) == 20
    assert sum(1 for s in specs if s.message == FALLBACK_SUMMARY_MESSAGE) == 36
    assert sum(1 for s in specs if s.message == RECOVERY_MESSAGE) == 0
    assert sum(1 for s in specs if s.message == BACKGROUND_MESSAGE) == 72


@pytest.mark.parametrize(
    ("service_id", "first", "per_interval", "total", "micros"),
    [
        ("inventory-service", 19_430, 19_440, 349_920, [0, 15_432, 30_864, 138_888]),
        ("order-service", 14_390, 14_400, 259_200, [0, 20_833, 41_666, 187_500]),
    ],
)
def test_fixture_stream_accounting(plan, service_id, first, per_interval, total, micros):
    individuals, summaries = _stream_lines(plan(), service_id)

    assert len(individuals) == 10
    assert len(summaries) == 18
    assert summaries[0].attributes["occurrences"] == first
    assert {s.attributes["occurrences"] for s in summaries[1:]} == {per_interval}
    assert _total(plan(), service_id) == total
    assert [
        (individuals[k - 1].timestamp - at(30)) // timedelta(microseconds=1) for k in (1, 2, 3, 10)
    ] == micros


def test_fixture_summary_intervals_are_contiguous_and_cover_the_outage(plan):
    for service_id in ("inventory-service", "order-service"):
        _, summaries = _stream_lines(plan(), service_id)
        starts = [datetime.fromisoformat(s.attributes["interval_start"]) for s in summaries]
        ends = [s.timestamp for s in summaries]

        assert starts[0] == at(30)
        assert ends[-1] == W1
        assert starts[1:] == ends[:-1]
        assert all(b - a == timedelta(minutes=5) for a, b in zip(starts, ends, strict=True))


def test_individual_lines(plan):
    individuals, _ = _stream_lines(plan(), "inventory-service")

    for ordinal, line in enumerate(individuals, start=1):
        assert line.level is LogLevel.WARNING
        assert line.message == FALLBACK_MESSAGE
        assert line.error_type == CACHE_ERROR_TYPE
        assert dict(line.attributes) == {"dependency": "redis-cache", "fallback": "database"}
        assert line.trace_id == trace_id_for(
            RequestIdentity(
                incident_id=INCIDENT_ID,
                origin_service_id="inventory-service",
                target_service_id="redis-cache",
                ordinal=ordinal,
            )
        )


def test_summary_lines_have_no_trace_id(plan):
    _, summaries = _stream_lines(plan(), "order-service")

    for line in summaries:
        assert line.trace_id is None
        assert line.level is LogLevel.WARNING
        assert set(line.attributes) == {"dependency", "fallback", "occurrences", "interval_start"}


def test_trace_ids_are_unique(plan):
    trace_ids = [s.trace_id for s in plan() if s.trace_id is not None]

    assert len(set(trace_ids)) == len(trace_ids) == 20


def test_no_database_or_cache_lines(plan):
    assert {s.service_id for s in plan()} == {
        "order-service",
        "payment-service",
        "inventory-service",
    }


def test_no_pool_timeout_and_no_error_level_lines(plan):
    specs = plan()

    assert all(s.error_type in (None, CACHE_ERROR_TYPE) for s in specs)
    assert not any(s.level in (LogLevel.ERROR, LogLevel.CRITICAL) for s in specs)


# --- Background summaries ------------------------------------------------------------


@pytest.mark.parametrize(
    ("service_id", "requests", "errors_total", "error_counts"),
    [
        ("order-service", 36_000, 1_728, {72}),
        ("payment-service", 10_800, 260, {10, 11}),  # 0.036/s: ceil(259.2) over 2 h
        ("inventory-service", 21_600, 1_037, {43, 44}),  # 0.144/s: ceil(1036.8)
    ],
)
def test_background_counts(plan, service_id, requests, errors_total, error_counts):
    lines = _background(plan(), service_id)

    assert len(lines) == 24
    assert {line.attributes["requests"] for line in lines} == {requests}
    assert sum(line.attributes["errors"] for line in lines) == errors_total
    assert {line.attributes["errors"] for line in lines} == error_counts
    assert [line.timestamp for line in lines] == [at(5 * j) for j in range(1, 25)]


def test_background_lines_carry_no_error_type_or_trace(plan):
    for line in plan():
        if line.message == BACKGROUND_MESSAGE:
            assert line.level is LogLevel.INFO
            assert line.error_type is None
            assert line.trace_id is None
            assert set(line.attributes) == {"requests", "errors", "interval_start"}


def test_background_errors_more_than_requests_are_rejected(topology):
    tiny = HealthyBaseline(
        profile="tiny",
        service_metrics={
            service: {MetricName.REQUEST_RATE_RPS: 0.5, MetricName.ERROR_RATE: 0.9}
            for service in ("order-service", "payment-service", "inventory-service")
        },
    )
    one_second = LogProfile(
        name="one-second", first_n_individual=0, summary_interval_s=1, background_interval_s=1
    )

    with pytest.raises(LogPlanningError, match="would report 1 errors for 0 requests"):
        plan_cache_outage_logs(
            incident_id=INCIDENT_ID,
            window_start=W0,
            window_end=at(0, 20),
            topology=topology,
            baseline=tiny,
            effects=(),
            profile=one_second,
            sampling_interval=timedelta(seconds=1),
        )


def test_background_needs_baseline_rates(plan):
    partial = HealthyBaseline(
        profile="partial",
        service_metrics={
            service: {MetricName.REQUEST_RATE_RPS: 120.0}
            for service in ("order-service", "payment-service", "inventory-service")
        },
    )

    with pytest.raises(LogPlanningError, match="has no 'error_rate'"):
        plan(baseline=partial, effects=())


# --- Partial outages and early recovery ------------------------------------------------


@pytest.mark.parametrize("fraction", [0.37, 0.5, 1 / 3, 1.0])
def test_partial_outage_uses_the_effect_value_once(plan, fraction):
    effects = _propagated_effects(
        _scenario_with_fault({"start_at": "2026-12-03T10:30:00Z", "failing_fraction": fraction})
    )
    value = next(
        e.value
        for e in effects
        if e.service_id == "inventory-service" and e.metric_name is FALLBACK
    )
    specs = plan(effects=effects)

    assert _total(specs, "inventory-service") == _expected_total(value, at(30), W1)
    if fraction < 1:
        twice = math.ceil(Fraction(repr(value)) * Fraction(repr(fraction)) * 5400)
        assert _total(specs, "inventory-service") != twice


def test_off_grid_start_and_early_recovery(plan):
    effects = _propagated_effects(
        _scenario_with_fault(
            {
                "start_at": "2026-12-03T10:32:30Z",
                "end_at": "2026-12-03T11:47:10Z",
                "failing_fraction": 0.37,
            }
        )
    )
    specs = plan(effects=effects)
    individuals, summaries = _stream_lines(specs, "inventory-service")

    assert individuals[0].timestamp == at(32, 30)
    assert summaries[0].attributes["interval_start"] == "2026-12-03T10:32:30.000000Z"
    assert summaries[0].timestamp == at(35)
    assert summaries[0].attributes["occurrences"] == 3_597 - 10
    assert summaries[1].attributes["occurrences"] == 7_193
    assert summaries[2].attributes["occurrences"] == 7_192
    assert summaries[-1].attributes["interval_start"] == "2026-12-03T11:45:00.000000Z"
    assert summaries[-1].timestamp == at(107, 10)
    assert _total(specs, "inventory-service") == _expected_total(23.976, at(32, 30), at(107, 10))

    recoveries = [s for s in specs if s.message == RECOVERY_MESSAGE]
    assert sorted((s.service_id, s.timestamp) for s in recoveries) == [
        ("inventory-service", at(107, 10)),
        ("order-service", at(107, 10)),
    ]
    assert all(s.level is LogLevel.INFO and s.error_type is None for s in recoveries)
    assert all(dict(s.attributes) == {"dependency": "redis-cache"} for s in recoveries)


def test_fault_to_window_end_has_no_recovery(plan):
    assert not [s for s in plan() if s.message == RECOVERY_MESSAGE]


def test_effect_ending_exactly_at_window_end_has_no_recovery(plan):
    specs = plan(effects=_stream_effects("order-service", 48.0, at(30), W1))

    assert not [s for s in specs if s.message == RECOVERY_MESSAGE]
    assert _total(specs, "order-service") == 259_200


def test_individual_count_capped_by_total(plan):
    specs = plan(effects=_stream_effects("order-service", 0.01, at(30), at(35)))
    individuals, summaries = _stream_lines(specs, "order-service")

    assert len(individuals) == 3  # ceil(0.01 x 300)
    assert summaries == []


def test_first_n_zero_gives_summaries_only(plan):
    summaries_only = LogProfile(
        name="summaries-only",
        first_n_individual=0,
        summary_interval_s=300,
        background_interval_s=300,
    )
    specs = plan(profile=summaries_only)
    individuals, summaries = _stream_lines(specs, "inventory-service")

    assert individuals == []
    assert summaries[0].attributes["occurrences"] == 19_440
    assert _total(specs, "inventory-service") == 349_920


def test_ordinals_continue_across_intervals_and_empty_remainders_are_skipped(plan):
    # 0.02/s gives 6 occurrences per interval: interval 1 is all individual (no
    # summary); ordinals 7-10 fall in interval 2, whose summary reports 2.
    specs = plan(effects=_stream_effects("order-service", 0.02, at(30), at(45)))
    individuals, summaries = _stream_lines(specs, "order-service")

    assert len(individuals) == 10
    assert [individual.timestamp for individual in individuals[6:]] == [
        at(35),
        at(35, 50),
        at(36, 40),
        at(37, 30),
    ]
    assert [(s.timestamp, s.attributes["occurrences"]) for s in summaries] == [
        (at(40), 2),
        (at(45), 6),
    ]
    assert _total(specs, "order-service") == 18


@pytest.mark.parametrize(
    ("value", "start", "end"),
    [
        (64.8, at(30), None),
        (23.976, at(32, 30), at(107, 10)),
        (21.599999999999998, at(3, 0, 7), at(119, 59, 999_999)),
        (0.01, at(0), at(0, 1)),
        (0.0, at(30), None),
    ],
)
def test_individuals_plus_summaries_equal_the_authoritative_count(plan, value, start, end):
    specs = plan(effects=_stream_effects("inventory-service", value, start, end))
    individuals, summaries = _stream_lines(specs, "inventory-service")
    span_end = W1 if end is None else end
    rate = Fraction(repr(value))

    def n(t):
        return math.ceil(rate * Fraction((t - start) // timedelta(microseconds=1), 10**6))

    assert _total(specs, "inventory-service") == n(span_end)
    for summary in summaries:
        a = datetime.fromisoformat(summary.attributes["interval_start"])
        b = summary.timestamp
        inside = sum(1 for i in individuals if a <= i.timestamp < b)
        assert inside + summary.attributes["occurrences"] == n(b) - n(a)


def test_output_does_not_depend_on_effect_order(plan, topology):
    effects = _propagated_effects(_fixture_scenario())

    def generated(specs):
        events = generate_log_events(
            incident_id=INCIDENT_ID,
            window_start=W0,
            window_end=W1,
            topology=topology,
            specs=specs,
        )
        return [event.model_dump_json() for event in events]

    assert generated(plan(effects=effects)) == generated(plan(effects=tuple(reversed(effects))))


# --- High-rate guard --------------------------------------------------------------------


def test_rate_at_one_million_is_accepted(plan):
    specs = plan(effects=_stream_effects("order-service", 1_000_000, at(30), at(30, 1)))
    individuals, summaries = _stream_lines(specs, "order-service")

    assert [i.timestamp for i in individuals] == [at(30, 0, k) for k in range(10)]
    assert summaries[0].attributes["occurrences"] == 1_000_000 - 10


def test_rate_above_one_million_is_rejected(plan):
    with pytest.raises(LogPlanningError, match="1000001.0 per second exceeds"):
        plan(effects=_stream_effects("order-service", 1_000_001, at(30), at(30, 1)))


# --- Rejected effects ------------------------------------------------------------------


@pytest.mark.parametrize("metric", [MetricName.REQUEST_RATE_RPS, MetricName.ERROR_RATE])
def test_request_and_error_rate_effects_are_rejected(plan, metric):
    effect = MetricEffect(
        service_id="order-service", metric_name=metric, value=0.5, start_at=at(30)
    )

    with pytest.raises(LogPlanningError, match="not supported"):
        plan(effects=(effect,))


def test_multiple_fallback_effects_for_one_service_are_rejected(plan):
    effects = (
        *_stream_effects("order-service", 48.0, at(30), at(60)),
        *_stream_effects("order-service", 24.0, at(60)),
    )

    with pytest.raises(LogPlanningError, match="more than one"):
        plan(effects=effects)


def test_overlapping_effects_are_rejected_by_the_effect_contract(plan):
    effects = (
        *_stream_effects("order-service", 48.0, at(30)),
        *_stream_effects("order-service", 24.0, at(60)),
    )

    with pytest.raises(OverlappingMetricEffectsError):
        plan(effects=effects)


@pytest.mark.parametrize(
    "effects",
    [
        _stream_effects("order-service", 48.0, at(30))[:1],
        _stream_effects("order-service", 48.0, at(30))[1:],
        _stream_effects("order-service", 48.0, at(30), errors_value=47.9),
        _stream_effects("order-service", 48.0, at(30), errors_start=at(31)),
        (
            MetricEffect(
                service_id="order-service",
                metric_name=FALLBACK,
                value=48.0,
                start_at=at(30),
                end_at=at(60),
            ),
            MetricEffect(
                service_id="order-service",
                metric_name=CACHE_ERRORS,
                value=48.0,
                start_at=at(30),
                end_at=at(61),
            ),
        ),
    ],
    ids=["fallback-only", "errors-only", "value", "start", "end"],
)
def test_mismatched_cache_error_and_fallback_effects_are_rejected(plan, effects):
    with pytest.raises(LogPlanningError):
        plan(effects=effects)


@pytest.mark.parametrize("service_id", ["database", "redis-cache", "payment-service", "billing"])
def test_fallback_effects_need_a_cache_caller_in_the_topology(plan, service_id):
    with pytest.raises(LogPlanningError):
        plan(effects=_stream_effects(service_id, 1.0, at(30)))


def test_non_zero_baseline_fallback_is_rejected(plan):
    metrics = {
        service: dict(DEFAULT_HEALTHY_BASELINE.metrics_for(service))
        for service in DEFAULT_HEALTHY_BASELINE.service_metrics
    }
    metrics["order-service"][FALLBACK] = 1.0
    metrics["order-service"][CACHE_ERRORS] = 1.0
    baseline = HealthyBaseline(profile="noisy", service_metrics=metrics)

    with pytest.raises(LogPlanningError, match="must be 0"):
        plan(baseline=baseline)


@pytest.mark.parametrize(
    ("start", "end"),
    [(W0 - timedelta(seconds=1), None), (W1, None), (at(30), W1 + timedelta(seconds=1))],
)
def test_effects_outside_the_window_are_rejected(plan, start, end):
    with pytest.raises(LogPlanningError):
        plan(effects=_stream_effects("order-service", 48.0, start, end))


# --- Budget and argument checks ---------------------------------------------------------


def test_budget_is_checked_before_any_spec_is_built(plan, monkeypatch):
    big = LogProfile(
        name="big", first_n_individual=9_999, summary_interval_s=300, background_interval_s=300
    )

    def no_specs(**_):
        raise AssertionError("a LogEventSpec was constructed before the budget check")

    monkeypatch.setattr(planner_module, "LogEventSpec", no_specs)

    with pytest.raises(LogPlanningError, match="LOG evidence IDs; the limit is 9999"):
        plan(profile=big)


def test_profile_intervals_must_be_multiples_of_sampling(plan):
    with pytest.raises(LogPlanningError, match="not a whole multiple"):
        plan(sampling_interval=timedelta(seconds=280))


@pytest.mark.parametrize(
    ("start", "end"), [(W1, W0), (W0, W0), (W0, W0 + timedelta(hours=6, seconds=1))]
)
def test_invalid_windows_are_rejected(plan, start, end):
    with pytest.raises(LogPlanningError):
        plan(window_start=start, window_end=end, effects=())


@pytest.mark.parametrize(
    "overrides",
    [
        {"topology": "topology"},
        {"baseline": {}},
        {"profile": LOG_PROFILE_V1.model_dump()},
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


# --- L7: no configuration values or labels in log content --------------------------------


def test_no_configuration_values_or_labels_in_lines(plan):
    scenario = _fixture_scenario()
    config = resolve_scenario_config(scenario)
    payload = json.dumps([s.model_dump(mode="json") for s in plan()], sort_keys=True)

    for label in (
        scenario.scenario_id,
        "redis_outage",
        "fallback_protection",
        "failing_fraction",
        "timeout",
        "request_share",
        "hit_ratio",
        "ceiling",
    ):
        assert label not in payload

    configured = {edge.timeout_ms for edge in config.edges.values()}
    configured |= {config.fallback_protection.db_connection_utilisation_ceiling}
    numbers = {
        value
        for s in plan()
        for value in s.attributes.values()
        if isinstance(value, int | float) and not isinstance(value, bool)
    }
    # Precondition: no legitimately derived count happens to equal a configured value.
    assert numbers.isdisjoint(configured)


# --- Static boundary and determinism checks (T1/T5-style) --------------------------------

_LOG_SPEC_MODULES = (accounting, errors, planner_module, profile, trace)
_FORBIDDEN_IMPORTS = (
    "random",
    "secrets",
    "uuid",
    "sentinelops.simulation.scenarios",
    "sentinelops.simulation.propagation",
    "sentinelops.simulation.ground_truth",
    "sentinelops.simulation.run",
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


def _imports(module) -> list[str]:
    names: list[str] = []
    package = module.__package__ or ""

    for node in ast.walk(_tree(module)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package.rsplit(".", node.level - 1)[0]
                base = f"{parent}.{base}" if base else parent
            names.append(base)
            names.extend(f"{base}.{alias.name}" for alias in node.names)

    return names


@pytest.mark.parametrize("module", _LOG_SPEC_MODULES, ids=lambda m: m.__name__)
@pytest.mark.parametrize("forbidden", _FORBIDDEN_IMPORTS)
def test_log_specs_do_not_import_hidden_or_random_modules(module, forbidden):
    for name in _imports(module):
        assert name != forbidden and not name.startswith(f"{forbidden}.")


@pytest.mark.parametrize("module", _LOG_SPEC_MODULES, ids=lambda m: m.__name__)
def test_log_specs_use_no_clock_or_randomness(module):
    for node in ast.walk(_tree(module)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) not in _FORBIDDEN_CALLS


@pytest.mark.parametrize("module", _LOG_SPEC_MODULES, ids=lambda m: m.__name__)
def test_log_specs_never_name_the_failing_fraction(module):
    for node in ast.walk(_tree(module)):
        if isinstance(node, ast.Name | ast.arg):
            assert getattr(node, "id", getattr(node, "arg", None)) != "failing_fraction"
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"failing_fraction", "fault"}


def test_planner_signature_takes_observable_inputs_only():
    parameters = set(inspect.signature(plan_cache_outage_logs).parameters)

    assert parameters == {
        "incident_id",
        "window_start",
        "window_end",
        "topology",
        "baseline",
        "effects",
        "profile",
        "sampling_interval",
    }
