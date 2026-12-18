"""GroundTruth model and validate_ground_truth (S5; ADR-003; DOMAIN_MODEL.md §6.1)."""

import ast
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
from pydantic import ValidationError
from test_schema_label_leakage import (  # the T2 label contract, written literally there
    COMPONENT_ROLE_VALUES,
    EVIDENCE_ROLE_VALUES,
    EXPECTED_OUTCOME_VALUES,
    FAULT_CATEGORY_VALUES,
)

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.errors import (
    IncompatibleRootCauseComponentError,
    UnknownRootCauseComponentError,
)
from sentinelops.domain.incident import Incident
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import load_sealed_store
from sentinelops.evidence.store import EvidenceIntegrityError, EvidenceStore
from sentinelops.simulation.ground_truth import (
    ComponentRole,
    EvidenceRole,
    GroundTruth,
    GroundTruthMismatchError,
    validate_ground_truth,
)
from sentinelops.simulation.run import run_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.models import ExpectedOutcome, FaultCategory
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import ResolvedScenarioConfig

BACKEND_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_DIR / "src" / "sentinelops"
SCENARIOS_DIR = BACKEND_DIR.parent / "simulation" / "scenarios"
SCENARIO_ID = "redis-outage-protected-fallback-01"
OUTAGE_START = datetime.fromisoformat("2026-12-03T10:30:00+00:00")

R = ComponentRole
E = EvidenceRole

# Decision 2, written literally.
COMPONENT_ROLES = {
    "redis-cache": R.ROOT_CAUSE,
    "order-service": R.PROPAGATED,
    "inventory-service": R.PROPAGATED,
    "database": R.PROPAGATED,
    "payment-service": R.UNAFFECTED,
}


# --- Fixtures -----------------------------------------------------------------------


@pytest.fixture
def run(topology):
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    return run_cache_outage(scenario=scenario, topology=topology)


def _incident(observable):
    return Incident(
        id=observable.incident_id,
        title="Elevated response times on order-service",
        severity="sev3",
        status="open",
        reported_service_id="order-service",
        detected_at=observable.window_start + timedelta(minutes=35),
        window_start=observable.window_start,
        window_end=observable.window_end,
    )


def _labelled_items(observable):
    """Seven real fixture items with their Decision 1 roles, as (item, role) pairs."""

    def first(items, predicate):
        return next(item for item in items if predicate(item))

    during = lambda item: item.timestamp >= OUTAGE_START  # noqa: E731
    checks, logs, metrics = (
        observable.health_checks,
        observable.log_events,
        observable.metric_snapshots,
    )
    return [
        # Redis unhealthy liveness → root_cause_signal.
        (
            first(
                checks,
                lambda c: (
                    c.service_id == "redis-cache"
                    and c.check_type.value == "liveness"
                    and c.status.value == "unhealthy"
                ),
            ),
            E.ROOT_CAUSE_SIGNAL,
        ),
        # A healthy check → background_noise.
        (checks[0], E.BACKGROUND_NOISE),
        # CacheUnavailableError warning → root_cause_signal.
        (first(logs, lambda e: e.error_type == "CacheUnavailableError"), E.ROOT_CAUSE_SIGNAL),
        # payment-service background log → background_noise.
        (first(logs, lambda e: e.service_id == "payment-service"), E.BACKGROUND_NOISE),
        # Order snapshot during the outage → root_cause_signal.
        (
            first(metrics, lambda m: m.service_id == "order-service" and during(m)),
            E.ROOT_CAUSE_SIGNAL,
        ),
        # Database snapshot during the outage → propagated_symptom.
        (
            first(metrics, lambda m: m.service_id == "database" and during(m)),
            E.PROPAGATED_SYMPTOM,
        ),
        # Database snapshot before the outage → background_noise.
        (metrics[0], E.BACKGROUND_NOISE),
    ]


@pytest.fixture
def labelled(run):
    return _labelled_items(run.observable)


@pytest.fixture
def store(run, topology, labelled):
    builder = EvidenceStore(incident=_incident(run.observable), topology=topology)
    for item, _ in labelled:
        builder.add(item)
    return builder.seal()


@pytest.fixture
def fields(run, store, labelled):
    return {
        "scenario_id": SCENARIO_ID,
        "root_cause": RootCause(
            category=RootCauseCategory.REDIS_OUTAGE, component_id="redis-cache"
        ),
        "expected_outcome": ExpectedOutcome.DIAGNOSE,
        "component_roles": dict(COMPONENT_ROLES),
        "evidence_roles": {item.id: role for item, role in labelled},
        "resolved_config": run.resolved_config,
        "propagation": run.propagation,
        "store_fingerprint": store.fingerprint,
    }


@pytest.fixture
def truth(fields):
    return GroundTruth(**fields)


def _make(fields, **overrides):
    return GroundTruth(**{**fields, **overrides})


def _without_payment(topology):
    return ServiceTopology(
        services=[s for s in topology.services if s.id != "payment-service"],
        dependencies=[
            d for d in topology.dependencies if "payment-service" not in (d.source_id, d.target_id)
        ],
    )


# --- Enums --------------------------------------------------------------------------------


def test_role_and_outcome_values_equal_the_label_contract():
    # Full equality with the T2 contract lists (the M8.2 "label pin" follow-up).
    assert {r.value for r in ComponentRole} == COMPONENT_ROLE_VALUES
    assert {r.value for r in EvidenceRole} == EVIDENCE_ROLE_VALUES
    assert {o.value for o in ExpectedOutcome} == EXPECTED_OUTCOME_VALUES
    assert {c.value for c in FaultCategory} == FAULT_CATEGORY_VALUES
    assert {c.value for c in RootCauseCategory} == FAULT_CATEGORY_VALUES


def test_enum_members_are_exact():
    assert [r.value for r in ComponentRole] == ["root_cause", "propagated", "unaffected"]
    assert [r.value for r in EvidenceRole] == [
        "root_cause_signal",
        "propagated_symptom",
        "background_noise",
        "misleading",
        "adversarial",
    ]
    assert [o.value for o in ExpectedOutcome] == ["diagnose", "abstain"]


# --- Valid construction ------------------------------------------------------------------


def test_valid_ground_truth(truth, store, topology, run):
    assert truth.root_cause.component_id == "redis-cache"
    assert truth.expected_outcome is ExpectedOutcome.DIAGNOSE
    assert truth.resolved_config is run.resolved_config
    assert truth.propagation is run.propagation
    assert truth.store_fingerprint == store.fingerprint
    assert validate_ground_truth(truth, store=store, topology=topology) is None


def test_field_set_is_exact():
    assert set(GroundTruth.model_fields) == {
        "scenario_id",
        "root_cause",
        "expected_outcome",
        "component_roles",
        "evidence_roles",
        "resolved_config",
        "propagation",
        "store_fingerprint",
    }


def test_abstain_needs_no_signal(fields):
    roles = {key: E.BACKGROUND_NOISE for key in fields["evidence_roles"]}

    truth = _make(fields, expected_outcome=ExpectedOutcome.ABSTAIN, evidence_roles=roles)

    assert truth.expected_outcome is ExpectedOutcome.ABSTAIN


def test_role_mappings_are_sorted_read_only_copies(fields):
    source = dict(reversed(list(fields["component_roles"].items())))
    truth = _make(fields, component_roles=source)

    assert type(truth.component_roles) is MappingProxyType
    assert type(truth.evidence_roles) is MappingProxyType
    assert list(truth.component_roles) == sorted(COMPONENT_ROLES)
    assert list(truth.evidence_roles) == sorted(fields["evidence_roles"])

    source["payment-service"] = R.ROOT_CAUSE
    assert truth.component_roles["payment-service"] is R.UNAFFECTED


# --- Immutability ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["scenario_id", "root_cause", "store_fingerprint", "evidence_roles"]
)
def test_fields_cannot_be_assigned(truth, name):
    with pytest.raises(ValidationError):
        setattr(truth, name, None)


def test_nested_mappings_cannot_be_mutated(truth):
    with pytest.raises(TypeError):
        truth.component_roles["payment-service"] = R.ROOT_CAUSE
    with pytest.raises(TypeError):
        del truth.component_roles["database"]
    with pytest.raises(TypeError):
        truth.evidence_roles[next(iter(truth.evidence_roles))] = E.MISLEADING
    with pytest.raises(AttributeError):
        truth.evidence_roles.clear()


def test_nested_models_are_frozen(truth):
    with pytest.raises(ValidationError):
        truth.root_cause.component_id = "database"
    with pytest.raises(ValidationError):
        truth.resolved_config.profile = "x"


def test_extra_fields_are_forbidden(fields):
    with pytest.raises(ValidationError):
        _make(fields, seed=1042)


# --- Field types --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("scenario_id", "Bad Id"),
        ("scenario_id", b"redis-outage-protected-fallback-01"),
        ("expected_outcome", "diagnose"),
        ("expected_outcome", "fail"),
        ("expected_outcome", "failed"),
        ("expected_outcome", None),
        ("store_fingerprint", "A" * 64),
        ("store_fingerprint", "0" * 63),
        ("store_fingerprint", b"0" * 64),
        ("component_roles", [("redis-cache", R.ROOT_CAUSE)]),
        ("component_roles", {"Redis Cache": R.ROOT_CAUSE}),
        ("evidence_roles", {"not-an-id": E.BACKGROUND_NOISE}),
        ("resolved_config", None),
        ("propagation", {}),
    ],
    ids=lambda v: repr(v)[:30],
)
def test_invalid_field_values_are_rejected(fields, name, value):
    with pytest.raises(ValidationError):
        _make(fields, **{name: value})


@pytest.mark.parametrize("role", ["root_cause", b"root_cause", "ROOT_CAUSE", 1])
def test_component_role_values_must_be_enum_members(fields, role):
    roles = {**fields["component_roles"], "payment-service": role}

    with pytest.raises(ValidationError):
        _make(fields, component_roles=roles)


def test_evidence_role_values_must_be_enum_members(fields):
    key = next(iter(fields["evidence_roles"]))
    roles = {**fields["evidence_roles"], key: "background_noise"}

    with pytest.raises(ValidationError):
        _make(fields, evidence_roles=roles)


def test_expected_outcome_cannot_be_another_enum(fields):
    with pytest.raises(ValidationError):
        _make(fields, expected_outcome=EvidenceRole.MISLEADING)


# --- Model rules ---------------------------------------------------------------------------


def test_root_cause_must_match_the_resolved_category(fields):
    with pytest.raises(ValidationError, match="does not match the resolved configuration"):
        _make(
            fields,
            root_cause=RootCause(
                category=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION, component_id="database"
            ),
        )


def test_a_category_needs_its_own_propagation_record(fields):
    # S11: every category is supported, each with its own record type (ADR-019).
    data = fields["resolved_config"].model_dump(mode="json")
    data.update(
        fault_category="payment_service_failure",
        fault=None,
        fallback_protection={"enabled": False, "db_connection_utilisation_ceiling": None},
    )
    other = ResolvedScenarioConfig.model_validate_json(json.dumps(data))
    root = RootCause(
        category=RootCauseCategory.PAYMENT_SERVICE_FAILURE, component_id="payment-service"
    )
    roles = {**COMPONENT_ROLES, "redis-cache": R.UNAFFECTED, "payment-service": R.ROOT_CAUSE}

    with pytest.raises(
        ValidationError, match="needs a PaymentFailureRecord, got PropagationRecord"
    ):
        _make(fields, resolved_config=other, root_cause=root, component_roles=roles)


@pytest.mark.parametrize(
    "roles",
    [
        {**COMPONENT_ROLES, "redis-cache": R.PROPAGATED},
        {**COMPONENT_ROLES, "database": R.ROOT_CAUSE},
        {**COMPONENT_ROLES, "redis-cache": R.UNAFFECTED, "database": R.ROOT_CAUSE},
        {k: v for k, v in COMPONENT_ROLES.items() if k != "redis-cache"},
    ],
    ids=["root-not-root", "two-roots", "wrong-root", "root-missing"],
)
def test_component_roles_must_match_the_root_cause(fields, roles):
    with pytest.raises(ValidationError, match="exactly one component must have role root_cause"):
        _make(fields, component_roles=roles)


def test_evidence_must_belong_to_one_incident(fields):
    roles = {**fields["evidence_roles"], "INC-000000-LOG-0001": E.BACKGROUND_NOISE}

    with pytest.raises(ValidationError, match="more than one incident"):
        _make(fields, evidence_roles=roles)


def test_diagnose_needs_a_root_cause_signal(fields):
    roles = {
        key: (E.BACKGROUND_NOISE if role is E.ROOT_CAUSE_SIGNAL else role)
        for key, role in fields["evidence_roles"].items()
    }

    with pytest.raises(ValidationError, match="needs at least one root_cause_signal"):
        _make(fields, evidence_roles=roles)


# --- Serialization -------------------------------------------------------------------------


def test_json_round_trip(truth):
    data = truth.model_dump_json()

    assert GroundTruth.model_validate_json(data) == truth
    dumped = json.loads(data)
    assert dumped["component_roles"] == {k: v.value for k, v in sorted(COMPONENT_ROLES.items())}
    assert dumped["expected_outcome"] == "diagnose"
    assert dumped["root_cause"] == {"category": "redis_outage", "component_id": "redis-cache"}


def test_python_round_trip(truth):
    assert GroundTruth.model_validate(truth.model_dump()) == truth


@pytest.mark.parametrize("where", ["component_roles", "evidence_roles", "root"])
def test_json_with_duplicate_keys_is_rejected(truth, where):
    data = truth.model_dump_json()
    if where == "root":
        data = data[:-1] + ',"scenario_id":"' + SCENARIO_ID + '"}'
    elif where == "component_roles":
        data = data.replace(
            '"database":"propagated"', '"database":"propagated","database":"unaffected"'
        )
    else:
        key = next(iter(truth.evidence_roles))
        role = truth.evidence_roles[key].value
        data = data.replace(f'"{key}":"{role}"', f'"{key}":"{role}","{key}":"misleading"')

    with pytest.raises(ValueError, match="duplicate JSON object keys"):
        GroundTruth.model_validate_json(data)


# --- validate_ground_truth: store and topology ---------------------------------------------


@pytest.mark.parametrize(
    "argument",
    ["ground_truth", "store", "topology"],
)
def test_validation_argument_types(truth, store, topology, argument):
    values = {"ground_truth": truth, "store": store, "topology": topology}
    values[argument] = SimpleNamespace(**{"fingerprint": store.fingerprint})

    with pytest.raises(TypeError, match=f"{argument} must be"):
        validate_ground_truth(
            values["ground_truth"], store=values["store"], topology=values["topology"]
        )


def test_fingerprint_mismatch(fields, store, topology):
    truth = _make(fields, store_fingerprint="0" * 64)

    with pytest.raises(GroundTruthMismatchError, match="does not match the trusted fingerprint"):
        validate_ground_truth(truth, store=store, topology=topology)


def test_validly_tampered_store_is_not_the_original(truth, store, topology):
    # A consistent, canonical edit loads (S4) but cannot pass as the labelled store.
    envelope = json.loads(store.canonical_bytes())
    envelope["incident"]["title"] = "Another title"
    data = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    tampered = load_sealed_store(data, topology=topology)

    assert tampered.evidence_ids == store.evidence_ids
    with pytest.raises(GroundTruthMismatchError, match="fingerprint"):
        validate_ground_truth(truth, store=tampered, topology=topology)


def test_reloaded_original_store_is_accepted(truth, store, topology):
    reloaded = load_sealed_store(store.canonical_bytes(), topology=topology)

    validate_ground_truth(truth, store=reloaded, topology=topology)


def test_wrong_store_is_rejected(fields, run, topology, labelled):
    builder = EvidenceStore(incident=_incident(run.observable), topology=topology)
    for item, _ in labelled[:-1]:
        builder.add(item)
    other = builder.seal()

    with pytest.raises(GroundTruthMismatchError, match="fingerprint"):
        validate_ground_truth(GroundTruth(**fields), store=other, topology=topology)


def test_in_memory_tampering_of_the_store_is_caught_first(truth, store, topology):
    object.__setattr__(store.incident, "title", "Tampered")

    with pytest.raises(EvidenceIntegrityError):
        validate_ground_truth(truth, store=store, topology=topology)


def test_incident_window_must_match_the_configuration(fields, run, topology, labelled):
    incident = _incident(run.observable).model_copy(
        update={"window_end": run.observable.window_end + timedelta(minutes=1)}
    )
    builder = EvidenceStore(incident=incident, topology=topology)
    for item, _ in labelled:
        builder.add(item)
    other = builder.seal()

    truth = _make(fields, store_fingerprint=other.fingerprint)
    with pytest.raises(GroundTruthMismatchError, match="window"):
        validate_ground_truth(truth, store=other, topology=topology)


def test_wrong_topology_is_rejected(truth, store, topology):
    smaller = _without_payment(topology)

    with pytest.raises(GroundTruthMismatchError, match=r"unknown \['payment-service'\]"):
        validate_ground_truth(truth, store=store, topology=smaller)


def test_unknown_and_unlabelled_components(fields, store, topology):
    roles = {**COMPONENT_ROLES, "billing-service": R.UNAFFECTED}
    with pytest.raises(GroundTruthMismatchError, match=r"unknown \['billing-service'\]"):
        validate_ground_truth(_make(fields, component_roles=roles), store=store, topology=topology)

    roles = {k: v for k, v in COMPONENT_ROLES.items() if k != "payment-service"}
    with pytest.raises(GroundTruthMismatchError, match=r"unlabelled \['payment-service'\]"):
        validate_ground_truth(_make(fields, component_roles=roles), store=store, topology=topology)


def test_root_cause_must_fit_the_topology(fields, store, topology):
    # A topology whose cache is called something else: the component is unknown.
    renamed = ServiceTopology(
        services=[
            s
            if s.id != "redis-cache"
            else Service(id="session-cache", display_name="session-cache", kind=s.kind)
            for s in topology.services
        ],
        dependencies=[
            d.model_copy(update={"target_id": "session-cache"})
            if d.target_id == "redis-cache"
            else d
            for d in topology.dependencies
        ],
    )
    with pytest.raises(UnknownRootCauseComponentError):
        validate_ground_truth(GroundTruth(**fields), store=store, topology=renamed)

    # The same name with an incompatible kind.
    rekinded = ServiceTopology(
        services=[
            s
            if s.id != "redis-cache"
            else Service(id=s.id, display_name=s.display_name, kind=ServiceKind.DATABASE)
            for s in topology.services
        ],
        # Cache edges cannot point at a database-kind service, so drop them.
        dependencies=[d for d in topology.dependencies if d.target_id != "redis-cache"],
    )
    with pytest.raises(IncompatibleRootCauseComponentError):
        validate_ground_truth(GroundTruth(**fields), store=store, topology=rekinded)


def test_evidence_absent_from_the_store(fields, store, topology):
    roles = {**fields["evidence_roles"], "INC-AB4B24-LOG-9999": E.BACKGROUND_NOISE}

    with pytest.raises(
        GroundTruthMismatchError, match=r"not in the store \['INC-AB4B24-LOG-9999'\]"
    ):
        validate_ground_truth(_make(fields, evidence_roles=roles), store=store, topology=topology)


def test_unlabelled_store_evidence(fields, store, topology):
    roles = dict(fields["evidence_roles"])
    dropped = next(key for key, role in roles.items() if role is E.BACKGROUND_NOISE)
    del roles[dropped]

    with pytest.raises(GroundTruthMismatchError, match=rf"unlabelled \['{dropped}'\]"):
        validate_ground_truth(_make(fields, evidence_roles=roles), store=store, topology=topology)


def test_signal_from_an_unaffected_component(fields, store, topology, labelled):
    payment = next(item for item, _ in labelled if item.service_id == "payment-service")
    roles = {**fields["evidence_roles"], payment.id: E.ROOT_CAUSE_SIGNAL}

    with pytest.raises(GroundTruthMismatchError, match="unaffected component payment-service"):
        validate_ground_truth(_make(fields, evidence_roles=roles), store=store, topology=topology)


def test_symptom_from_an_unaffected_component(fields, store, topology, labelled):
    payment = next(item for item, _ in labelled if item.service_id == "payment-service")
    roles = {**fields["evidence_roles"], payment.id: E.PROPAGATED_SYMPTOM}

    with pytest.raises(GroundTruthMismatchError, match="unaffected component"):
        validate_ground_truth(_make(fields, evidence_roles=roles), store=store, topology=topology)


def test_symptom_from_the_root_component(fields, store, topology, labelled):
    redis = next(item for item, _ in labelled if item.service_id == "redis-cache")
    roles = {**fields["evidence_roles"], redis.id: E.PROPAGATED_SYMPTOM}
    roles[next(i.id for i, _ in labelled if i.service_id == "order-service")] = E.ROOT_CAUSE_SIGNAL

    with pytest.raises(GroundTruthMismatchError, match="root-cause component redis-cache"):
        validate_ground_truth(_make(fields, evidence_roles=roles), store=store, topology=topology)


def test_misleading_and_background_roles_are_allowed_anywhere(fields, store, topology, labelled):
    payment = next(item for item, _ in labelled if item.service_id == "payment-service")
    roles = {**fields["evidence_roles"], payment.id: E.MISLEADING}

    validate_ground_truth(_make(fields, evidence_roles=roles), store=store, topology=topology)


# --- Isolation ------------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def test_only_simulation_modules_import_ground_truth():
    importers = sorted(
        str(path.relative_to(SRC_DIR))
        for path in SRC_DIR.rglob("*.py")
        if "sentinelops.simulation.ground_truth" in _imports(path)
    )

    # S6 added simulation/labelling.py, S11 fault_propagation.py; the invariant
    # is the next line.
    assert importers == [
        "simulation/fault_labelling.py",
        "simulation/fault_propagation.py",
        "simulation/labelling.py",
        "simulation/propagation.py",
        "simulation/run.py",
    ]
    assert all(path.startswith("simulation/") for path in importers)


_ISOLATION_SCRIPT = """
import importlib, pkgutil, sys
import sentinelops.domain, sentinelops.evidence
for package in (sentinelops.domain, sentinelops.evidence):
    for module in pkgutil.iter_modules(package.__path__):
        importlib.import_module(f"{package.__name__}.{module.name}")
print(sorted(m for m in sys.modules if m.startswith("sentinelops.simulation")))
"""


def test_domain_and_evidence_never_load_ground_truth():
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC_DIR.parent), env.get("PYTHONPATH")]))

    result = subprocess.run(
        [sys.executable, "-c", _ISOLATION_SCRIPT],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"


def test_repr_and_schema_are_not_evidence(truth, store):
    # GroundTruth is never part of the store's canonical bytes.
    assert truth.store_fingerprint.encode() not in store.canonical_bytes()
    assert SCENARIO_ID.encode() not in store.canonical_bytes()
