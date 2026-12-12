"""End-to-end cache outage run and the SimulationRun boundary (M8.2).

Covers the pipeline on the real fixture, T7.3 (now possible: no
``PoolTimeoutError`` logs), leakage of hidden values into the observable bundle,
immutability and serialisation resistance of ``SimulationRun``, topology
validation, hash-seed determinism and preservation of the recorded fingerprints.
"""

import copy
import dataclasses
import hashlib
import json
import os
import pickle
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, PydanticSchemaGenerationError, TypeAdapter

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import (
    Criticality,
    DependencyKind,
    HealthCheckType,
    HealthStatus,
    LogLevel,
)
from sentinelops.domain.identifiers import generate_incident_id
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.bundle import ObservableEvidence
from sentinelops.simulation.ground_truth import PropagationRecord
from sentinelops.simulation.health_specs.errors import HealthPlanningError
from sentinelops.simulation.log_specs.errors import LogPlanningError
from sentinelops.simulation.log_specs.planner import (
    BACKGROUND_MESSAGE,
    CACHE_ERROR_TYPE,
    FALLBACK_SUMMARY_MESSAGE,
    plan_cache_outage_logs,
)
from sentinelops.simulation.log_specs.profile import LOG_PROFILE_V1, LogProfile
from sentinelops.simulation.logs.generator import generate_log_events
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.generator import (
    DEFAULT_SAMPLING_INTERVAL,
    generate_metric_snapshots,
)
from sentinelops.simulation.propagation import compute_redis_outage_propagation
from sentinelops.simulation.run import SimulationRun, run_cache_outage, validate_approved_topology
from sentinelops.simulation.scenarios.config import ScenarioConfigurationError
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import ScenarioDefinition
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import (
    ResolvedScenarioConfig,
    resolve_scenario_config,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
SCENARIOS_DIR = REPO_ROOT / "simulation" / "scenarios"
SCENARIO_ID = "redis-outage-protected-fallback-01"
W0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
W1 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

# Recorded before M8.2 (TEST_RESULTS.md); M8.2 must not change them.
HEALTHY_FINGERPRINT = "6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6"
REDIS_MET_FINGERPRINT = "93ff90ab7ede630be4c1e569de86e0b3ff02ad080cc3dc820134ed8aa6d3b78a"
PROPAGATION_FINGERPRINT = "e5add893ed6467615d27b195b9805db22a26cb419bfafac6998646589817abaf"

# Written literally so the test does not depend on the hidden modules it guards.
HIDDEN_LABELS = (
    SCENARIO_ID,
    "redis_outage",
    "root_cause_signal",
    "propagated_symptom",
    "background_noise",
    "misleading",
    "adversarial",
    "diagnose",
    "abstain",
    "fallback_protection",
    "failing_fraction",
    "db_connection_utilisation_ceiling",
    "added_db_queries_per_s",
    "added_connections",
    "peak_",
    "PoolTimeoutError",
)


def _scenario():
    return load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)


def _fingerprint(items) -> str:
    return hashlib.sha256("\n".join(i.model_dump_json() for i in items).encode()).hexdigest()


@pytest.fixture(scope="module")
def scenario():
    return _scenario()


@pytest.fixture
def run(topology, scenario):
    return run_cache_outage(scenario=scenario, topology=topology)


# --- Pipeline ------------------------------------------------------------------------


def test_run_returns_observable_evidence_and_hidden_records(run, scenario):
    assert isinstance(run.observable, ObservableEvidence)
    assert isinstance(run.resolved_config, ResolvedScenarioConfig)
    assert isinstance(run.propagation, PropagationRecord)
    assert run.log_profile == LOG_PROFILE_V1
    assert run.observable.incident_id == generate_incident_id(scenario.scenario_id, scenario.seed)
    assert run.observable.incident_id == "INC-AB4B24"
    assert (run.observable.window_start, run.observable.window_end) == (W0, W1)


def test_run_metrics_equal_the_unchanged_metric_generator(run, topology, scenario):
    config = resolve_scenario_config(scenario)
    propagation = compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE)
    expected = generate_metric_snapshots(
        incident_id="INC-AB4B24",
        window_start=W0,
        window_end=W1,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
        effects=propagation.effects,
    )

    assert run.observable.metric_snapshots == expected
    assert run.propagation == propagation.record
    assert run.resolved_config == config


def test_run_has_128_log_events_with_sequential_ids(run):
    events = run.observable.log_events

    assert len(events) == 128
    assert [e.id for e in events] == [f"INC-AB4B24-LOG-{n:04d}" for n in range(1, 129)]
    assert sum(1 for e in events if e.trace_id is not None) == 20
    assert sum(1 for e in events if e.message == FALLBACK_SUMMARY_MESSAGE) == 36
    assert sum(1 for e in events if e.message == BACKGROUND_MESSAGE) == 72


@pytest.mark.parametrize(
    ("service_id", "total"), [("inventory-service", 349_920), ("order-service", 259_200)]
)
def test_run_fallback_totals(run, service_id, total):
    events = [
        e
        for e in run.observable.log_events
        if e.service_id == service_id and e.error_type == CACHE_ERROR_TYPE
    ]
    individual = sum(1 for e in events if e.trace_id is not None)
    aggregated = sum(e.attributes["occurrences"] for e in events if e.trace_id is None)

    assert individual + aggregated == total


def test_t7_3_no_pool_timeout_logs_and_no_database_logs(run):
    for event in run.observable.log_events:
        assert event.error_type != "PoolTimeoutError"
        assert "PoolTimeout" not in event.message
        assert event.service_id not in {"database", "redis-cache"}
        assert event.level not in {LogLevel.ERROR, LogLevel.CRITICAL}


def test_two_runs_are_equal(topology, scenario):
    first = run_cache_outage(scenario=scenario, topology=topology)
    second = run_cache_outage(scenario=scenario, topology=topology)

    assert first.observable.model_dump_json() == second.observable.model_dump_json()
    assert first.propagation == second.propagation


def test_non_default_log_profile_is_recorded(topology, scenario):
    profile = LogProfile(
        name="log-profile-test",
        first_n_individual=3,
        summary_interval_s=600,
        background_interval_s=900,
    )
    run = run_cache_outage(scenario=scenario, topology=topology, log_profile=profile)

    assert run.log_profile is profile
    assert sum(1 for e in run.observable.log_events if e.trace_id is not None) == 6


def test_profile_interval_not_matching_sampling_is_rejected(topology, scenario):
    profile = LogProfile(
        name="odd", first_n_individual=3, summary_interval_s=450, background_interval_s=300
    )

    with pytest.raises(LogPlanningError):
        run_cache_outage(scenario=scenario, topology=topology, log_profile=profile)


def test_other_fault_categories_are_rejected(topology):
    other = next(
        s
        for s in load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).all()
        if s.scenario_id != SCENARIO_ID
    )

    with pytest.raises(ScenarioConfigurationError):
        run_cache_outage(scenario=other, topology=topology)


@pytest.mark.parametrize(
    "overrides",
    [{"scenario": {}}, {"topology": None}, {"log_profile": LOG_PROFILE_V1.model_dump()}],
)
def test_argument_types_are_checked(topology, scenario, overrides):
    arguments = {"scenario": scenario, "topology": topology, **overrides}

    with pytest.raises(TypeError):
        run_cache_outage(**arguments)


# --- Topology validation (endpoints and kind only; criticality deferred) ---------------


def _replace_dependencies(topology, dependencies):
    return ServiceTopology(services=topology.services, dependencies=tuple(dependencies))


def test_approved_topology_is_accepted(topology):
    validate_approved_topology(topology)


def test_criticality_is_not_checked(topology):
    flipped = [
        Dependency(
            source_id=d.source_id,
            target_id=d.target_id,
            kind=d.kind,
            criticality=Criticality.SOFT if d.criticality is Criticality.HARD else Criticality.HARD,
        )
        for d in topology.dependencies
    ]

    validate_approved_topology(_replace_dependencies(topology, flipped))


def test_missing_edge_is_rejected(topology):
    with pytest.raises(ScenarioConfigurationError):
        validate_approved_topology(_replace_dependencies(topology, topology.dependencies[1:]))


def test_wrong_edge_kind_is_rejected(topology):
    dependencies = list(topology.dependencies)
    index = next(i for i, d in enumerate(dependencies) if d.kind is DependencyKind.CACHE)
    original = dependencies[index]
    dependencies[index] = Dependency(
        source_id=original.source_id,
        target_id=original.target_id,
        kind=DependencyKind.DATABASE,
        criticality=original.criticality,
    )

    with pytest.raises((ScenarioConfigurationError, ValueError)):
        validate_approved_topology(_replace_dependencies(topology, dependencies))


def test_wrong_topology_fails_the_run(topology, scenario):
    with pytest.raises(ScenarioConfigurationError):
        run_cache_outage(
            scenario=scenario,
            topology=_replace_dependencies(topology, topology.dependencies[1:]),
        )


# --- Leakage --------------------------------------------------------------------------


def _hidden_labels_in(payload: str) -> list[str]:
    """The one leakage scan used by every check below (and its self-test)."""

    return [label for label in HIDDEN_LABELS if label in payload]


def test_observable_bundle_carries_no_hidden_labels(run):
    assert _hidden_labels_in(run.observable.model_dump_json()) == []


def test_observable_bundle_does_not_report_the_ceiling(run):
    ceiling = run.resolved_config.fallback_protection.db_connection_utilisation_ceiling
    values = [
        value
        for event in run.observable.log_events
        for value in event.attributes.values()
        if isinstance(value, int | float) and not isinstance(value, bool)
    ]

    assert ceiling not in values


@pytest.mark.parametrize("label", HIDDEN_LABELS)
def test_leakage_scan_detects_each_planted_label(run, label):
    planted = run.observable.model_dump_json().replace(
        "Periodic request summary", f"Periodic request summary {label}", 1
    )

    assert label in _hidden_labels_in(planted)


def test_hidden_label_list_is_pinned():
    # Written independently, so dropping a label from HIDDEN_LABELS fails here.
    assert len(HIDDEN_LABELS) == 16
    assert {"failing_fraction", "fallback_protection", "redis_outage", SCENARIO_ID} <= set(
        HIDDEN_LABELS
    )


# --- SimulationRun immutability and serialisation resistance ----------------------------


@pytest.mark.parametrize(
    "name", ["observable", "resolved_config", "propagation", "log_profile", "_values", "other"]
)
def test_attributes_cannot_be_set(run, name):
    with pytest.raises(AttributeError):
        setattr(run, name, None)


@pytest.mark.parametrize("name", ["observable", "_values"])
def test_attributes_cannot_be_deleted(run, name):
    with pytest.raises(AttributeError):
        delattr(run, name)


def test_init_cannot_be_called_again(run):
    with pytest.raises(AttributeError):
        run.__init__(
            observable=run.observable,
            resolved_config=run.resolved_config,
            propagation=run.propagation,
            log_profile=run.log_profile,
        )


def test_no_instance_dict(run):
    assert not hasattr(run, "__dict__")

    with pytest.raises(TypeError):
        vars(run)


def test_cannot_be_subclassed():
    with pytest.raises(TypeError):

        class Leaky(SimulationRun):  # noqa: F841
            pass


@pytest.mark.parametrize("field", ["observable", "resolved_config", "propagation", "log_profile"])
def test_constructor_checks_types(run, field):
    arguments = {
        "observable": run.observable,
        "resolved_config": run.resolved_config,
        "propagation": run.propagation,
        "log_profile": run.log_profile,
        field: object(),
    }

    with pytest.raises(TypeError):
        SimulationRun(**arguments)


def test_pydantic_cannot_build_a_schema_for_the_run(run):
    with pytest.raises(PydanticSchemaGenerationError):
        TypeAdapter(SimulationRun)


def test_pydantic_model_with_arbitrary_types_cannot_dump_the_run(run):
    class Response(BaseModel):
        model_config = ConfigDict(arbitrary_types_allowed=True)
        run: SimulationRun

    with pytest.raises(Exception):  # noqa: B017 - any refusal is acceptable
        Response(run=run).model_dump_json()


@pytest.mark.parametrize(
    "serialise",
    [dataclasses.asdict, json.dumps, pickle.dumps, copy.copy, copy.deepcopy],
    ids=["asdict", "json", "pickle", "copy", "deepcopy"],
)
def test_generic_serialisers_refuse_the_run(run, serialise):
    with pytest.raises(TypeError):
        serialise(run)


def test_repr_shows_no_hidden_values(run):
    text = repr(run)

    assert text == "SimulationRun(incident_id='INC-AB4B24')"
    assert _hidden_labels_in(text) == []


# --- Determinism and fingerprints ---------------------------------------------------------

_SCRIPT = """
import hashlib, sys
from pathlib import Path
from sentinelops.domain.service import Service
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.topology import ServiceTopology
from sentinelops.domain.enums import Criticality, DependencyKind, ServiceKind
from sentinelops.simulation.scenarios.config import APPROVED_EDGE_ENDPOINTS
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.run import run_cache_outage

kinds = {"order-service": "application", "payment-service": "application",
         "inventory-service": "application", "database": "database",
         "redis-cache": "cache"}
services = tuple(Service(id=s, display_name=s, kind=ServiceKind(k)) for s, k in kinds.items())
dependencies = tuple(
    Dependency(source_id=e.source_id, target_id=e.target_id, kind=e.kind,
               criticality=Criticality.SOFT if e.kind is DependencyKind.CACHE
               else Criticality.HARD)
    for e in APPROVED_EDGE_ENDPOINTS.values()
)
topology = ServiceTopology(services=services, dependencies=dependencies)
scenario = load_scenarios(Path(sys.argv[1]), ScenarioRegistry()).get(
    "redis-outage-protected-fallback-01")
run = run_cache_outage(scenario=scenario, topology=topology)
print(hashlib.sha256(run.observable.model_dump_json().encode()).hexdigest())
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, str(SCENARIOS_DIR)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_observable_bundle_is_identical_across_hash_seeds():
    digests = {_run_with_hash_seed(seed) for seed in ("0", "1", "4242")}

    assert len(digests) == 1


def test_recorded_fingerprints_are_preserved(topology, scenario):
    healthy = generate_metric_snapshots(
        incident_id="INC-A1B2C3",
        window_start=W0,
        window_end=W1,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
    )
    propagation = compute_redis_outage_propagation(
        resolve_scenario_config(scenario), DEFAULT_HEALTHY_BASELINE
    )
    redis = generate_metric_snapshots(
        incident_id="INC-A1B2C3",
        window_start=W0,
        window_end=W1,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
        effects=propagation.effects,
    )

    assert _fingerprint(healthy) == HEALTHY_FINGERPRINT
    assert _fingerprint(redis) == REDIS_MET_FINGERPRINT
    assert (
        hashlib.sha256(propagation.model_dump_json().encode()).hexdigest()
        == PROPAGATION_FINGERPRINT
    )


# --- Health checks (M8.3) ---------------------------------------------------------------

# The M8.2 observable bundle digest. M8.3 appends health_checks, so the bundle
# without them must still serialise to exactly this digest.
M82_BUNDLE_FINGERPRINT = "2807a48cf422e10e8308e4c949559f521e5a2cb6553d3646e49036b691f9fbc5"
# Recorded at M8.3 (2026-12-12): the full bundle and its health checks alone.
M83_BUNDLE_FINGERPRINT = "ff934320baedf7c1087aebcfcd7159cf64a7069cce1da2d5c820339bcc6db70a"
M83_HEALTH_FINGERPRINT = "9d38b10d89eec3de71fa76a93247e7ca6697b8fa0cc1ffc9aeb412ba6ee78ef9"

OUTAGE_UNHEALTHY = {
    ("redis-cache", HealthCheckType.LIVENESS, None),
    ("redis-cache", HealthCheckType.READINESS, None),
    ("inventory-service", HealthCheckType.DEPENDENCY, "redis-cache"),
    ("order-service", HealthCheckType.DEPENDENCY, "redis-cache"),
}


def test_run_has_425_health_checks_with_sequential_ids(run):
    checks = run.observable.health_checks

    assert len(checks) == 425
    assert [c.id for c in checks] == [f"INC-AB4B24-HC-{n:04d}" for n in range(1, 426)]
    assert all(c.incident_id == "INC-AB4B24" for c in checks)


def test_run_health_status_breakdown(run):
    checks = run.observable.health_checks
    unhealthy = [c for c in checks if c.status is HealthStatus.UNHEALTHY]

    assert len(unhealthy) == 76
    assert sum(1 for c in checks if c.status is HealthStatus.HEALTHY) == 349
    assert {(c.service_id, c.check_type, c.target_service_id) for c in unhealthy} == (
        OUTAGE_UNHEALTHY
    )
    # 10:30, 10:35, ..., 12:00 (the fault lasts to the sampled window end).
    assert sorted({c.timestamp for c in unhealthy}) == [
        W0 + timedelta(minutes=30 + 5 * k) for k in range(19)
    ]


def test_run_health_checks_follow_the_metric_sampling_grid(run):
    metric_times = sorted({s.timestamp for s in run.observable.metric_snapshots})

    assert sorted({c.timestamp for c in run.observable.health_checks}) == metric_times
    assert metric_times[0] == W0 and metric_times[-1] == W1 and len(metric_times) == 25


def test_t7_3_database_readiness_is_never_unhealthy(run):
    readiness = [
        c
        for c in run.observable.health_checks
        if c.service_id == "database" and c.check_type is HealthCheckType.READINESS
    ]

    assert len(readiness) == 25
    assert {c.status for c in readiness} == {HealthStatus.HEALTHY}


def test_run_health_checks_have_no_response_time_or_detail(run):
    for check in run.observable.health_checks:
        assert check.response_time_ms is None
        assert check.detail is None


def test_health_checks_carry_no_hidden_labels(run):
    payload = "\n".join(c.model_dump_json() for c in run.observable.health_checks)

    assert _hidden_labels_in(payload) == []
    assert "timeout" not in payload and "ceiling" not in payload


def test_partial_outage_run_is_rejected(topology, scenario):
    data = scenario.model_dump(mode="json")
    data["fault"] = {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 0.37}
    partial = ScenarioDefinition.model_validate_json(json.dumps(data))

    with pytest.raises(HealthPlanningError, match="partial cache outage"):
        run_cache_outage(scenario=partial, topology=topology)


def test_run_logs_equal_the_unchanged_m82_pipeline(run, topology, scenario):
    config = resolve_scenario_config(scenario)
    effects = compute_redis_outage_propagation(config, DEFAULT_HEALTHY_BASELINE).effects
    specs = plan_cache_outage_logs(
        incident_id="INC-AB4B24",
        window_start=W0,
        window_end=W1,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
        effects=effects,
        profile=LOG_PROFILE_V1,
        sampling_interval=DEFAULT_SAMPLING_INTERVAL,
    )
    expected = generate_log_events(
        incident_id="INC-AB4B24",
        window_start=W0,
        window_end=W1,
        topology=topology,
        specs=specs,
    )

    assert run.observable.log_events == expected


def test_m82_bundle_content_is_unchanged(run):
    without_health = run.observable.model_dump_json(exclude={"health_checks"})

    assert hashlib.sha256(without_health.encode()).hexdigest() == M82_BUNDLE_FINGERPRINT


def test_m83_bundle_fingerprints(run):
    health = "\n".join(c.model_dump_json() for c in run.observable.health_checks)

    assert hashlib.sha256(health.encode()).hexdigest() == M83_HEALTH_FINGERPRINT
    assert (
        hashlib.sha256(run.observable.model_dump_json().encode()).hexdigest()
        == M83_BUNDLE_FINGERPRINT
    )


def test_bundle_digest_across_hash_seeds_is_the_recorded_one():
    assert _run_with_hash_seed("0") == M83_BUNDLE_FINGERPRINT


def test_zero_baseline_hit_ratio_partial_outage_run_is_rejected(topology, scenario):
    # Audit regression (2026-12-12): with a baseline hit ratio of 0 the observed
    # hit ratio is 0 for any failing fraction, so this 50 % outage used to be
    # accepted and reported as a full outage (redis liveness unhealthy).
    data = scenario.model_dump(mode="json")
    data["edges"] = {
        "E6": {"baseline_cache_hit_ratio": 0.0},
        "E7": {"baseline_cache_hit_ratio": 0.0},
    }
    data["fault"] = {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 0.5}
    partial = ScenarioDefinition.model_validate_json(json.dumps(data))
    metrics = {
        service: dict(DEFAULT_HEALTHY_BASELINE.metrics_for(service))
        for service in DEFAULT_HEALTHY_BASELINE.service_metrics
    }
    for caller in ("order-service", "inventory-service"):
        metrics[caller][MetricName.CACHE_HIT_RATIO] = 0.0
    metrics["database"][MetricName.DB_QUERIES_PER_S] = 340.8
    baseline = HealthyBaseline(profile="zero-hit-ratio", service_metrics=metrics)

    with pytest.raises(HealthPlanningError, match="cannot be distinguished"):
        run_cache_outage(scenario=partial, topology=topology, baseline=baseline)
