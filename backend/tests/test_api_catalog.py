"""S10: the exported incident catalog and hidden-label leakage through the API.

The committed catalog (``simulation/fixtures/incidents``) must equal a fresh
export of the runnable scenarios and contain observable data only. Loading
refuses anything tampered, non-canonical, or pointing outside the directory.

The leakage test follows T9: a redis scenario is re-labelled with a unique
canary scenario ID, so its GroundTruth holds values that exist nowhere else.
Every API response of a full rules + AI session, and the SQLite file itself,
are searched for those values and for every hidden label word.
"""

import hashlib
import json
import shutil
import threading

import pytest
from ai_doubles import ScriptedModel, careful_reviewer
from api_support import build_catalog, client, simulate, simulate_all
from conftest import approved_topology
from test_diagnostics import BACKEND_DIR, SCENARIO_ID
from test_t9_canaries import assert_structured_clean, assert_text_clean

from sentinelops.api.catalog import CatalogError, IncidentCatalog, write_catalog

COMMITTED = BACKEND_DIR.parent / "simulation" / "fixtures" / "incidents"
CANARY_ID = "canary-s10-api-k4v9r2w7"


def test_the_committed_catalog_equals_a_fresh_export(tmp_path):
    # S11: every scenario is exported (four incidents), not only the redis outage.
    stores = [output.store for output in simulate_all()]
    fresh = write_catalog(tmp_path, topology=approved_topology(), stores=stores)
    for path in fresh:
        assert (COMMITTED / path.name).read_bytes() == path.read_bytes(), path.name
    assert sorted(p.name for p in COMMITTED.iterdir()) == sorted(p.name for p in fresh)


def test_the_committed_catalog_loads_and_holds_observable_data_only():
    catalog = IncidentCatalog.load(COMMITTED)
    outputs = simulate_all()
    # S11: the four scenarios' incidents (was only INC-AB4B24).
    assert catalog.incident_ids() == ("INC-012104", "INC-1D23BF", "INC-4C4B7E", "INC-AB4B24")
    assert sorted(o.store.incident.id for o in outputs) == list(catalog.incident_ids())
    scenario_ids = {o.ground_truth.scenario_id for o in outputs}
    assert SCENARIO_ID in scenario_ids and len(scenario_ids) == 4
    hidden = scenario_ids | {o.ground_truth.model_dump_json() for o in outputs}
    for path in COMMITTED.iterdir():
        text = path.read_text()
        for secret in hidden:
            assert secret not in text
        for output in outputs:
            text = text.replace(output.store.fingerprint, "")
        assert_text_clean(text, scenario_ids)
    for path in COMMITTED.glob("*.store.json"):
        assert_structured_clean(path.read_text(), scenario_ids)


@pytest.fixture
def catalog_copy(tmp_path):
    target = tmp_path / "catalog"
    shutil.copytree(COMMITTED, target)
    return target


def _manifest(directory):
    return json.loads((directory / "manifest.json").read_text())


def _write_manifest(directory, manifest):
    (directory / "manifest.json").write_text(json.dumps(manifest))


def test_a_missing_directory_is_refused(tmp_path):
    with pytest.raises(CatalogError, match="not found"):
        IncidentCatalog.load(tmp_path / "missing")


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m | {"schema_version": 2},
        lambda m: m | {"schema_version": True},
        lambda m: m | {"extra": 1},
        lambda m: {"schema_version": 1},
        lambda m: m | {"incidents": {}},
    ],
)
def test_a_bad_manifest_is_refused(catalog_copy, change):
    _write_manifest(catalog_copy, change(_manifest(catalog_copy)))
    with pytest.raises(CatalogError):
        IncidentCatalog.load(catalog_copy)


@pytest.mark.parametrize(
    "entry",
    [
        {"store_file": "../INC-AB4B24.store.json"},
        {"store_file": "/etc/passwd"},
        {"store_file": "INC-000000.store.json"},
        {"incident_id": "INC-000000"},
        {"sha256": "0" * 64},
        {"sha256": "ABC"},
        {"extra": "x"},
    ],
)
def test_a_bad_manifest_entry_is_refused(catalog_copy, entry):
    manifest = _manifest(catalog_copy)
    manifest["incidents"][0] |= entry
    _write_manifest(catalog_copy, manifest)
    with pytest.raises(CatalogError):
        IncidentCatalog.load(catalog_copy)


def test_a_consistently_edited_store_is_refused_by_its_digest(catalog_copy):
    path = catalog_copy / "INC-AB4B24.store.json"
    path.write_bytes(path.read_bytes().replace(b"Elevated response", b"Elevated  response"))
    with pytest.raises(CatalogError, match="sha256"):
        IncidentCatalog.load(catalog_copy)


def test_a_non_canonical_store_is_refused_even_with_a_matching_digest(catalog_copy):
    path = catalog_copy / "INC-AB4B24.store.json"
    data = json.dumps(json.loads(path.read_bytes()), indent=1).encode()
    path.write_bytes(data)
    manifest = _manifest(catalog_copy)
    (entry,) = [e for e in manifest["incidents"] if e["incident_id"] == "INC-AB4B24"]
    entry["sha256"] = hashlib.sha256(data).hexdigest()
    _write_manifest(catalog_copy, manifest)
    with pytest.raises(CatalogError, match="not a valid sealed store"):
        IncidentCatalog.load(catalog_copy)


def test_a_bad_topology_is_refused(catalog_copy):
    (catalog_copy / "topology.json").write_text('{"services": []}')
    with pytest.raises(CatalogError, match="topology"):
        IncidentCatalog.load(catalog_copy)


def test_duplicate_incidents_are_refused():
    store = simulate().store
    with pytest.raises(CatalogError, match="duplicate"):
        IncidentCatalog(topology=approved_topology(), stores=[store, store])


# --- hidden-label leakage through every API surface ------------------------------------------


@pytest.fixture(scope="module")
def canary():
    output = simulate(CANARY_ID)
    truth = output.ground_truth
    assert truth.scenario_id == CANARY_ID
    return output, {
        CANARY_ID,
        SCENARIO_ID,
        truth.store_fingerprint,
        hashlib.sha256(truth.model_dump_json().encode()).hexdigest(),
    }


def test_no_hidden_value_reaches_any_response_or_the_database(tmp_path, canary):
    """Every endpoint in every run state (queued, running with a partial trace, completed,
    error with a partial trace), plus the SQLite files, holds no hidden value (S10.1)."""

    output, hidden = canary
    catalog_dir = build_catalog(tmp_path / "catalog", output)
    incident = output.store.incident.id
    entered, opened = threading.Event(), threading.Event()

    def gated(messages):
        entered.set()
        assert opened.wait(30)
        return careful_reviewer(messages)

    def crashing(messages):
        raise RuntimeError("crash after the deterministic steps")

    script = [careful_reviewer, gated, crashing]  # the first model serves the health probe
    responses = []
    with client(tmp_path, catalog_dir, lambda: ScriptedModel([script.pop(0)])) as api:
        services = api.app.state.services
        responses.append(api.get("/api/v1/health"))
        responses.append(api.get("/api/v1/incidents"))
        ai = {"incident_id": incident, "strategy": "ai"}
        accepted = api.post("/api/v1/investigations", json=ai, headers={"Idempotency-Key": "k" * 8})
        responses.append(accepted)  # queued
        run_id = accepted.json()["run_id"]
        assert entered.wait(10)
        responses.append(api.get(f"/api/v1/investigations/{run_id}"))  # running
        responses.append(api.get(f"/api/v1/investigations/{run_id}/trace"))  # partial
        responses.append(api.get("/api/v1/investigations"))
        opened.set()
        assert services.investigations.wait_idle()
        responses.append(api.get(f"/api/v1/investigations/{run_id}"))  # completed
        responses.append(api.get(f"/api/v1/investigations/{run_id}/trace"))
        responses.append(
            api.post("/api/v1/investigations", json=ai, headers={"Idempotency-Key": "k" * 8})
        )  # repeated key
        crashed = api.post("/api/v1/investigations", json=ai).json()["run_id"]
        assert services.investigations.wait_idle()
        responses.append(api.get(f"/api/v1/investigations/{crashed}"))  # error
        responses.append(api.get(f"/api/v1/investigations/{crashed}/trace"))  # partial + error
        rules_body = {"incident_id": incident, "strategy": "rules"}
        rules = api.post("/api/v1/investigations", json=rules_body)
        responses.append(rules)
        assert services.investigations.wait_idle()
        responses.append(api.get(f"/api/v1/investigations/{rules.json()['run_id']}"))
        responses.append(api.get(f"/api/v1/investigations/{rules.json()['run_id']}/trace"))
        responses.append(api.get(f"/api/v1/incidents/{incident}"))
        responses.append(api.get("/api/v1/investigations"))
        responses.append(api.get("/api/openapi.json"))
        database = services.repository.path

    assert all(r.status_code in (200, 202) for r in responses), [r.status_code for r in responses]
    states = [responses[i].json()["status"] for i in (2, 3, 6, 9, 11)]
    assert states == ["queued", "running", "completed", "error", "queued"]
    assert responses[4].json()["complete"] is False and responses[10].json()["complete"] is False
    for response in responses:
        assert_structured_clean(response.text, hidden)
        assert_text_clean(response.text, hidden)
    for path in database.parent.glob(database.name + "*"):  # the database, WAL and shared memory
        stored = path.read_bytes().decode("utf-8", errors="ignore")
        for secret in hidden:
            assert secret not in stored, path.name
    # The store fingerprint is in the server-side manifest only.
    assert truth_fingerprint_only_in_manifest(catalog_dir, output.ground_truth.store_fingerprint)


def truth_fingerprint_only_in_manifest(directory, fingerprint) -> bool:
    holders = [p.name for p in directory.iterdir() if fingerprint in p.read_text()]
    return holders == ["manifest.json"]
