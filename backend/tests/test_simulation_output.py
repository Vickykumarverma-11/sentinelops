"""S6: evidence labelling, GroundTruth construction and SimulationOutput.

Expected labels are written here independently from Decisions 1 and 2, as
literal service names, check types, times and counts read off the real
653-item redis fixture. No test calls the labeller to compute its own
expectation.
"""

import ast
import copy
import json
import os
import pickle
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_schema_label_leakage import (  # the T2 label contract, written literally there
    COMPONENT_ROLE_VALUES,
    EVIDENCE_ROLE_VALUES,
    EXPECTED_OUTCOME_VALUES,
    FAULT_CATEGORY_VALUES,
)

from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.incident import Incident
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.evidence.canonical import fingerprint
from sentinelops.evidence.store import EvidenceIntegrityError, EvidenceStore
from sentinelops.simulation.ground_truth import (
    ComponentRole,
    EvidenceRole,
    GroundTruth,
    GroundTruthMismatchError,
    PropagationRecord,
    validate_ground_truth,
    validate_ground_truth_store,
)
from sentinelops.simulation.labelling import (
    LabellingError,
    label_components,
    label_evidence,
    redis_outage_root_cause,
)
from sentinelops.simulation.run import (
    SimulationOutput,
    SimulationRun,
    run_cache_outage,
    simulate_cache_outage,
)
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import ExpectedOutcome
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import (
    ResolvedScenarioConfig,
    resolve_scenario_config,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_DIR / "src"
SCENARIOS_DIR = BACKEND_DIR.parent / "simulation" / "scenarios"
SCENARIO_ID = "redis-outage-protected-fallback-01"

OUTAGE_START = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
WINDOW_END = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

# Pins. The store pin equals S3's FIXTURE_STORE_FINGERPRINT: the scenario's
# approved metadata (S5.1) builds the same incident the S3 tests used.
STORE_FINGERPRINT = "3dd2dd35319695c40b8fd22fc2e8b42cbc29f5e7a5dc27ca6b9517a56b2a523a"
GROUND_TRUTH_FINGERPRINT = "aa377431ab6bcea8f6c470a0641375bb01fdc111499c66cf4e2d380aa7e5a93f"

R, E = ComponentRole, EvidenceRole


# --- Fixtures --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def scenario():
    return load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)


@pytest.fixture
def output(scenario, topology):
    return simulate_cache_outage(scenario=scenario, topology=topology)


@pytest.fixture
def truth(output):
    return output.ground_truth


@pytest.fixture
def store(output):
    return output.store


def _fields(truth, **overrides):
    values = {name: getattr(truth, name) for name in GroundTruth.model_fields}
    values.update(overrides)
    return values


# --- The independent Decision 1 reading ------------------------------------------------


def _decision_1(item) -> EvidenceRole:
    """Decision 1 as written, for the redis fixture, with literal names and times."""

    during_outage = OUTAGE_START <= item.timestamp <= WINDOW_END

    if type(item) is HealthCheckResult:
        unhealthy = item.status.value == "unhealthy"
        if (
            item.service_id == "redis-cache"
            and item.check_type.value in ("liveness", "readiness")
            and unhealthy
        ):
            return E.ROOT_CAUSE_SIGNAL
        if item.check_type.value == "dependency" and item.target_service_id == "redis-cache":
            if unhealthy:
                return E.ROOT_CAUSE_SIGNAL
        return E.BACKGROUND_NOISE

    if type(item) is LogEvent:
        if item.level.value == "warning" and item.error_type == "CacheUnavailableError":
            return E.ROOT_CAUSE_SIGNAL
        return E.BACKGROUND_NOISE

    assert type(item) is MetricSnapshot
    if during_outage and item.service_id in ("order-service", "inventory-service"):
        return E.ROOT_CAUSE_SIGNAL
    if during_outage and item.service_id == "database":
        return E.PROPAGATED_SYMPTOM
    return E.BACKGROUND_NOISE


def _kind(item) -> str:
    return {HealthCheckResult: "HC", LogEvent: "LOG", MetricSnapshot: "MET"}[type(item)]


# --- Evidence roles ----------------------------------------------------------------------


def test_every_item_is_labelled_exactly_once(truth, store):
    assert len(store.evidence_ids) == 653
    assert len(truth.evidence_roles) == 653
    assert set(truth.evidence_roles) == set(store.evidence_ids)
    assert all(type(role) is EvidenceRole for role in truth.evidence_roles.values())


def test_labels_follow_decision_1_item_by_item(truth, store):
    wrong = {
        evidence_id: (role.value, _decision_1(store.get(evidence_id)).value)
        for evidence_id, role in truth.evidence_roles.items()
        if role is not _decision_1(store.get(evidence_id))
    }

    assert wrong == {}


def test_role_counts(truth):
    assert Counter(truth.evidence_roles.values()) == {
        E.ROOT_CAUSE_SIGNAL: 170,
        E.PROPAGATED_SYMPTOM: 19,
        E.BACKGROUND_NOISE: 464,
    }


def test_role_counts_by_evidence_type(truth, store):
    counts = Counter(
        (_kind(store.get(evidence_id)), role.value)
        for evidence_id, role in truth.evidence_roles.items()
    )

    assert counts == {
        ("HC", "root_cause_signal"): 76,  # 19 × redis liveness/readiness, 19 × 2 callers
        ("HC", "background_noise"): 349,
        ("LOG", "root_cause_signal"): 56,  # 28 order + 28 inventory warnings
        ("LOG", "background_noise"): 72,
        ("MET", "root_cause_signal"): 38,  # 19 order + 19 inventory, 10:30–12:00
        ("MET", "propagated_symptom"): 19,  # database, 10:30–12:00
        ("MET", "background_noise"): 43,
    }


@pytest.mark.parametrize(
    ("service", "check_type", "target", "count"),
    [
        ("redis-cache", "liveness", None, 19),
        ("redis-cache", "readiness", None, 19),
        ("order-service", "dependency", "redis-cache", 19),
        ("inventory-service", "dependency", "redis-cache", 19),
    ],
)
def test_unhealthy_redis_checks_are_signals(truth, store, service, check_type, target, count):
    checks = [
        item
        for item in store.health_checks
        if (item.service_id, item.check_type.value, item.target_service_id)
        == (service, check_type, target)
        and item.status.value == "unhealthy"
    ]

    assert len(checks) == count
    assert all(item.timestamp >= OUTAGE_START for item in checks)
    assert {truth.evidence_roles[item.id] for item in checks} == {E.ROOT_CAUSE_SIGNAL}


def test_healthy_checks_are_background_noise(truth, store):
    healthy = [item for item in store.health_checks if item.status.value == "healthy"]

    assert len(healthy) == 349
    assert {truth.evidence_roles[item.id] for item in healthy} == {E.BACKGROUND_NOISE}


def test_redis_checks_before_the_outage_are_background_noise(truth, store):
    before = [
        item
        for item in store.health_checks
        if item.timestamp < OUTAGE_START
        and ("redis-cache" in (item.service_id, item.target_service_id))
    ]

    assert len(before) == 6 * 4
    assert {item.status.value for item in before} == {"healthy"}
    assert {truth.evidence_roles[item.id] for item in before} == {E.BACKGROUND_NOISE}


def test_cache_warnings_are_signals_and_other_logs_are_noise(truth, store):
    warnings = [item for item in store.log_events if item.error_type == "CacheUnavailableError"]
    others = [item for item in store.log_events if item.error_type is None]

    assert len(warnings) == 56 and len(others) == 72
    assert {item.level.value for item in warnings} == {"warning"}
    assert {item.service_id for item in warnings} == {"order-service", "inventory-service"}
    assert {truth.evidence_roles[item.id] for item in warnings} == {E.ROOT_CAUSE_SIGNAL}
    assert {item.message for item in others} == {"Periodic request summary"}
    assert {truth.evidence_roles[item.id] for item in others} == {E.BACKGROUND_NOISE}


@pytest.mark.parametrize(
    ("service", "during", "before"),
    [
        ("order-service", E.ROOT_CAUSE_SIGNAL, E.BACKGROUND_NOISE),
        ("inventory-service", E.ROOT_CAUSE_SIGNAL, E.BACKGROUND_NOISE),
        ("database", E.PROPAGATED_SYMPTOM, E.BACKGROUND_NOISE),
        ("payment-service", E.BACKGROUND_NOISE, E.BACKGROUND_NOISE),
    ],
)
def test_snapshot_roles_follow_the_fault_interval(truth, store, service, during, before):
    snapshots = [item for item in store.metric_snapshots if item.service_id == service]
    inside = [item for item in snapshots if item.timestamp >= OUTAGE_START]
    outside = [item for item in snapshots if item.timestamp < OUTAGE_START]

    assert (len(inside), len(outside)) == (19, 6)
    assert {truth.evidence_roles[item.id] for item in inside} == {during}
    assert {truth.evidence_roles[item.id] for item in outside} == {before}


def test_fault_interval_boundaries(truth, store):
    # 10:25 is before the fault; 10:30 (start) and 12:00 (window end, where
    # the fault ends) are inside it.
    order = {
        item.timestamp: item
        for item in store.metric_snapshots
        if item.service_id == "order-service"
    }
    at = lambda h, m: datetime(2026, 12, 3, h, m, tzinfo=UTC)  # noqa: E731

    assert truth.evidence_roles[order[at(10, 25)].id] is E.BACKGROUND_NOISE
    assert truth.evidence_roles[order[at(10, 30)].id] is E.ROOT_CAUSE_SIGNAL
    assert truth.evidence_roles[order[at(12, 0)].id] is E.ROOT_CAUSE_SIGNAL


def test_everything_before_the_outage_is_background_noise(truth, store):
    before = [
        evidence_id
        for evidence_id in store.evidence_ids
        if store.get(evidence_id).timestamp < OUTAGE_START
    ]

    assert len(before) == 24 + 15 + 6 * 17
    assert {truth.evidence_roles[evidence_id] for evidence_id in before} == {E.BACKGROUND_NOISE}


def test_payment_evidence_is_all_background_noise(truth, store):
    payment = [i for i in store.evidence_ids if store.get(i).service_id == "payment-service"]

    assert len(payment) == 25 + 24 + 75
    assert {truth.evidence_roles[i] for i in payment} == {E.BACKGROUND_NOISE}


def test_labels_do_not_depend_on_evidence_ids(truth, store, topology):
    # Every MET/LOG/HC ID kind carries more than one role: the ID is not the rule.
    roles_by_kind: dict[str, set[EvidenceRole]] = {}
    for evidence_id, role in truth.evidence_roles.items():
        roles_by_kind.setdefault(evidence_id.split("-")[2], set()).add(role)

    assert all(len(roles) >= 2 for roles in roles_by_kind.values())
    # A store holding the same items under the same incident, added in reverse,
    # labels identically.
    builder = EvidenceStore(incident=store.incident, topology=topology)
    for evidence_id in reversed(store.evidence_ids):
        builder.add(store.get(evidence_id))
    reversed_store = builder.seal()
    config = truth.resolved_config

    assert reversed_store.fingerprint == store.fingerprint
    assert label_evidence(
        store=reversed_store,
        root_cause=truth.root_cause,
        config=config,
        propagation=truth.propagation,
    ) == dict(truth.evidence_roles)


# --- Component roles ---------------------------------------------------------------------


def test_component_roles_are_decision_2(truth, topology):
    assert dict(truth.component_roles) == {
        "redis-cache": R.ROOT_CAUSE,
        "order-service": R.PROPAGATED,
        "inventory-service": R.PROPAGATED,
        "database": R.PROPAGATED,
        "payment-service": R.UNAFFECTED,
    }
    assert set(truth.component_roles) == {service.id for service in topology.services}


def test_propagated_components_have_a_non_zero_metric_effect(truth, store):
    # The observable metrics move by exactly the hidden propagation record.
    def values(service, metric):
        snapshots = [item for item in store.metric_snapshots if item.service_id == service]
        before = {s.values[metric] for s in snapshots if s.timestamp < OUTAGE_START}
        during = {s.values[metric] for s in snapshots if s.timestamp >= OUTAGE_START}
        return before, during

    edges = truth.propagation.edges
    by_edge = {edge_id.value: effect for edge_id, effect in edges.items()}

    assert values("order-service", "cache_fallback_requests_per_s") == ({0.0}, {48.0})
    assert by_edge["E7"].fallback_requests_per_s == 48.0
    assert values("inventory-service", "cache_fallback_requests_per_s") == ({0.0}, {64.8})
    assert by_edge["E6"].fallback_requests_per_s == 64.8

    (db_before,), (db_during,) = values("database", "db_queries_per_s")
    assert db_during - db_before == pytest.approx(truth.propagation.added_db_queries_per_s)
    assert truth.propagation.added_db_queries_per_s == pytest.approx(91.92)


def test_payment_has_no_fault_effect(store, truth):
    snapshots = [item for item in store.metric_snapshots if item.service_id == "payment-service"]
    before = {tuple(s.values.items()) for s in snapshots if s.timestamp < OUTAGE_START}
    during = {tuple(s.values.items()) for s in snapshots if s.timestamp >= OUTAGE_START}

    assert before == during and len(before) == 1
    assert truth.component_roles["payment-service"] is R.UNAFFECTED


def test_a_dependency_alone_does_not_propagate(truth, topology):
    # payment-service depends on the (propagated) database, and order-service
    # depends on payment-service, yet payment-service stays unaffected.
    edges = {(d.source_id, d.target_id) for d in topology.dependencies}
    assert ("payment-service", "database") in edges
    assert ("order-service", "payment-service") in edges
    assert truth.component_roles["payment-service"] is R.UNAFFECTED


def _record(truth, *, e6=None, e7=None, added=None, connections=None):
    data = truth.propagation.model_dump(mode="json")
    if e6 is not None:
        data["edges"]["E6"] = e6
    if e7 is not None:
        data["edges"]["E7"] = e7
    if added is not None:
        data["added_db_queries_per_s"] = added
    if connections is not None:
        data["added_db_connections_active"] = connections
    return PropagationRecord.model_validate_json(json.dumps(data))


def test_a_cache_dependency_without_effect_is_not_propagated(truth, topology):
    # inventory-service still depends on redis-cache, but its edge carries no effect.
    record = _record(
        truth,
        e6={"fallback_requests_per_s": 0.0, "added_db_queries_per_s": 0.0},
        added=33.6,
    )

    roles = label_components(
        root_cause=truth.root_cause,
        config=truth.resolved_config,
        propagation=record,
        topology=topology,
    )

    assert roles["inventory-service"] is R.UNAFFECTED
    assert roles["order-service"] is R.PROPAGATED
    assert roles["database"] is R.PROPAGATED


def test_no_added_database_load_leaves_the_database_unaffected(truth, topology):
    zero = {"fallback_requests_per_s": 0.0, "added_db_queries_per_s": 0.0}
    record = _record(truth, e6=zero, e7=zero, added=0.0, connections=0)

    roles = label_components(
        root_cause=truth.root_cause,
        config=truth.resolved_config,
        propagation=record,
        topology=topology,
    )

    assert roles == {
        "database": R.UNAFFECTED,
        "inventory-service": R.UNAFFECTED,
        "order-service": R.UNAFFECTED,
        "payment-service": R.UNAFFECTED,
        "redis-cache": R.ROOT_CAUSE,
    }


# --- Labelling errors ----------------------------------------------------------------------


def test_root_cause_is_the_cache_target(truth):
    assert redis_outage_root_cause(truth.resolved_config) == RootCause(
        category=RootCauseCategory.REDIS_OUTAGE, component_id="redis-cache"
    )


def test_labelling_rejects_other_categories(truth, topology):
    data = truth.resolved_config.model_dump(mode="json")
    data.update(
        fault_category="payment_service_failure",
        fault=None,
        fallback_protection={"enabled": False, "db_connection_utilisation_ceiling": None},
    )
    other = ResolvedScenarioConfig.model_validate_json(json.dumps(data))

    with pytest.raises(LabellingError, match="only for redis_outage"):
        redis_outage_root_cause(other)
    with pytest.raises(LabellingError, match="only for redis_outage"):
        label_components(
            root_cause=truth.root_cause,
            config=other,
            propagation=truth.propagation,
            topology=topology,
        )


def test_labelling_rejects_a_mismatched_root_cause(truth, store):
    wrong = RootCause(
        category=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION, component_id="database"
    )

    with pytest.raises(LabellingError, match="does not match"):
        label_evidence(
            store=store,
            root_cause=wrong,
            config=truth.resolved_config,
            propagation=truth.propagation,
        )


def test_labelling_rejects_a_record_edge_that_is_not_a_cache_edge(truth, topology):
    other = RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id="database")

    with pytest.raises(LabellingError, match="is not a cache edge to database"):
        label_components(
            root_cause=other,
            config=truth.resolved_config,
            propagation=truth.propagation,
            topology=topology,
        )


def _overlapping_config(truth):
    """The real configuration with E3 retargeted, bypassing validation.

    Approved edge endpoints make this impossible to load (E3 must be
    order-service -> database), so it is built with ``model_copy``, which
    skips validation, as a controlled rule input for the defensive check:
    inventory-service becomes both an affected caller (E6) and an affected
    database (target of order-service's database edge).
    """

    config = truth.resolved_config
    edges = {
        edge_id: (
            edge.model_copy(update={"target_id": "inventory-service"})
            if edge_id.value == "E3"
            else edge
        )
        for edge_id, edge in config.edges.items()
    }
    with pytest.raises(ValidationError, match="edge E3 must be order-service -> database"):
        ResolvedScenarioConfig.model_validate_json(
            config.model_copy(update={"edges": edges}).model_dump_json()
        )
    return config.model_copy(update={"edges": edges})


def test_an_item_matching_two_rules_raises(truth, store):
    config = _overlapping_config(truth)
    # The first inventory snapshot (by evidence ID) taken during the outage.
    first = min(
        item.id
        for item in store.metric_snapshots
        if item.service_id == "inventory-service" and item.timestamp >= OUTAGE_START
    )

    with pytest.raises(LabellingError) as caught:
        label_evidence(
            store=store, root_cause=truth.root_cause, config=config, propagation=truth.propagation
        )

    message = str(caught.value)
    assert message == (
        f"{first} matches more than one rule: ['affected caller snapshot during the fault', "
        "'affected database snapshot during the fault']"
    )
    # Useful context only: the item and the rule names, no role, category or
    # outcome value. The sealed store is untouched.
    hidden = (
        FAULT_CATEGORY_VALUES
        | COMPONENT_ROLE_VALUES
        | EVIDENCE_ROLE_VALUES
        | EXPECTED_OUTCOME_VALUES
    )
    assert not [value for value in hidden if value in message]
    store.verify()
    assert store.fingerprint == STORE_FINGERPRINT
    assert message.encode() not in store.canonical_bytes()


def test_overlap_is_not_reached_by_the_approved_configuration(truth, store):
    # The same store and the validated configuration label without conflict.
    roles = label_evidence(
        store=store,
        root_cause=truth.root_cause,
        config=truth.resolved_config,
        propagation=truth.propagation,
    )

    assert roles == dict(truth.evidence_roles)


@pytest.mark.parametrize("argument", ["store", "root_cause", "config", "propagation"])
def test_label_evidence_argument_types(truth, store, argument):
    values = {
        "store": store,
        "root_cause": truth.root_cause,
        "config": truth.resolved_config,
        "propagation": truth.propagation,
    }
    values[argument] = SimpleNamespace()

    with pytest.raises(TypeError, match=f"{argument} must be"):
        label_evidence(**values)


# --- GroundTruth construction ---------------------------------------------------------------


def test_ground_truth_uses_the_scenario_and_run(truth, scenario, topology):
    run = run_cache_outage(scenario=scenario, topology=topology)

    assert truth.scenario_id == scenario.scenario_id == SCENARIO_ID
    assert truth.expected_outcome is scenario.expected_outcome is ExpectedOutcome.DIAGNOSE
    assert truth.root_cause == RootCause(
        category=RootCauseCategory.REDIS_OUTAGE, component_id="redis-cache"
    )
    assert truth.resolved_config == resolve_scenario_config(scenario) == run.resolved_config
    assert truth.propagation == run.propagation


def test_expected_outcome_comes_from_the_scenario(scenario, topology):
    abstaining = scenario.model_copy(update={"expected_outcome": ExpectedOutcome.ABSTAIN})

    output = simulate_cache_outage(scenario=abstaining, topology=topology)

    assert output.ground_truth.expected_outcome is ExpectedOutcome.ABSTAIN


def test_incident_uses_the_scenario_metadata(store, scenario):
    incident = store.incident

    assert incident.title == scenario.incident_title == "Elevated response times on order-service"
    assert incident.detected_at == scenario.detected_at == datetime(2026, 12, 3, 10, 35, tzinfo=UTC)
    assert incident.severity is scenario.severity
    assert incident.reported_service_id == scenario.reported_service_id
    assert incident.status.value == "open"
    assert (incident.window_start, incident.window_end) == (
        scenario.window_start,
        scenario.window_end,
    )


def test_incident_metadata_changes_the_store(scenario, topology):
    retitled = scenario.model_copy(update={"incident_title": "Slow checkout"})

    output = simulate_cache_outage(scenario=retitled, topology=topology)

    assert output.store.incident.title == "Slow checkout"
    assert output.store.fingerprint != STORE_FINGERPRINT


def test_store_and_ground_truth_fingerprints_are_pinned(truth, store):
    assert store.fingerprint == STORE_FINGERPRINT
    assert truth.store_fingerprint == STORE_FINGERPRINT
    assert fingerprint(truth.model_dump(mode="json")) == GROUND_TRUTH_FINGERPRINT


def test_ground_truth_validates(truth, store, topology):
    validate_ground_truth(truth, store=store, topology=topology)
    validate_ground_truth_store(truth, store=store)


_HASH_SEED_SCRIPT = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.canonical import fingerprint
from sentinelops.simulation.run import simulate_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
topology = ServiceTopology.model_validate_json(sys.stdin.read())
scenario = load_scenarios(Path(sys.argv[2]), ScenarioRegistry()).get(sys.argv[3])
output = simulate_cache_outage(scenario=scenario, topology=topology)
print(output.store.fingerprint, fingerprint(output.ground_truth.model_dump(mode="json")))
"""


@pytest.mark.parametrize("seed", ["0", "99999"])
def test_output_is_independent_of_the_hash_seed(topology, seed):
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONDONTWRITEBYTECODE": "1"}

    result = subprocess.run(
        [sys.executable, "-c", _HASH_SEED_SCRIPT, str(SRC_DIR), str(SCENARIOS_DIR), SCENARIO_ID],
        input=topology.model_dump_json(),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.split() == [STORE_FINGERPRINT, GROUND_TRUTH_FINGERPRINT]


# --- Invalid and inconsistent labels ----------------------------------------------------------


def test_missing_evidence_label_is_rejected(truth, store, topology):
    roles = dict(truth.evidence_roles)
    roles.pop(next(iter(roles)))

    with pytest.raises(GroundTruthMismatchError, match=r"unlabelled .*\(1\)"):
        validate_ground_truth(
            GroundTruth(**_fields(truth, evidence_roles=roles)), store=store, topology=topology
        )


def test_unknown_evidence_label_is_rejected(truth, store, topology):
    prefix = store.incident.id
    roles = {**truth.evidence_roles, f"{prefix}-LOG-9999": E.BACKGROUND_NOISE}

    with pytest.raises(GroundTruthMismatchError, match=r"not in the store .*LOG-9999"):
        validate_ground_truth(
            GroundTruth(**_fields(truth, evidence_roles=roles)), store=store, topology=topology
        )


def test_duplicate_evidence_label_in_json_is_rejected(truth):
    data = truth.model_dump_json()
    key, role = next(iter(truth.evidence_roles.items()))
    entry = f'"{key}":"{role.value}"'
    assert data.count(entry) == 1

    with pytest.raises(ValueError, match="duplicate JSON object keys"):
        GroundTruth.model_validate_json(data.replace(entry, f'{entry},"{key}":"misleading"'))


def test_missing_component_label_is_rejected(truth, store, topology):
    roles = {k: v for k, v in truth.component_roles.items() if k != "payment-service"}

    with pytest.raises(GroundTruthMismatchError, match=r"unlabelled \['payment-service'\]"):
        validate_ground_truth(
            GroundTruth(**_fields(truth, component_roles=roles)), store=store, topology=topology
        )


@pytest.mark.parametrize(
    ("changes", "error", "message"),
    [
        ({"redis-cache": R.PROPAGATED}, ValidationError, "exactly one component"),
        ({"database": R.ROOT_CAUSE}, ValidationError, "exactly one component"),
        (
            {"order-service": R.UNAFFECTED},
            GroundTruthMismatchError,
            "unaffected component order-service",
        ),
        ({"database": R.UNAFFECTED}, GroundTruthMismatchError, "unaffected component database"),
    ],
    ids=["no-root", "two-roots", "signal-from-unaffected", "symptom-from-unaffected"],
)
def test_invalid_component_roles_are_rejected(truth, store, topology, changes, error, message):
    roles = {**truth.component_roles, **changes}

    with pytest.raises(error, match=message):
        validate_ground_truth(
            GroundTruth(**_fields(truth, component_roles=roles)), store=store, topology=topology
        )


def test_contradictory_evidence_labels_are_rejected(truth, store, topology):
    payment = next(i for i in store.evidence_ids if store.get(i).service_id == "payment-service")
    redis = next(i for i in store.evidence_ids if store.get(i).service_id == "redis-cache")

    for evidence_id, role, message in (
        (payment, E.ROOT_CAUSE_SIGNAL, "unaffected component payment-service"),
        (redis, E.PROPAGATED_SYMPTOM, "root-cause component redis-cache"),
    ):
        roles = {**truth.evidence_roles, evidence_id: role}
        with pytest.raises(GroundTruthMismatchError, match=message):
            validate_ground_truth(
                GroundTruth(**_fields(truth, evidence_roles=roles)), store=store, topology=topology
            )


# --- SimulationOutput -------------------------------------------------------------------------


def test_output_holds_the_store_and_ground_truth(output, store, truth):
    assert type(output.store).__name__ == "SealedEvidenceStore"
    assert type(output.ground_truth) is GroundTruth
    assert not isinstance(output, SimulationRun)
    assert SimulationOutput(store=store, ground_truth=truth).store is store


def _other_store(store, topology, **incident_changes):
    incident = Incident.model_validate({**store.incident.model_dump(), **incident_changes})
    builder = EvidenceStore(incident=incident, topology=topology)
    for evidence_id in store.evidence_ids:
        builder.add(store.get(evidence_id))
    return builder.seal()


def test_output_rejects_a_different_store(truth, store, topology):
    other = _other_store(store, topology, title="Another title")

    with pytest.raises(GroundTruthMismatchError, match="fingerprint"):
        SimulationOutput(store=other, ground_truth=truth)


def test_output_rejects_ground_truth_for_other_evidence(truth, store, topology):
    roles = dict(truth.evidence_roles)
    roles.pop(next(iter(roles)))

    with pytest.raises(GroundTruthMismatchError, match="unlabelled"):
        SimulationOutput(
            store=store, ground_truth=GroundTruth(**_fields(truth, evidence_roles=roles))
        )


def test_output_rejects_inconsistent_roles(truth, store):
    roles = {**truth.component_roles, "order-service": R.UNAFFECTED}

    with pytest.raises(GroundTruthMismatchError, match="unaffected component order-service"):
        SimulationOutput(
            store=store, ground_truth=GroundTruth(**_fields(truth, component_roles=roles))
        )


def test_output_rejects_a_component_without_a_role(truth, store):
    # Without a topology, an item from an unlabelled component is still caught.
    roles = {k: v for k, v in truth.component_roles.items() if k != "payment-service"}

    with pytest.raises(GroundTruthMismatchError, match="payment-service, which has no role"):
        SimulationOutput(
            store=store, ground_truth=GroundTruth(**_fields(truth, component_roles=roles))
        )


def test_output_rejects_a_tampered_store(truth, store):
    object.__setattr__(store.incident, "title", "Tampered")

    with pytest.raises(EvidenceIntegrityError):
        SimulationOutput(store=store, ground_truth=truth)


@pytest.mark.parametrize("which", ["store", "ground_truth"])
def test_output_argument_types(output, which, scenario, topology):
    values = {"store": output.store, "ground_truth": output.ground_truth}
    values[which] = SimpleNamespace(**{"fingerprint": STORE_FINGERPRINT})

    with pytest.raises(TypeError, match=f"{which} must be"):
        SimulationOutput(**values)

    run = run_cache_outage(scenario=scenario, topology=topology)
    with pytest.raises(TypeError, match="store must be"):
        SimulationOutput(store=run, ground_truth=output.ground_truth)


def test_output_is_immutable(output, store, truth):
    with pytest.raises(AttributeError, match="immutable"):
        output.ground_truth = truth
    with pytest.raises(AttributeError, match="immutable"):
        output._values = ()
    with pytest.raises(AttributeError, match="immutable"):
        del output.store
    with pytest.raises(AttributeError, match="immutable"):
        output.__init__(store=store, ground_truth=truth)
    with pytest.raises(AttributeError):
        output.extra = 1


def test_output_cannot_be_copied_pickled_or_subclassed(output):
    for action in (pickle.dumps, copy.copy, copy.deepcopy):
        with pytest.raises(TypeError, match="cannot be pickled or copied"):
            action(output)

    with pytest.raises(TypeError, match="cannot be subclassed"):
        type("Sub", (SimulationOutput,), {})


def test_output_has_no_combined_serialization(output):
    with pytest.raises(TypeError):
        json.dumps(output)
    assert not hasattr(output, "model_dump")
    assert not hasattr(output, "__dict__")


def test_output_repr_shows_no_hidden_value(output):
    text = repr(output)

    assert text == f"SimulationOutput(incident_id={output.store.incident.id!r})"
    for hidden in ("redis_outage", "diagnose", "root_cause", SCENARIO_ID):
        assert hidden not in text


# --- Observable serialization: no hidden truth ----------------------------------------------


def _hidden_strings(truth) -> set[str]:
    return (
        FAULT_CATEGORY_VALUES
        | COMPONENT_ROLE_VALUES
        | EVIDENCE_ROLE_VALUES
        | EXPECTED_OUTCOME_VALUES
        | {
            truth.scenario_id,
            truth.store_fingerprint,
            "ground_truth",
            "GroundTruth",
            "expected_outcome",
            "component_roles",
            "evidence_roles",
            "resolved_config",
            "propagation",
            "fallback_protection",
            "store_fingerprint",
        }
    )


def test_observable_serialization_holds_no_hidden_truth(output):
    data = output.store.canonical_bytes().decode("utf-8")
    store = output.store
    per_item = "\n".join(store.get(i).model_dump_json() for i in store.evidence_ids)
    incident = store.incident.model_dump_json()

    for text in (data, per_item, incident):
        leaked = sorted(s for s in _hidden_strings(output.ground_truth) if s in text)
        assert leaked == []


def test_observable_serialization_has_no_role_keys(output):
    envelope = json.loads(output.store.canonical_bytes())
    keys: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            keys.update(value)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(envelope)
    assert set(envelope) == {"schema_version", "incident", "evidence"}
    assert keys.isdisjoint({"role", "roles", "label", "labels", "root_cause", "ground_truth"})


# --- Import boundaries ------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def test_only_simulation_imports_labelling_and_the_output():
    # S11: fault_labelling is hidden labelling too; it shares LabellingError.
    hidden = {
        "sentinelops.simulation.labelling",
        "sentinelops.simulation.fault_labelling",
        "sentinelops.simulation.run",
    }
    importers = sorted(
        str(path.relative_to(SRC_DIR / "sentinelops"))
        for path in (SRC_DIR / "sentinelops").rglob("*.py")
        if _imports(path) & hidden
    )

    assert importers == ["simulation/fault_labelling.py", "simulation/run.py"]


_ISOLATION_SCRIPT = """
import sys
sys.path.insert(0, sys.argv[1])
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import load_sealed_store
topology_json, data = sys.stdin.buffer.read().split(b"\\n", 1)
store = load_sealed_store(data, topology=ServiceTopology.model_validate_json(topology_json))
print(store.fingerprint, len(store.evidence_ids))
hidden = ("sentinelops.simulation", "sentinelops.evaluation")
print(sorted(m for m in sys.modules if m.startswith(hidden)))
"""


def test_the_observable_store_loads_without_simulation(output, topology):
    payload = topology.model_dump_json().encode() + b"\n" + output.store.canonical_bytes()

    result = subprocess.run(
        [sys.executable, "-c", _ISOLATION_SCRIPT, str(SRC_DIR)],
        input=payload,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        check=True,
    )

    assert result.stdout.decode().splitlines() == [f"{STORE_FINGERPRINT} 653", "[]"]
