"""load_sealed_store: strict loading from canonical bytes (DOMAIN_MODEL.md §6.5)."""

import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelops.domain.errors import DomainError, UnknownDependencyEdgeError
from sentinelops.domain.incident import Incident
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import EvidenceLoadError, load_sealed_store
from sentinelops.evidence.store import (
    EvidenceStore,
    EvidenceStoreError,
    InvalidStoreIncidentError,
    SealedEvidenceStore,
)
from sentinelops.simulation.run import run_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCENARIOS_DIR = BACKEND_DIR.parent / "simulation" / "scenarios"
SCENARIO_ID = "redis-outage-protected-fallback-01"

# The S3 regression pin for the full fixture store with the incident below.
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
        "status": "open",
        "reported_service_id": "order-service",
        "detected_at": observable.window_start + timedelta(minutes=35),
        "window_start": observable.window_start,
        "window_end": observable.window_end,
    }
    data.update(overrides)
    return Incident(**data)


def _seal(observable, topology, items, **incident):
    builder = EvidenceStore(incident=_incident(observable, **incident), topology=topology)
    for item in items:
        builder.add(item)
    return builder.seal()


@pytest.fixture
def sealed(observable, topology):
    items = (*observable.metric_snapshots, *observable.log_events, *observable.health_checks)
    return _seal(observable, topology, items)


@pytest.fixture
def small(observable, topology):
    """Three items, one of each type: HC-0001, LOG-0001, MET-0001."""
    items = (observable.health_checks[0], observable.log_events[0], observable.metric_snapshots[0])
    return _seal(observable, topology, items)


def _encode(value) -> bytes:
    """Canonical-shaped JSON for edited envelopes, so only the edit is wrong."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _edited(store, edit) -> bytes:
    envelope = json.loads(store.canonical_bytes())
    edit(envelope)
    return _encode(envelope)


def _item(envelope, segment):
    return next(i for i in envelope["evidence"] if f"-{segment}-" in i["id"])


def _without_payment(topology):
    return ServiceTopology(
        services=[s for s in topology.services if s.id != "payment-service"],
        dependencies=[
            d for d in topology.dependencies if "payment-service" not in (d.source_id, d.target_id)
        ],
    )


def _rejects(data, topology, match):
    with pytest.raises(EvidenceLoadError, match=match) as info:
        load_sealed_store(data, topology=topology)
    return info.value


# --- Round trip ------------------------------------------------------------------------


def test_round_trip_preserves_bytes_and_fingerprint(sealed, topology):
    loaded = load_sealed_store(sealed.canonical_bytes(), topology=topology)

    assert type(loaded) is SealedEvidenceStore
    assert loaded is not sealed
    assert loaded.canonical_bytes() == sealed.canonical_bytes()
    assert loaded.fingerprint == sealed.fingerprint == FIXTURE_STORE_FINGERPRINT
    loaded.verify()


def test_round_trip_preserves_every_object(sealed, topology):
    loaded = load_sealed_store(sealed.canonical_bytes(), topology=topology)

    assert loaded.incident == sealed.incident
    assert loaded.observable == sealed.observable
    assert loaded.evidence_ids == sealed.evidence_ids
    assert all(loaded.get(i) == sealed.get(i) for i in sealed.evidence_ids)
    assert [type(loaded.get(i)) for i in loaded.evidence_ids] == [
        type(sealed.get(i)) for i in sealed.evidence_ids
    ]


def test_round_trip_of_small_and_empty_stores(small, observable, topology):
    empty = _seal(observable, topology, ())

    for store in (small, empty):
        loaded = load_sealed_store(store.canonical_bytes(), topology=topology)
        assert loaded.canonical_bytes() == store.canonical_bytes()
        assert loaded.fingerprint == store.fingerprint


def test_reloading_is_stable(sealed, topology):
    once = load_sealed_store(sealed.canonical_bytes(), topology=topology)
    twice = load_sealed_store(once.canonical_bytes(), topology=topology)

    assert twice.canonical_bytes() == sealed.canonical_bytes()


def test_unicode_round_trip(observable, topology):
    store = _seal(
        observable, topology, observable.log_events[:2], title="Latence élevée — order-service ☕"
    )

    loaded = load_sealed_store(store.canonical_bytes(), topology=topology)

    assert loaded.incident.title == "Latence élevée — order-service ☕"
    assert loaded.fingerprint == store.fingerprint


# --- Argument types ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [None, "{}", bytearray(b"{}"), memoryview(b"{}"), [123]],
    ids=["none", "str", "bytearray", "memoryview", "list"],
)
def test_data_must_be_bytes(topology, data):
    with pytest.raises(TypeError, match="data must be bytes"):
        load_sealed_store(data, topology=topology)


def test_topology_must_be_exactly_a_service_topology(small, topology):
    class Special(ServiceTopology):
        pass

    special = Special(services=topology.services, dependencies=topology.dependencies)

    for bad in (None, {}, special):
        with pytest.raises(TypeError, match="topology must be a ServiceTopology"):
            load_sealed_store(small.canonical_bytes(), topology=bad)


def test_topology_is_keyword_only(small, topology):
    with pytest.raises(TypeError):
        load_sealed_store(small.canonical_bytes(), topology)


# --- Bytes, UTF-8 and JSON -----------------------------------------------------------------


def test_empty_input(topology):
    _rejects(b"", topology, "^data is empty$")


@pytest.mark.parametrize(
    "data", [b"\xff", b'{"a":"\xc3"}', b"\xef\xbb\xbf{}"], ids=["ff", "truncated", "bom"]
)
def test_invalid_utf8_or_bom(topology, data):
    _rejects(data, topology, "not valid UTF-8|not valid JSON")


@pytest.mark.parametrize("data", [b"{", b"{}}", b"{} x", b"nul", b"{'a':1}", b",", b" "], ids=repr)
def test_invalid_json(topology, data):
    _rejects(data, topology, "not valid JSON")


def test_deep_nesting(topology):
    _rejects(b"[" * 200_000 + b"]" * 200_000, topology, "nested too deeply|not valid JSON")


@pytest.mark.parametrize("data", [b"[]", b"1", b'"x"', b"null", b"true", b"1.5"], ids=repr)
def test_root_must_be_an_object(topology, data):
    _rejects(data, topology, "envelope must be a JSON object")


@pytest.mark.parametrize(
    ("edit", "missing", "extra"),
    [
        (lambda e: e.pop("evidence"), ["evidence"], []),
        (lambda e: e.pop("incident"), ["incident"], []),
        (lambda e: e.pop("schema_version"), ["schema_version"], []),
        (lambda e: e.update(fingerprint="0" * 64), [], ["fingerprint"]),
        (lambda e: e.update(topology={}), [], ["topology"]),
        (lambda e: e.update(ground_truth={}), [], ["ground_truth"]),
    ],
    ids=["no-evidence", "no-incident", "no-version", "fingerprint", "topology", "ground-truth"],
)
def test_envelope_keys_must_be_exact(small, topology, edit, missing, extra):
    data = _edited(small, edit)

    _rejects(data, topology, rf"missing {missing!r}, extra {extra!r}".replace("[", r"\["))


@pytest.mark.parametrize("version", [True, False, 1.0, "1", 2, 0, -1, None, [1]], ids=repr)
def test_schema_version_must_be_integer_one(small, topology, version):
    data = _edited(small, lambda e: e.update(schema_version=version))

    _rejects(data, topology, "unsupported schema_version")


def test_schema_version_true_is_not_one(small, topology):
    data = small.canonical_bytes().replace(b'"schema_version":1}', b'"schema_version":true}')

    _rejects(data, topology, r"unsupported schema_version True")


@pytest.mark.parametrize("value", [[], "x", None, 1], ids=repr)
def test_incident_must_be_an_object(small, topology, value):
    _rejects(_edited(small, lambda e: e.update(incident=value)), topology, "incident must be")


@pytest.mark.parametrize("value", [{}, "x", None, 1], ids=repr)
def test_evidence_must_be_an_array(small, topology, value):
    _rejects(_edited(small, lambda e: e.update(evidence=value)), topology, "evidence must be")


@pytest.mark.parametrize("value", [[], "x", None, 1], ids=repr)
def test_evidence_items_must_be_objects(small, topology, value):
    data = _edited(small, lambda e: e["evidence"].append(value))

    _rejects(data, topology, r"evidence\[3\] must be a JSON object")


# --- Duplicate keys and non-finite numbers --------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b'"schema_version":1}', b'"schema_version":1,"schema_version":1}'),
        (b'"status":"open"', b'"status":"open","status":"open"'),
        (b'"level":"info"', b'"level":"info","level":"info"'),
        (b'"requests":21600}', b'"requests":21600,"requests":21600}'),
        (b'"latency_p99_ms":20.0}', b'"latency_p99_ms":20.0,"latency_p99_ms":20.0}'),
    ],
    ids=["root", "incident", "evidence-item", "log-attributes", "metric-values"],
)
def test_duplicate_keys_are_rejected_at_every_level(small, topology, old, new):
    data = small.canonical_bytes()
    assert data.count(old) == 1

    _rejects(data.replace(old, new), topology, "duplicate JSON object key")


@pytest.mark.parametrize("literal", [b"NaN", b"Infinity", b"-Infinity", b"1e400", b"-1e400"])
def test_non_finite_numbers_are_rejected(small, topology, literal):
    data = small.canonical_bytes().replace(b'"latency_p99_ms":20.0', b'"latency_p99_ms":' + literal)

    _rejects(data, topology, "non-finite JSON number")


# --- Evidence type --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "evidence_id",
    ["INC-AB4B24-XYZ-0001", "INC-AB4B24-met-0001", "INC-AB4B24-0001", "garbage", ""],
)
def test_unknown_evidence_id_segment(small, topology, evidence_id):
    data = _edited(small, lambda e: _item(e, "LOG").update(id=evidence_id))

    _rejects(data, topology, "unknown evidence type in id")


@pytest.mark.parametrize("value", [None, 7, ["INC-AB4B24-LOG-0001"]], ids=repr)
def test_evidence_id_must_be_a_string(small, topology, value):
    data = _edited(small, lambda e: _item(e, "LOG").update(id=value))

    _rejects(data, topology, "has no string id")


def test_missing_evidence_id(small, topology):
    _rejects(_edited(small, lambda e: _item(e, "LOG").pop("id")), topology, "has no string id")


@pytest.mark.parametrize(
    ("segment", "new_id", "model"),
    [
        ("HC", "INC-AB4B24-LOG-0002", "LogEvent"),
        ("LOG", "INC-AB4B24-MET-0002", "MetricSnapshot"),
        ("MET", "INC-AB4B24-HC-0002", "HealthCheckResult"),
    ],
)
def test_evidence_body_must_match_its_id_type(small, topology, segment, new_id, model):
    data = _edited(small, lambda e: _item(e, segment).update(id=new_id))

    error = _rejects(data, topology, rf"is not a valid {model}")
    assert isinstance(error.__cause__, ValidationError)


def test_id_segment_and_incident_must_agree(small, topology):
    # The model itself rejects an ID whose incident prefix differs from incident_id.
    data = _edited(small, lambda e: _item(e, "LOG").update(id="INC-000000-LOG-0001"))

    _rejects(data, topology, "is not a valid LogEvent")


# --- Model fields ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("segment", "field"),
    [
        ("LOG", "level"),
        ("LOG", "message"),
        ("HC", "status"),
        ("MET", "values"),
        ("MET", "timestamp"),
    ],
)
def test_missing_required_evidence_field(small, topology, segment, field):
    _rejects(_edited(small, lambda e: _item(e, segment).pop(field)), topology, "is not a valid")


@pytest.mark.parametrize(
    ("segment", "field"), [("LOG", "attributes"), ("LOG", "trace_id"), ("HC", "detail")]
)
def test_omitted_defaulted_field_is_not_canonical(small, topology, segment, field):
    # The model fills the default, so the rebuilt bytes differ from the input.
    _rejects(_edited(small, lambda e: _item(e, segment).pop(field)), topology, "not in canonical")


@pytest.mark.parametrize("segment", ["LOG", "HC", "MET"])
def test_extra_evidence_field(small, topology, segment):
    data = _edited(small, lambda e: _item(e, segment).update(role="root_cause_signal"))

    _rejects(data, topology, "is not a valid")


def test_missing_and_extra_incident_fields(small, topology):
    _rejects(_edited(small, lambda e: e["incident"].pop("title")), topology, "incident is not")
    _rejects(
        _edited(small, lambda e: e["incident"].update(scenario_id=SCENARIO_ID)),
        topology,
        "incident is not",
    )


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda e: _item(e, "MET")["values"].update(db_connections_active="35"), "is not a valid"),
        (lambda e: _item(e, "HC").update(status="sick"), "is not a valid"),
        (lambda e: _item(e, "LOG").update(timestamp="yesterday"), "is not a valid"),
        (lambda e: e["incident"].update(severity="sev9"), "incident is not"),
        (lambda e: e["incident"].update(detected_at=1), "incident is not"),
    ],
    ids=["metric-string", "status", "timestamp", "severity", "detected-at"],
)
def test_wrong_field_types_and_values(small, topology, edit, match):
    _rejects(_edited(small, edit), topology, match)


def test_lone_surrogate_is_rejected(small, topology):
    data = small.canonical_bytes().replace(
        b'"message":"Periodic request summary"', b'"message":"\\ud800"'
    )

    _rejects(data, topology, "is not a valid LogEvent")


# --- Builder validation path ------------------------------------------------------------------


def test_wrong_topology_is_rejected(sealed, topology):
    error = _rejects(
        sealed.canonical_bytes(), _without_payment(topology), "store content is invalid"
    )

    # Items are added in ID order, so the first failure is the HC dependency
    # check order-service -> payment-service.
    assert type(error.__cause__) is UnknownDependencyEdgeError
    assert (
        str(error.__cause__) == "Dependency edge does not exist: order-service -> payment-service"
    )
    assert isinstance(error.__cause__, DomainError)
    # The same bytes load against the right topology.
    load_sealed_store(sealed.canonical_bytes(), topology=topology)


def test_reported_service_missing_from_topology(observable, topology):
    store = _seal(observable, topology, (), reported_service_id="payment-service")

    error = _rejects(store.canonical_bytes(), _without_payment(topology), "store content")
    assert isinstance(error.__cause__, InvalidStoreIncidentError)


def test_non_open_incident_is_rejected(small, topology):
    data = _edited(small, lambda e: e["incident"].update(status="investigating"))

    error = _rejects(data, topology, "must be open")
    assert isinstance(error.__cause__, InvalidStoreIncidentError)


def test_duplicate_evidence_is_rejected(small, topology):
    data = _edited(small, lambda e: e["evidence"].append(dict(_item(e, "LOG"))))

    _rejects(data, topology, "duplicate evidence ID")


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda e: _item(e, "LOG").update(timestamp="2026-12-03T12:00:00.000001Z"), "outside"),
        (
            lambda e: e["incident"].update(
                detected_at="2026-12-03T10:01:00.000000Z", window_end="2026-12-03T10:04:00.000000Z"
            ),
            "outside",
        ),
        (lambda e: _item(e, "MET")["values"].update(db_connections_active=36.0), "is not a valid"),
        (
            lambda e: _item(e, "HC").update(
                check_type="dependency", target_service_id="payment-service"
            ),
            "store content",
        ),
    ],
    ids=["evidence-timestamp", "incident-window", "metric-consistency", "dependency-edge"],
)
def test_tampered_content_that_breaks_validation(small, topology, edit, match):
    _rejects(_edited(small, edit), topology, match)


@pytest.mark.parametrize(
    "edit",
    [
        lambda e: _item(e, "MET")["values"].update(latency_p99_ms=21.0),
        lambda e: _item(e, "LOG").update(message="Periodic request summary!"),
        lambda e: e["incident"].update(title="Another title"),
    ],
    ids=["evidence-value", "log-message", "incident-title"],
)
def test_consistent_tampering_changes_the_fingerprint(small, topology, edit):
    # Valid, canonical edits load, but never with the original fingerprint: the
    # caller must compare with a trusted reference fingerprint.
    loaded = load_sealed_store(_edited(small, edit), topology=topology)

    assert loaded.fingerprint != small.fingerprint


# --- Canonical form ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "transform",
    [
        lambda d: d + b"\n",
        lambda d: b" " + d,
        lambda d: d + b" ",
        lambda d: json.dumps(json.loads(d), sort_keys=True, ensure_ascii=False).encode(),
        lambda d: json.dumps(json.loads(d), sort_keys=True, indent=1, ensure_ascii=False).encode(),
        lambda d: json.dumps(
            dict(reversed(json.loads(d).items())), separators=(",", ":"), ensure_ascii=False
        ).encode(),
        lambda d: d.replace(b'"2026-12-03T10:00:00.000000Z"', b'"2026-12-03T10:00:00Z"', 1),
        lambda d: d.replace(b'"2026-12-03T10:00:00.000000Z"', b'"2026-12-03T10:00:00+00:00"', 1),
        lambda d: d.replace(b'"latency_p99_ms":20.0', b'"latency_p99_ms":20'),
        lambda d: d.replace(b'"latency_p99_ms":20.0', b'"latency_p99_ms":2.0e1'),
        lambda d: d.replace(
            b'"db_connection_utilisation":0.35', b'"db_connection_utilisation":0.350'
        ),
        lambda d: d.replace(b'"severity":"sev3"', b'"severity":"sev\\u0033"'),
    ],
    ids=[
        "trailing-newline",
        "leading-space",
        "trailing-space",
        "default-separators",
        "indented",
        "unsorted-keys",
        "datetime-no-micro",
        "datetime-offset",
        "float-as-int",
        "float-exponent",
        "float-trailing-zero",
        "escaped-char",
    ],
)
def test_non_canonical_encodings_are_rejected(small, topology, transform):
    data = small.canonical_bytes()
    changed = transform(data)
    assert changed != data

    _rejects(changed, topology, "^data is valid but not in canonical form$")


def test_ascii_escaped_unicode_is_not_canonical(observable, topology):
    store = _seal(observable, topology, (), title="Latence élevée")
    escaped = json.dumps(
        json.loads(store.canonical_bytes()),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode()

    assert escaped != store.canonical_bytes()
    _rejects(escaped, topology, "not in canonical form")


def test_reordered_evidence_is_not_canonical(small, topology):
    data = _edited(small, lambda e: e["evidence"].reverse())

    _rejects(data, topology, "not in canonical form")


# --- Errors ------------------------------------------------------------------------------------


def test_load_error_hierarchy():
    assert issubclass(EvidenceLoadError, EvidenceStoreError)
    assert issubclass(EvidenceLoadError, DomainError)


# --- Isolation: loading needs no simulation code -----------------------------------------------

_ISOLATION_SCRIPT = """
import sys
from pathlib import Path
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import Criticality, DependencyKind, ServiceKind
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import load_sealed_store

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
store = load_sealed_store(Path(sys.argv[1]).read_bytes(),
                          topology=ServiceTopology(services=services, dependencies=deps))
store.verify()
hidden = sorted(m for m in sys.modules
                if m.startswith(("sentinelops.simulation", "sentinelops.evaluation")))
print(store.fingerprint, len(store.evidence_ids), hidden)
"""


def test_loading_in_a_fresh_process_imports_no_simulation_code(sealed, tmp_path):
    path = tmp_path / "store.json"
    path.write_bytes(sealed.canonical_bytes())
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )

    result = subprocess.run(
        [sys.executable, "-c", _ISOLATION_SCRIPT, str(path)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.split() == [FIXTURE_STORE_FINGERPRINT, "653", "[]"]
