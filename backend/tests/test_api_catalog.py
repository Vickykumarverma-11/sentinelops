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

import pytest
from ai_doubles import ScriptedModel, careful_reviewer
from api_support import build_catalog, client, simulate
from conftest import approved_topology
from test_diagnostics import BACKEND_DIR, SCENARIO_ID
from test_t9_canaries import assert_structured_clean, assert_text_clean

from sentinelops.api.catalog import CatalogError, IncidentCatalog, write_catalog

COMMITTED = BACKEND_DIR.parent / "simulation" / "fixtures" / "incidents"
CANARY_ID = "canary-s10-api-k4v9r2w7"


def test_the_committed_catalog_equals_a_fresh_export(tmp_path):
    fresh = write_catalog(tmp_path, topology=approved_topology(), stores=[simulate().store])
    for path in fresh:
        assert (COMMITTED / path.name).read_bytes() == path.read_bytes(), path.name
    assert sorted(p.name for p in COMMITTED.iterdir()) == sorted(p.name for p in fresh)


def test_the_committed_catalog_loads_and_holds_observable_data_only():
    catalog = IncidentCatalog.load(COMMITTED)
    assert catalog.incident_ids() == ("INC-AB4B24",)
    output = simulate()
    hidden = {SCENARIO_ID, output.ground_truth.model_dump_json()}
    for path in COMMITTED.iterdir():
        text = path.read_text()
        for secret in hidden:
            assert secret not in text
        assert_text_clean(text.replace(output.store.fingerprint, ""), {SCENARIO_ID})
    for path in COMMITTED.glob("*.store.json"):
        assert_structured_clean(path.read_text(), {SCENARIO_ID})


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
    manifest["incidents"][0]["sha256"] = hashlib.sha256(data).hexdigest()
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
    output, hidden = canary
    catalog_dir = build_catalog(tmp_path / "catalog", output)
    incident = output.store.incident.id
    responses = []
    with client(tmp_path, catalog_dir, lambda: ScriptedModel([careful_reviewer])) as api:
        responses.append(api.get("/api/v1/health"))
        responses.append(api.get("/api/v1/incidents"))
        for strategy in ("rules", "ai"):
            run = api.post(
                "/api/v1/investigations", json={"incident_id": incident, "strategy": strategy}
            )
            responses.append(run)
            run_id = run.json()["run_id"]
            responses.append(api.get(f"/api/v1/investigations/{run_id}"))
            responses.append(api.get(f"/api/v1/investigations/{run_id}/trace"))
        responses.append(api.get(f"/api/v1/incidents/{incident}"))
        responses.append(api.get("/api/v1/investigations"))
        responses.append(api.get("/api/openapi.json"))
        database = api.app.state.services.repository.path

    assert all(r.status_code in (200, 201) for r in responses)
    assert [r.json()["verdict"] for r in (responses[2], responses[5])] == ["diagnosed", "diagnosed"]
    for response in responses:
        assert_structured_clean(response.text, hidden)
        assert_text_clean(response.text, hidden)
    stored = database.read_bytes().decode("utf-8", errors="ignore")
    for secret in hidden:
        assert secret not in stored
    # The store fingerprint is in the server-side manifest only.
    assert truth_fingerprint_only_in_manifest(catalog_dir, output.ground_truth.store_fingerprint)


def truth_fingerprint_only_in_manifest(directory, fingerprint) -> bool:
    holders = [p.name for p in directory.iterdir() if fingerprint in p.read_text()]
    return holders == ["manifest.json"]
