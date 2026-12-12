"""EvidenceStore builder and SealedEvidenceStore (ADR-006; DOMAIN_MODEL.md §6.3, §6.5)."""

import copy
import gc
import hashlib
import json
import os
import pickle
import random
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import HealthCheckType, HealthStatus, IncidentStatus, LogLevel
from sentinelops.domain.errors import (
    DomainError,
    UnknownDependencyEdgeError,
    UnknownHealthCheckServiceError,
    UnknownLogEventServiceError,
    UnknownMetricServiceError,
)
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.incident import Incident
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence import store as store_module
from sentinelops.evidence.bundle import ObservableEvidence
from sentinelops.evidence.canonical import canonical_bytes, fingerprint
from sentinelops.evidence.store import (
    SCHEMA_VERSION,
    EvidenceIntegrityError,
    EvidenceRejectedError,
    EvidenceStore,
    EvidenceStoreError,
    EvidenceStoreSealedError,
    InvalidStoreIncidentError,
    SealedEvidenceStore,
)
from sentinelops.evidence.validation import validate_log_event_topology
from sentinelops.simulation.run import run_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCENARIOS_DIR = BACKEND_DIR.parent / "simulation" / "scenarios"
SCENARIO_ID = "redis-outage-protected-fallback-01"

# Canonical fingerprint of the full fixture store (653 items) with the incident
# from ``_incident()``. Recorded from this implementation at S3 as a regression
# pin; it is not one of the six M7-M8.3 fingerprints.
FIXTURE_STORE_FINGERPRINT = "3dd2dd35319695c40b8fd22fc2e8b42cbc29f5e7a5dc27ca6b9517a56b2a523a"


# --- Fixtures and helpers ------------------------------------------------------------


@pytest.fixture
def observable(topology):
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    return run_cache_outage(scenario=scenario, topology=topology).observable


def _incident(observable, **overrides):
    data = {
        "id": observable.incident_id,
        "title": "Elevated response times on order-service",
        "severity": "sev3",
        "status": IncidentStatus.OPEN,
        "reported_service_id": "order-service",
        "detected_at": observable.window_start + timedelta(minutes=35),
        "window_start": observable.window_start,
        "window_end": observable.window_end,
    }
    data.update(overrides)
    return Incident(**data)


def _all(observable):
    return (*observable.metric_snapshots, *observable.log_events, *observable.health_checks)


@pytest.fixture
def incident(observable):
    return _incident(observable)


@pytest.fixture
def builder(incident, topology):
    return EvidenceStore(incident=incident, topology=topology)


@pytest.fixture
def sealed(builder, observable):
    for item in _all(observable):
        builder.add(item)
    return builder.seal()


def _health(observable, **overrides):
    data = {
        "id": f"{observable.incident_id}-HC-9001",
        "incident_id": observable.incident_id,
        "service_id": "order-service",
        "timestamp": observable.window_start,
        "check_type": HealthCheckType.LIVENESS,
        "status": HealthStatus.HEALTHY,
    }
    data.update(overrides)
    return HealthCheckResult(**data)


def _log(observable, **overrides):
    data = {
        "id": f"{observable.incident_id}-LOG-9001",
        "incident_id": observable.incident_id,
        "service_id": "order-service",
        "timestamp": observable.window_start,
        "level": LogLevel.INFO,
        "message": "hello",
    }
    data.update(overrides)
    return LogEvent(**data)


def _without_payment(topology):
    return ServiceTopology(
        services=[s for s in topology.services if s.id != "payment-service"],
        dependencies=[
            d for d in topology.dependencies if "payment-service" not in (d.source_id, d.target_id)
        ],
    )


def _contents(store):
    return [
        item.model_dump_json()
        for item in store.metric_snapshots + store.log_events + store.health_checks
    ]


# --- Builder: construction ------------------------------------------------------------


def test_builder_starts_empty_and_open(builder, incident):
    assert len(builder) == 0
    assert builder.incident is incident
    assert repr(builder) == "EvidenceStore(incident_id='INC-AB4B24', items=0, open)"


@pytest.mark.parametrize("value", [None, {}, SimpleNamespace(id="INC-AB4B24")], ids=repr)
def test_incident_must_be_an_incident(topology, value):
    with pytest.raises(TypeError, match="incident must be an Incident"):
        EvidenceStore(incident=value, topology=topology)


def test_incident_subclass_is_rejected(observable, topology):
    class Special(Incident):
        pass

    incident = Special(**_incident(observable).model_dump())

    with pytest.raises(TypeError, match="incident must be an Incident, got Special"):
        EvidenceStore(incident=incident, topology=topology)


@pytest.mark.parametrize("value", [None, [], {"services": []}], ids=repr)
def test_topology_must_be_a_service_topology(incident, value):
    with pytest.raises(TypeError, match="topology must be a ServiceTopology"):
        EvidenceStore(incident=incident, topology=value)


def test_topology_subclass_is_rejected(incident, topology):
    class Special(ServiceTopology):
        pass

    special = Special(services=topology.services, dependencies=topology.dependencies)

    with pytest.raises(TypeError, match="got Special"):
        EvidenceStore(incident=incident, topology=special)


@pytest.mark.parametrize(
    "status",
    [s for s in IncidentStatus if s is not IncidentStatus.OPEN],
    ids=lambda s: s.value,
)
def test_incident_must_be_open(observable, topology, status):
    incident = _incident(observable, status=status)

    with pytest.raises(InvalidStoreIncidentError, match=f"must be open.*not {status.value}"):
        EvidenceStore(incident=incident, topology=topology)


def test_both_arguments_are_keyword_only(incident, topology):
    with pytest.raises(TypeError):
        EvidenceStore(incident, topology)


def test_reported_service_must_be_in_topology(observable, topology):
    incident = _incident(observable, reported_service_id="billing-service")

    with pytest.raises(
        InvalidStoreIncidentError,
        match="reported service does not exist in topology: billing-service",
    ):
        EvidenceStore(incident=incident, topology=topology)


# --- Builder: add ---------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["metric_snapshots", "log_events", "health_checks"])
def test_each_evidence_type_is_accepted(builder, observable, kind):
    item = getattr(observable, kind)[0]

    builder.add(item)

    assert len(builder) == 1
    assert getattr(builder.seal(), kind) == (item,)


def test_evidence_base_class_is_rejected(builder, observable):
    base = Evidence(
        id=f"{observable.incident_id}-LOG-0001",
        incident_id=observable.incident_id,
        service_id="order-service",
        timestamp=observable.window_start,
    )

    with pytest.raises(TypeError, match="exactly a MetricSnapshot, LogEvent or HealthCheckResult"):
        builder.add(base)
    assert len(builder) == 0


@pytest.mark.parametrize("base", [LogEvent, HealthCheckResult, MetricSnapshot])
def test_evidence_subclasses_are_rejected(builder, observable, base):
    source = {LogEvent: observable.log_events, HealthCheckResult: observable.health_checks}.get(
        base, observable.metric_snapshots
    )[0]
    subclass = type(f"Special{base.__name__}", (base,), {})
    item = subclass.model_validate(source.model_dump())

    with pytest.raises(TypeError, match=f"got Special{base.__name__}"):
        builder.add(item)
    assert len(builder) == 0


@pytest.mark.parametrize(
    "value",
    [None, {"id": "INC-AB4B24-LOG-0001"}, "INC-AB4B24-LOG-0001"],
    ids=repr,
)
def test_non_evidence_is_rejected(builder, value):
    with pytest.raises(TypeError):
        builder.add(value)


def test_observable_bundle_is_not_evidence(builder, observable):
    with pytest.raises(TypeError, match="got ObservableEvidence"):
        builder.add(observable)


def test_foreign_incident_is_rejected(builder, observable):
    foreign = _health(observable, id="INC-000000-HC-0001", incident_id="INC-000000")

    with pytest.raises(
        EvidenceRejectedError,
        match=r"^Evidence INC-000000-HC-0001 rejected: belongs to incident INC-000000$",
    ) as info:
        builder.add(foreign)
    assert info.value.evidence_id == "INC-000000-HC-0001"
    assert len(builder) == 0


@pytest.mark.parametrize(
    "offset",
    [-timedelta(microseconds=1), timedelta(hours=2, microseconds=1)],
    ids=["before-start", "after-end"],
)
def test_out_of_window_evidence_is_rejected(builder, observable, offset):
    item = _health(observable, timestamp=observable.window_start + offset)

    with pytest.raises(EvidenceRejectedError, match="outside the incident window"):
        builder.add(item)
    assert len(builder) == 0


def test_window_boundaries_are_inclusive(builder, observable):
    builder.add(_health(observable, timestamp=observable.window_start))
    builder.add(_health(observable, id="INC-AB4B24-HC-9002", timestamp=observable.window_end))

    assert len(builder) == 2


def test_duplicate_id_is_rejected(builder, observable):
    first = observable.log_events[0]
    builder.add(first)

    with pytest.raises(EvidenceRejectedError, match="duplicate evidence ID"):
        builder.add(first)
    with pytest.raises(EvidenceRejectedError, match="duplicate evidence ID"):
        builder.add(_log(observable, id=first.id, message="different content"))
    assert len(builder) == 1


def test_ids_are_unique_across_all_three_collections(builder, observable):
    # IDs carry their type segment, so the check is one ID set for all types.
    for item in _all(observable):
        builder.add(item)

    for item in (
        observable.metric_snapshots[5],
        observable.log_events[5],
        observable.health_checks[5],
    ):
        with pytest.raises(EvidenceRejectedError, match="duplicate evidence ID"):
            builder.add(item)
    assert len(builder) == 653


def test_unknown_service_is_rejected_for_each_type(observable, topology):
    builder = EvidenceStore(incident=_incident(observable), topology=_without_payment(topology))
    payment_metric = next(
        s for s in observable.metric_snapshots if s.service_id == "payment-service"
    )
    payment_log = next(e for e in observable.log_events if e.service_id == "payment-service")

    with pytest.raises(UnknownMetricServiceError):
        builder.add(payment_metric)
    with pytest.raises(UnknownLogEventServiceError, match="payment-service"):
        builder.add(payment_log)
    with pytest.raises(UnknownHealthCheckServiceError):
        builder.add(_health(observable, service_id="payment-service"))
    with pytest.raises(UnknownDependencyEdgeError):
        builder.add(
            _health(
                observable,
                check_type=HealthCheckType.DEPENDENCY,
                target_service_id="payment-service",
            )
        )
    assert len(builder) == 0


def test_topology_errors_are_domain_errors():
    assert issubclass(UnknownLogEventServiceError, DomainError)
    assert issubclass(EvidenceStoreError, DomainError)
    for error in (
        EvidenceStoreSealedError,
        InvalidStoreIncidentError,
        EvidenceRejectedError,
        EvidenceIntegrityError,
    ):
        assert issubclass(error, EvidenceStoreError)


def test_failed_add_leaves_the_builder_unchanged(builder, observable, incident, topology):
    good = observable.log_events[:3]
    for item in good:
        builder.add(item)

    failures = [
        _health(observable, id="INC-000000-HC-0001", incident_id="INC-000000"),
        _health(observable, timestamp=observable.window_end + timedelta(seconds=1)),
        good[1],
        _health(observable, service_id="billing-service"),
        "not evidence",
    ]
    for item in failures:
        with pytest.raises((EvidenceStoreError, DomainError, TypeError)):
            builder.add(item)

    reference = EvidenceStore(incident=incident, topology=topology)
    for item in good:
        reference.add(item)

    assert len(builder) == 3
    assert builder.seal().canonical_bytes() == reference.seal().canonical_bytes()


def test_log_event_topology_validation(observable, topology):
    validate_log_event_topology(observable.log_events[0], topology)

    with pytest.raises(UnknownLogEventServiceError) as info:
        validate_log_event_topology(_log(observable, service_id="billing-service"), topology)
    assert str(info.value) == "Log-event service does not exist in topology: billing-service"
    assert info.value.service_id == "billing-service"

    with pytest.raises(TypeError, match="event must be a LogEvent"):
        validate_log_event_topology(observable.health_checks[0], topology)
    with pytest.raises(TypeError, match="topology must be a ServiceTopology"):
        validate_log_event_topology(observable.log_events[0], None)


# --- Builder: sealing -------------------------------------------------------------------


def test_seal_returns_a_distinct_sealed_store(builder):
    sealed = builder.seal()

    assert type(sealed) is SealedEvidenceStore
    assert sealed is not builder


def test_add_after_seal_is_rejected(builder, observable):
    builder.seal()

    with pytest.raises(EvidenceStoreSealedError, match="INC-AB4B24 is sealed"):
        builder.add(observable.log_events[0])
    # Rejected before any other check, even for an invalid item.
    with pytest.raises(EvidenceStoreSealedError):
        builder.add("not evidence")
    assert len(builder) == 0


def test_second_seal_is_rejected(builder):
    builder.seal()

    with pytest.raises(EvidenceStoreSealedError):
        builder.seal()
    with pytest.raises(EvidenceStoreSealedError):
        builder.seal()
    assert repr(builder).endswith("sealed)")


def test_empty_store_can_be_sealed(builder):
    sealed = builder.seal()

    assert sealed.evidence_ids == ()
    assert json.loads(sealed.canonical_bytes())["evidence"] == []


def test_builder_is_not_assignable_subclassable_or_picklable(builder):
    with pytest.raises(AttributeError):
        builder._sealed = True
    with pytest.raises(AttributeError):
        builder._items = {}
    with pytest.raises(AttributeError):
        del builder._items
    with pytest.raises(TypeError):
        type("Special", (EvidenceStore,), {})
    with pytest.raises(TypeError):
        pickle.dumps(builder)
    with pytest.raises(TypeError):
        copy.copy(builder)


# --- Sealed store: contents -------------------------------------------------------------


def test_sealed_contents_equal_the_run_bundle(sealed, observable):
    assert sealed.observable == observable
    assert sealed.metric_snapshots == observable.metric_snapshots
    assert sealed.log_events == observable.log_events
    assert sealed.health_checks == observable.health_checks
    assert len(sealed.evidence_ids) == 653


def test_evidence_ids_are_sorted(sealed):
    ids = sealed.evidence_ids

    assert list(ids) == sorted(ids)
    assert ids[0] == "INC-AB4B24-HC-0001"
    assert ids[-1] == "INC-AB4B24-MET-0100"


def test_insertion_order_does_not_matter(incident, topology, observable, sealed):
    items = list(_all(observable))
    random.Random(7).shuffle(items)
    builder = EvidenceStore(incident=incident, topology=topology)
    for item in items:
        builder.add(item)

    other = builder.seal()

    assert other.canonical_bytes() == sealed.canonical_bytes()
    assert other.fingerprint == sealed.fingerprint
    assert _contents(other) == _contents(sealed)


def test_accessors_return_immutable_values(sealed):
    assert type(sealed.metric_snapshots) is tuple
    assert type(sealed.log_events) is tuple
    assert type(sealed.health_checks) is tuple
    assert type(sealed.evidence_ids) is tuple
    assert type(sealed.canonical_bytes()) is bytes
    assert sealed.incident.status is IncidentStatus.OPEN


def test_get_by_id(sealed, observable):
    item = observable.log_events[7]

    assert sealed.get(item.id) is item
    with pytest.raises(KeyError):
        sealed.get("INC-AB4B24-LOG-9999")
    with pytest.raises(TypeError):
        sealed.get(7)


def test_public_interface_has_no_mutators(sealed):
    public = {name for name in dir(sealed) if not name.startswith("_")}

    assert public == {
        "canonical_bytes",
        "evidence_ids",
        "fingerprint",
        "get",
        "health_checks",
        "incident",
        "log_events",
        "metric_snapshots",
        "observable",
        "verify",
    }


def test_repr_shows_identity_only(sealed):
    assert repr(sealed) == (
        f"SealedEvidenceStore(incident_id='INC-AB4B24', items=653, "
        f"fingerprint='{sealed.fingerprint[:12]}')"
    )


# --- Sealed store: immutability ---------------------------------------------------------


@pytest.mark.parametrize("name", ["_values", "incident", "fingerprint", "extra"])
def test_sealed_attributes_cannot_be_set(sealed, name):
    with pytest.raises(AttributeError):
        setattr(sealed, name, None)


@pytest.mark.parametrize("name", ["_values", "incident"])
def test_sealed_attributes_cannot_be_deleted(sealed, name):
    with pytest.raises(AttributeError):
        delattr(sealed, name)


def test_sealed_store_cannot_be_subclassed():
    with pytest.raises(TypeError, match="cannot be subclassed"):
        type("Special", (SealedEvidenceStore,), {})


def test_sealed_store_cannot_be_constructed_directly(sealed):
    with pytest.raises(TypeError, match="only by EvidenceStore.seal"):
        SealedEvidenceStore(
            object(),
            incident=sealed.incident,
            observable=sealed.observable,
            data=b"{}",
            digest="0" * 64,
        )


def test_sealed_store_init_cannot_run_twice(sealed):
    with pytest.raises(AttributeError, match="immutable"):
        sealed.__init__(
            store_module._SEAL_TOKEN,
            incident=sealed.incident,
            observable=sealed.observable,
            data=b"{}",
            digest="0" * 64,
        )


@pytest.mark.parametrize(
    "operation",
    [
        pickle.dumps,
        lambda s: pickle.dumps(s, protocol=0),
        copy.copy,
        copy.deepcopy,
        lambda s: s.__getstate__(),
        lambda s: s.__reduce__(),
        lambda s: s.__reduce_ex__(4),
        json.dumps,
    ],
    ids=["pickle", "pickle-0", "copy", "deepcopy", "getstate", "reduce", "reduce_ex", "json"],
)
def test_sealed_store_refuses_serialisation_and_copying(sealed, operation):
    with pytest.raises(TypeError):
        operation(sealed)


def test_sealed_store_has_no_instance_dict(sealed):
    assert not hasattr(sealed, "__dict__")


# --- Canonical envelope -------------------------------------------------------------------


def test_envelope_exact_bytes(observable, topology):
    builder = EvidenceStore(incident=_incident(observable), topology=topology)
    builder.add(observable.health_checks[0])
    builder.add(observable.metric_snapshots[0])
    builder.add(observable.log_events[0])

    assert builder.seal().canonical_bytes() == (
        b'{"evidence":['
        b'{"check_type":"liveness","detail":null,"id":"INC-AB4B24-HC-0001",'
        b'"incident_id":"INC-AB4B24","response_time_ms":null,"service_id":"database",'
        b'"status":"healthy","target_service_id":null,"timestamp":"2026-12-03T10:00:00.000000Z"},'
        b'{"attributes":{"errors":44,"interval_start":"2026-12-03T10:00:00.000000Z","requests":21600},'
        b'"error_type":null,"id":"INC-AB4B24-LOG-0001","incident_id":"INC-AB4B24","level":"info",'
        b'"message":"Periodic request summary","service_id":"inventory-service",'
        b'"timestamp":"2026-12-03T10:05:00.000000Z","trace_id":null},'
        b'{"id":"INC-AB4B24-MET-0001","incident_id":"INC-AB4B24","service_id":"database",'
        b'"timestamp":"2026-12-03T10:00:00.000000Z","values":{"db_connection_utilisation":0.35,'
        b'"db_connection_wait_ms":1.0,"db_connections_active":35.0,"db_connections_max":100.0,'
        b'"db_queries_per_s":248.88,"latency_p99_ms":20.0}}],'
        b'"incident":{"detected_at":"2026-12-03T10:35:00.000000Z","id":"INC-AB4B24",'
        b'"reported_service_id":"order-service","severity":"sev3","status":"open",'
        b'"title":"Elevated response times on order-service",'
        b'"window_end":"2026-12-03T12:00:00.000000Z","window_start":"2026-12-03T10:00:00.000000Z"},'
        b'"schema_version":1}'
    )


def test_envelope_structure(sealed):
    envelope = json.loads(sealed.canonical_bytes())

    assert set(envelope) == {"schema_version", "incident", "evidence"}
    assert envelope["schema_version"] == SCHEMA_VERSION == 1
    assert envelope["incident"] == json.loads(canonical_bytes(sealed.incident.model_dump()))
    assert [item["id"] for item in envelope["evidence"]] == list(sealed.evidence_ids)


def test_envelope_is_the_canonical_encoding_of_the_live_objects(sealed):
    envelope = {
        "schema_version": 1,
        "incident": sealed.incident.model_dump(mode="python"),
        "evidence": [sealed.get(i).model_dump(mode="python") for i in sealed.evidence_ids],
    }

    assert sealed.canonical_bytes() == canonical_bytes(envelope)
    assert sealed.fingerprint == fingerprint(envelope)


def test_fingerprint_is_sha256_of_the_bytes(sealed):
    assert sealed.fingerprint == hashlib.sha256(sealed.canonical_bytes()).hexdigest()


def test_fixture_store_fingerprint_is_pinned(sealed):
    assert sealed.fingerprint == FIXTURE_STORE_FINGERPRINT


@pytest.mark.parametrize(
    "label",
    [
        SCENARIO_ID,
        "redis_outage",
        "database_connection_exhaustion",
        "root_cause_signal",
        "propagated_symptom",
        "background_noise",
        "scenario_id",
        "fault_category",
        "expected_outcome",
        "ground_truth",
        '"seed"',
    ],
)
def test_envelope_has_no_hidden_labels(sealed, label):
    assert label.encode() not in sealed.canonical_bytes()


def test_incident_change_changes_the_fingerprint(observable, topology, sealed):
    builder = EvidenceStore(
        incident=_incident(observable, title="Something else"), topology=topology
    )
    for item in _all(observable):
        builder.add(item)

    assert builder.seal().fingerprint != sealed.fingerprint


_SCRIPT = """
import sys
from pathlib import Path
sys.path.insert(0, {tests!r})
from datetime import timedelta
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import Criticality, DependencyKind, ServiceKind
from sentinelops.domain.incident import Incident
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import EvidenceStore
from sentinelops.simulation.run import run_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

services = [Service(id=i, display_name=i, kind=k) for i, k in [
    ("order-service", ServiceKind.APPLICATION), ("payment-service", ServiceKind.APPLICATION),
    ("inventory-service", ServiceKind.APPLICATION), ("database", ServiceKind.DATABASE),
    ("redis-cache", ServiceKind.CACHE)]]
H, S = Criticality.HARD, Criticality.SOFT
deps = [Dependency(source_id=a, target_id=b, kind=k, criticality=c) for a, b, k, c in [
    ("order-service", "payment-service", DependencyKind.SYNC_RPC, H),
    ("order-service", "inventory-service", DependencyKind.SYNC_RPC, H),
    ("order-service", "database", DependencyKind.DATABASE, H),
    ("payment-service", "database", DependencyKind.DATABASE, H),
    ("inventory-service", "database", DependencyKind.DATABASE, H),
    ("inventory-service", "redis-cache", DependencyKind.CACHE, S),
    ("order-service", "redis-cache", DependencyKind.CACHE, S)]]
topology = ServiceTopology(services=services, dependencies=deps)
scenario = load_scenarios(Path({scenarios!r}), ScenarioRegistry()).get({scenario_id!r})
o = run_cache_outage(scenario=scenario, topology=topology).observable
incident = Incident(id=o.incident_id, title="Elevated response times on order-service",
    severity="sev3", status="open", reported_service_id="order-service",
    detected_at=o.window_start + timedelta(minutes=35), window_start=o.window_start,
    window_end=o.window_end)
builder = EvidenceStore(incident=incident, topology=topology)
# Ordered by str hash, so the insertion order depends on the hash seed.
items = [*o.metric_snapshots, *o.log_events, *o.health_checks]
for item in sorted(items, key=lambda i: hash(i.id)):
    builder.add(item)
sys.stdout.write(builder.seal().fingerprint)
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    script = _SCRIPT.format(
        tests=str(BACKEND_DIR / "tests"),
        scenarios=str(SCENARIOS_DIR),
        scenario_id=SCENARIO_ID,
    )
    result = subprocess.run(
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True
    )
    return result.stdout


def test_fingerprint_is_identical_across_hash_seeds():
    outputs = {seed: _run_with_hash_seed(seed) for seed in ("0", "7", "99999")}

    assert set(outputs.values()) == {FIXTURE_STORE_FINGERPRINT}


# --- Integrity verification --------------------------------------------------------------


def test_verify_passes_for_an_untouched_store(sealed):
    assert sealed.verify() is None
    assert sealed.verify() is None


def test_incident_transition_outside_the_store_does_not_affect_it(sealed):
    investigating = sealed.incident.transition_to(IncidentStatus.INVESTIGATING)

    assert investigating is not sealed.incident
    assert sealed.incident.status is IncidentStatus.OPEN
    sealed.verify()


def test_frozen_models_still_reject_normal_assignment(sealed):
    with pytest.raises(ValidationError):
        sealed.metric_snapshots[0].service_id = "order-service"
    with pytest.raises(ValidationError):
        sealed.incident.title = "x"
    sealed.verify()


def _mutations():
    def evidence_field(store):
        object.__setattr__(store.health_checks[0], "status", HealthStatus.UNHEALTHY)

    def evidence_timestamp(store):
        item = store.log_events[3]
        object.__setattr__(item, "timestamp", item.timestamp + timedelta(microseconds=1))

    def incident_field(store):
        object.__setattr__(store.incident, "title", "Tampered")

    def nested_metric_mapping(store):
        values = store.metric_snapshots[0].values
        inner = next(r for r in gc.get_referents(values) if type(r) is dict)
        name = next(iter(inner))
        inner[name] = inner[name] + 1.0

    def nested_log_attributes(store):
        attributes = store.log_events[0].attributes
        inner = next(r for r in gc.get_referents(attributes) if type(r) is dict)
        inner["requests"] = 1

    def replace_collection(store):
        object.__setattr__(store.observable, "log_events", store.log_events[:-1])

    def reorder_collection(store):
        events = store.log_events
        object.__setattr__(store.observable, "log_events", (events[1], events[0], *events[2:]))

    def swap_equal_copy(store):
        # Equal content but a different object: still detected (identity check).
        events = store.log_events
        clone = LogEvent.model_validate(events[0].model_dump())
        object.__setattr__(store.observable, "log_events", (clone, *events[1:]))

    def unencodable_value(store):
        object.__setattr__(store.metric_snapshots[0], "service_id", b"database")

    return [
        evidence_field,
        evidence_timestamp,
        incident_field,
        nested_metric_mapping,
        nested_log_attributes,
        replace_collection,
        reorder_collection,
        swap_equal_copy,
        unencodable_value,
    ]


# unencodable_value makes Pydantic warn while dumping the bytes value; expected.
@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings:UserWarning")
@pytest.mark.parametrize("mutate", _mutations(), ids=lambda f: f.__name__)
def test_verify_detects_in_memory_mutation(sealed, mutate):
    recorded = (sealed.canonical_bytes(), sealed.fingerprint)

    mutate(sealed)

    with pytest.raises(EvidenceIntegrityError, match="INC-AB4B24"):
        sealed.verify()
    # The recorded values themselves are not rewritten.
    assert (sealed.canonical_bytes(), sealed.fingerprint) == recorded


# --- Compatibility ------------------------------------------------------------------------


def test_building_a_store_does_not_change_the_run_bundle(observable, topology):
    before = observable.model_dump_json()

    builder = EvidenceStore(incident=_incident(observable), topology=topology)
    for item in _all(observable):
        builder.add(item)
    builder.seal().verify()

    assert observable.model_dump_json() == before


def test_observable_evidence_schema_is_unchanged():
    assert set(ObservableEvidence.model_fields) == {
        "incident_id",
        "window_start",
        "window_end",
        "metric_snapshots",
        "log_events",
        "health_checks",
    }
