"""S10: the HTTP API end to end with FastAPI's TestClient (no network, no Ollama).

Covers every route, the error contract, CORS, the rules and AI vertical
slices with deterministic model doubles, every investigation ending
(diagnosed, abstained, failed, model unavailable at start and mid-run, run
errors), repeated requests, restart persistence and corrupted records.

S10.1: ``POST /investigations`` returns 202 with a queued run; ``finish``
waits for the service's worker threads and reads the stored run, which is
what a polling client sees. Lifecycle, concurrency and recovery tests are in
``test_api_lifecycle.py``.
"""

import json
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ai_doubles import ScriptedModel, bundles_shown, careful_reviewer, claims_from_facts, review
from api_support import INCIDENT, UnavailableModel, build_catalog, client, settings, simulate
from fastapi.testclient import TestClient

from sentinelops.api import schemas as s
from sentinelops.api import service as service_module
from sentinelops.api import views as views_module
from sentinelops.api.app import create_app
from sentinelops.api.catalog import CatalogError
from sentinelops.api.settings import Settings, SettingsError
from sentinelops.investigation import ModelUnavailableError

RULES = {"incident_id": INCIDENT, "strategy": "rules"}
AI = {"incident_id": INCIDENT, "strategy": "ai"}


@pytest.fixture(scope="module")
def catalog_dir(tmp_path_factory):
    return build_catalog(tmp_path_factory.mktemp("catalog"), simulate())


@pytest.fixture
def api(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as test_client:
        yield test_client


def ai_client(tmp_path, catalog_dir, script, **kwargs):
    return client(tmp_path, catalog_dir, lambda: ScriptedModel(list(script)), **kwargs)


def start(api, body, **headers) -> dict:
    response = api.post("/api/v1/investigations", json=body, headers=headers)
    assert response.status_code == 202, response.text
    return response.json()


def finish_run(api, accepted: dict) -> dict:
    assert api.app.state.services.investigations.wait_idle()
    return api.get(f"/api/v1/investigations/{accepted['run_id']}").json()


def finish(api, body) -> dict:
    """Start a run, wait for its worker, and return the run as a poll would see it."""

    accepted = start(api, body)
    assert api.app.state.services.investigations.wait_idle()
    return api.get(f"/api/v1/investigations/{accepted['run_id']}").json()


def error_of(response) -> dict:
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "fields"}
    return body["error"]


def wrong_claim(messages):
    """Agrees with C1 but asserts the opposite of one record: the constructor refuses it."""

    bundle = bundles_shown(messages)[0]
    claims = claims_from_facts(bundle["supporting"])
    first = next(c for c in claims if c.get("observation") == "health_status")
    first["asserted_status"] = "healthy"
    return review("C1", "agree", claims=claims, reasoning="the cache failed")


# --- health ---------------------------------------------------------------------------------


def test_health_reports_ok_with_the_model_available(api):
    body = api.get("/api/v1/health").json()
    assert body["status"] == "ok" and body["database"] == "ok"
    assert body["incidents_loaded"] == 1
    assert body["model"]["available"] is True


def test_an_unavailable_model_does_not_make_the_api_unhealthy(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir, UnavailableModel) as api:
        response = api.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["model"]["available"] is False
    assert "127.0.0.1" not in response.text  # the exception text is not echoed


def test_health_is_degraded_when_the_database_is_unusable(api):
    api.app.state.services.repository.path.unlink()
    api.app.state.services.repository.path.mkdir()  # a directory cannot be opened as a db
    response = api.get("/api/v1/health")
    assert response.json()["database"] == "unavailable"
    assert response.json()["status"] == "degraded"


# --- incidents ------------------------------------------------------------------------------


def test_incident_list_comes_from_the_catalog(api):
    body = api.get("/api/v1/incidents").json()
    assert [i["incident_id"] for i in body["incidents"]] == [INCIDENT]
    incident = body["incidents"][0]
    assert incident == {
        "incident_id": INCIDENT,
        "title": "Elevated response times on order-service",
        "severity": "sev3",
        "status": "open",
        "reported_service_id": "order-service",
        "detected_at": "2026-12-03T10:35:00Z",
        "window_start": "2026-12-03T10:00:00Z",
        "window_end": "2026-12-03T12:00:00Z",
        "available_strategies": ["rules", "ai"],
        "latest_run": None,
    }
    assert [s["id"] for s in body["strategies"]] == ["rules", "ai"]


def test_incident_detail_summarises_the_store(api):
    store = simulate().store
    body = api.get(f"/api/v1/incidents/{INCIDENT}").json()
    counts = body["evidence"]["counts"]
    assert counts == {
        "metric_snapshots": len(store.metric_snapshots),
        "log_events": len(store.log_events),
        "health_checks": len(store.health_checks),
        "total": len(store.evidence_ids),
    }
    by_service = body["evidence"]["by_service"]
    assert sum(s["log_events"] for s in by_service) == len(store.log_events)
    assert sum(level["count"] for level in body["evidence"]["log_levels"]) == len(store.log_events)
    assert {s["service_id"] for s in body["topology"]["services"]} == {
        "order-service",
        "payment-service",
        "inventory-service",
        "database",
        "redis-cache",
    }
    assert len(body["topology"]["dependencies"]) == 7
    assert body["recent_runs"] == []
    assert "evidence" not in json.dumps(body["evidence"]["by_service"])  # counts, no records


@pytest.mark.parametrize("incident_id", ["INC-000000", "inc-ab4b24", "INC-AB4B24-LOG-0001", "x"])
def test_unknown_incident_is_404(api, incident_id):
    response = api.get(f"/api/v1/incidents/{incident_id}")
    assert response.status_code == 404
    assert error_of(response)["code"] == "incident_not_found"


# --- rules investigation --------------------------------------------------------------------


def test_rules_investigation_runs_persists_and_is_listed(api):
    accepted = start(api, RULES)
    assert accepted["status"] == "queued" and accepted["terminal"] is False
    run = finish_run(api, accepted)
    assert run["run_id"] == accepted["run_id"]
    assert run["run_id"].startswith("RUN-") and len(run["run_id"]) == 20
    assert run["status"] == "completed" and run["verdict"] == "diagnosed"
    assert run["investigator"] == "rules-v1" and run["strategy"] == "rules"
    assert run["diagnosis"] == {"category": "redis_outage", "component_id": "redis-cache"}
    assert run["confidence"]["score"] == pytest.approx(0.8333)
    assert "not a calibrated probability" in run["confidence"]["interpretation"]
    assert run["supporting_evidence_ids"] and run["trace_available"] is True
    assert run["error"] is None and run["model"] is None
    assert run["started_at"].endswith("Z") and run["completed_at"].endswith("Z")
    assert run["terminal"] is True and run["poll_after_ms"] is None
    assert run["trace_complete"] is True and run["elapsed_ms"] == run["duration_ms"]
    assert run["progress"] == {"tool_calls": 12, "model_turns": 0}

    assert api.get(f"/api/v1/investigations/{run['run_id']}").json() == run
    listed = api.get("/api/v1/investigations").json()["runs"]
    assert [r["run_id"] for r in listed] == [run["run_id"]]
    latest = api.get("/api/v1/incidents").json()["incidents"][0]["latest_run"]
    assert latest["run_id"] == run["run_id"] and latest["verdict"] == "diagnosed"


def test_rules_trace_returns_the_recorded_steps_in_order(api):
    run = finish(api, RULES)
    trace = api.get(f"/api/v1/investigations/{run['run_id']}/trace").json()
    events = trace["events"]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    kinds = [e["kind"] for e in events]
    tool_calls = [e for e in events if e["kind"] == "tool_call"]
    assert len(tool_calls) == trace["counts"]["tool_calls"] == 12
    assert tool_calls[0]["title"] == "Tool call: get_incident_details"
    assert kinds.count("rule_evaluation") == trace["counts"]["rule_evaluations"]
    assert kinds[-3:] == ["proposed_diagnosis", "validation", "final_decision"]
    assert "model_turn" not in kinds
    assert all(e["actor"] == "deterministic" for e in events)
    assert events[-2]["status"] == "accepted"
    assert trace["model_settings"] is None and trace["reviews"] == []


def test_repeated_requests_create_separate_runs(api):
    first = finish(api, RULES)
    second = finish(api, RULES)
    assert first["run_id"] != second["run_id"]
    # rules-v1 is deterministic: same domain investigation ID, same answer.
    assert first["investigation_id"] == second["investigation_id"]
    assert first["diagnosis"] == second["diagnosis"]
    assert len(api.get("/api/v1/investigations").json()["runs"]) == 2


def test_runs_survive_an_application_restart(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        run = finish(api, RULES)
        trace = api.get(f"/api/v1/investigations/{run['run_id']}/trace").json()
    with client(tmp_path, catalog_dir) as restarted:
        assert restarted.get(f"/api/v1/investigations/{run['run_id']}").json() == run
        assert restarted.get(f"/api/v1/investigations/{run['run_id']}/trace").json() == trace


def test_a_run_left_running_by_a_stopped_server_is_marked_interrupted(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        repository = api.app.state.services.repository
        repository.create(
            run_id="RUN-00000000000000AA",
            incident_id=INCIDENT,
            strategy="ai",
            created_at=datetime.now(UTC),
        )
        repository.mark_running("RUN-00000000000000AA", datetime.now(UTC), "graph-v2")
        api.app.state.services.investigations.shutdown = lambda: 0  # a crash: no orderly exit
    with client(tmp_path, catalog_dir) as restarted:
        run = restarted.get("/api/v1/investigations/RUN-00000000000000AA").json()
    assert run["status"] == "error" and run["error"]["code"] == "interrupted"
    assert run["verdict"] == "error" and run["diagnosis"] is None


# --- AI investigation -----------------------------------------------------------------------


def test_ai_investigation_with_a_competent_model(tmp_path, catalog_dir):
    with ai_client(tmp_path, catalog_dir, [careful_reviewer]) as api:
        run = finish(api, AI)
        trace = api.get(f"/api/v1/investigations/{run['run_id']}/trace").json()
    assert run["investigator"] == "graph-v2" and run["strategy"] == "ai"
    assert run["verdict"] == "diagnosed"
    assert run["diagnosis"] == {"category": "redis_outage", "component_id": "redis-cache"}
    assert run["model"] == {"runtime": "test_double", "name": "scripted-double"}

    kinds = [e["kind"] for e in trace["events"]]
    first_turn = kinds.index("model_turn")
    # Deterministic analysis first, then the candidates, then the model.
    assert set(kinds[: first_turn - 1]) == {"tool_call"}
    assert kinds[first_turn - 1] == "candidate_analysis"
    assert kinds[-4:] == [
        "claim_construction",
        "proposed_diagnosis",
        "validation",
        "final_decision",
    ]
    turn = trace["events"][first_turn]
    assert turn["actor"] == "model" and turn["title"] == "Model review"
    assert [c["candidate_id"] for c in trace["candidates"]] == ["C1"]
    assert trace["reviews"][0]["verdict"] == "agree"
    assert trace["model_settings"]["name"] == "scripted-double"


def test_a_model_requested_tool_call_follows_its_turn(tmp_path, catalog_dir):
    request = review(
        verdict="insufficient",
        next_step="request_evidence",
        request={"tool": "query_service_logs", "arguments": {"service_id": "order-service"}},
        abstention_reason="insufficient_evidence",
    )
    with ai_client(tmp_path, catalog_dir, [request, careful_reviewer]) as api:
        run = finish(api, AI)
        events = api.get(f"/api/v1/investigations/{run['run_id']}/trace").json()["events"]
    turns = [i for i, e in enumerate(events) if e["kind"] == "model_turn"]
    requested = events[turns[0] + 1]
    assert requested["kind"] == "tool_call"
    assert requested["title"] == "Tool call: query_service_logs"
    assert {"label": "Requested by", "value": "model turn 0"} in requested["details"]
    assert events[turns[1]]["kind"] == "model_turn"


def test_ai_abstention_is_reported_as_abstained(tmp_path, catalog_dir):
    abstain = review("C1", "insufficient", abstention_reason="insufficient_evidence")
    with ai_client(tmp_path, catalog_dir, [abstain]) as api:
        run = finish(api, AI)
    assert run["verdict"] == "abstained" and run["outcome"] == "abstained"
    assert run["abstention_reason"] == "insufficient_evidence"
    assert run["diagnosis"] is None and run["confidence"] is None


def test_an_unvalidated_hypothesis_is_never_an_accepted_diagnosis(tmp_path, catalog_dir):
    with ai_client(tmp_path, catalog_dir, [wrong_claim]) as api:
        run = finish(api, AI)
        trace = api.get(f"/api/v1/investigations/{run['run_id']}/trace").json()
    assert run["verdict"] == "failed"
    assert run["failure_reason"] == "validation_rejected"
    assert run["diagnosis"] is None and run["confidence"] is None
    assert run["supporting_evidence_ids"] == []
    construction = next(e for e in trace["events"] if e["kind"] == "claim_construction")
    assert construction["status"] == "rejected"
    assert any("interpretation_not_supported" in d["label"] for d in construction["details"])
    assert "proposed_diagnosis" not in [e["kind"] for e in trace["events"]]
    assert trace["events"][-1]["status"] == "error"


def test_model_unavailable_at_start_is_recorded_without_a_fallback(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir, UnavailableModel) as api:
        run = finish(api, AI)
        runs = api.get("/api/v1/investigations").json()["runs"]
        trace = api.get(f"/api/v1/investigations/{run['run_id']}/trace")
    assert run["status"] == "error" and run["verdict"] == "model_unavailable"
    assert run["error"]["code"] == "model_unavailable"
    assert "127.0.0.1" not in run["error"]["message"]  # fixed message, not exception text
    assert run["investigator"] == "graph-v2"  # never silently rules-v1
    assert run["diagnosis"] is None and run["outcome"] is None
    assert run["trace_available"] is False
    assert [r["strategy"] for r in runs] == ["ai"]
    assert trace.status_code == 404 and error_of(trace)["code"] == "trace_not_available"


def test_model_lost_mid_run_is_a_completed_failed_run(tmp_path, catalog_dir):
    with ai_client(tmp_path, catalog_dir, [ModelUnavailableError("gone")]) as api:
        run = finish(api, AI)
    assert run["status"] == "completed" and run["outcome"] == "failed"
    assert run["failure_reason"] == "model_unavailable"
    assert run["verdict"] == "model_unavailable"
    assert run["trace_available"] is True


@pytest.mark.parametrize(
    ("target", "body"), [("investigate_incident", RULES), ("investigate_with_model", AI)]
)
def test_an_investigator_crash_is_a_safe_error(tmp_path, catalog_dir, monkeypatch, target, body):
    def explode(*args, **kwargs):
        raise RuntimeError("boom at /Users/someone/secret/path.py")

    monkeypatch.setattr(service_module, target, explode)
    with client(tmp_path, catalog_dir) as api:
        run = finish(api, body)
    assert run["status"] == "error" and run["error"]["code"] == "investigation_error"
    assert "/Users" not in json.dumps(run) and "boom" not in json.dumps(run)
    assert run["diagnosis"] is None


def test_a_second_ai_investigation_while_one_runs_is_refused(api):
    service = api.app.state.services.investigations
    service._active["ai"] = 1  # one AI run reserved (see test_api_lifecycle for a real one)
    try:
        response = api.post("/api/v1/investigations", json=AI)
    finally:
        service._active["ai"] = 0
    assert response.status_code == 409
    assert error_of(response)["code"] == "investigation_in_progress"
    assert api.get("/api/v1/investigations").json()["runs"] == []


# --- request validation and errors ------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"incident_id": INCIDENT, "strategy": "magic"},
        {"incident_id": INCIDENT, "strategy": "RULES"},
        {"incident_id": INCIDENT},
        {"strategy": "rules"},
        {"incident_id": "not-an-id", "strategy": "rules"},
        {"incident_id": INCIDENT, "strategy": "rules", "model": "gpt"},
        {"incident_id": 7, "strategy": "rules"},
        [],
    ],
)
def test_malformed_investigation_requests_are_422(api, body):
    response = api.post("/api/v1/investigations", json=body)
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "invalid_request" and error["fields"]
    assert "magic" not in response.text and "gpt" not in response.text  # input not echoed
    assert api.get("/api/v1/investigations").json()["runs"] == []


def test_non_json_body_is_422(api):
    response = api.post(
        "/api/v1/investigations", content=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422 and error_of(response)["code"] == "invalid_request"


def test_unknown_incident_is_404_and_records_nothing(api):
    unknown = {"incident_id": "INC-000000", "strategy": "rules"}
    response = api.post("/api/v1/investigations", json=unknown)
    assert response.status_code == 404 and error_of(response)["code"] == "incident_not_found"
    assert api.get("/api/v1/investigations").json()["runs"] == []


@pytest.mark.parametrize("run_id", ["RUN-0000000000000000", "RUN-xyz", "INV-1", "../etc"])
def test_unknown_investigation_is_404(api, run_id):
    for path in (f"/api/v1/investigations/{run_id}", f"/api/v1/investigations/{run_id}/trace"):
        response = api.get(path)
        assert response.status_code == 404


def test_unknown_routes_and_methods_use_the_error_contract(api):
    assert error_of(api.get("/api/v1/nope"))["code"] == "not_found"
    response = api.delete(f"/api/v1/incidents/{INCIDENT}")
    assert response.status_code == 405 and error_of(response)["code"] == "method_not_allowed"


def test_an_unexpected_error_hides_its_details(tmp_path, catalog_dir, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("secret detail /Users/someone")

    monkeypatch.setattr(views_module, "incident_detail", explode)
    with client(tmp_path, catalog_dir, raise_server_exceptions=False) as api:
        response = api.get(f"/api/v1/incidents/{INCIDENT}")
    assert response.status_code == 500
    assert error_of(response)["code"] == "internal_error"
    assert "secret" not in response.text and "Traceback" not in response.text


def test_a_corrupted_record_is_reported_not_served(api):
    run = finish(api, RULES)
    path = api.app.state.services.repository.path
    with sqlite3.connect(path) as db:
        db.execute(
            'UPDATE investigations SET result_json = \'{"outcome": "diagnosed"}\' WHERE run_id = ?',
            (run["run_id"],),
        )
    response = api.get(f"/api/v1/investigations/{run['run_id']}")
    assert response.status_code == 500
    assert error_of(response)["code"] == "record_corrupted"
    assert api.get("/api/v1/investigations").status_code == 200  # lists still work


def test_list_limit_and_filter_are_validated(api):
    assert api.get("/api/v1/investigations?limit=0").status_code == 422
    assert api.get("/api/v1/investigations?limit=201").status_code == 422
    assert api.get("/api/v1/investigations?incident_id=x").status_code == 422
    assert api.get(f"/api/v1/investigations?incident_id={INCIDENT}").status_code == 200


# --- CORS and settings ----------------------------------------------------------------------


def test_cors_allows_only_the_local_dashboard_origin(api):
    allowed = api.options(
        "/api/v1/investigations",
        headers={"Origin": "http://localhost:8080", "Access-Control-Request-Method": "POST"},
    )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:8080"
    for origin in ("http://evil.example", "http://localhost:9999", "null"):
        refused = api.get("/api/v1/health", headers={"Origin": origin})
        assert "access-control-allow-origin" not in refused.headers


@pytest.mark.parametrize(
    "origins",
    ["*", "http://example.com", "https://localhost:8080", "http://localhost:8080/", "file://x"],
)
def test_settings_refuse_non_local_cors_origins(origins):
    with pytest.raises(SettingsError):
        Settings.from_env({"SENTINELOPS_CORS_ORIGINS": origins})


def test_settings_refuse_a_remote_ollama_url():
    with pytest.raises(SettingsError):
        Settings.from_env({"SENTINELOPS_OLLAMA_URL": "http://10.0.0.5:11434"})


def test_settings_read_the_environment(tmp_path):
    loaded = Settings.from_env(
        {
            "SENTINELOPS_DB_PATH": str(tmp_path / "x.db"),
            "SENTINELOPS_CORS_ORIGINS": "http://localhost:5000, http://127.0.0.1:5000",
            "SENTINELOPS_OLLAMA_MODEL": "qwen2.5:3b",
        }
    )
    assert loaded.database_path == tmp_path / "x.db"
    assert loaded.cors_origins == ("http://localhost:5000", "http://127.0.0.1:5000")


def test_the_api_refuses_to_start_without_a_catalog(tmp_path):
    app = create_app(settings(tmp_path, tmp_path / "missing"), lambda: ScriptedModel([]))
    with pytest.raises(CatalogError), TestClient(app):
        pass


def test_openapi_schema_is_served(api):
    paths = api.get("/api/openapi.json").json()["paths"]
    assert set(paths) == {
        "/api/v1/health",
        "/api/v1/incidents",
        "/api/v1/incidents/{incident_id}",
        "/api/v1/investigations",
        "/api/v1/investigations/{run_id}",
        "/api/v1/investigations/{run_id}/trace",
    }


# --- isolation ------------------------------------------------------------------------------


def test_the_api_loads_no_simulation_module(tmp_path):
    """T10-style: a fresh interpreter that starts the app and serves incidents and a rules
    investigation imports no simulation code."""

    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from sentinelops.api.app import create_app\n"
        "with TestClient(create_app()) as api:\n"
        "    assert api.get('/api/v1/incidents').status_code == 200\n"
        "    body = {'incident_id': 'INC-AB4B24', 'strategy': 'rules'}\n"
        "    assert api.post('/api/v1/investigations', json=body).status_code == 202\n"
        "leaked = sorted(m for m in sys.modules if m.startswith('sentinelops.simulation'))\n"
        "print(leaked)\n"
    )
    env = {**os.environ, "SENTINELOPS_DB_PATH": str(tmp_path / "iso.db")}
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env
    )
    assert result.stdout.strip() == "[]"


# --- contract with the Flutter dashboard ---------------------------------------------------

FLUTTER_FIXTURES = Path(__file__).resolve().parents[2] / "frontend" / "test" / "fixtures"
FIXTURE_SCHEMAS = {
    "health": s.HealthResponse,
    "health_model_down": s.HealthResponse,
    "incidents": s.IncidentList,
    "incidents_empty": s.IncidentList,
    "incident_detail": s.IncidentDetail,
    "incident_detail_active": s.IncidentDetail,
    "investigations": s.RunList,
    "run_rules": s.InvestigationView,
    "run_ai": s.InvestigationView,
    "run_rejected": s.InvestigationView,
    "run_abstained": s.InvestigationView,
    "run_model_unavailable": s.InvestigationView,
    "run_queued": s.InvestigationView,
    "run_running": s.InvestigationView,
    "run_crashed": s.InvestigationView,
    "trace_partial": s.TraceView,
    "trace_crashed": s.TraceView,
    "trace_rules": s.TraceView,
    "trace_ai": s.TraceView,
    "trace_rejected": s.TraceView,
    "error_404": s.ErrorResponse,
    "error_422": s.ErrorResponse,
    "error_409": s.ErrorResponse,
}


@pytest.mark.parametrize("name", sorted(FIXTURE_SCHEMAS))
def test_flutter_fixtures_match_the_current_api_contract(name):
    """The dashboard's test fixtures were captured from this API; they must still validate."""

    data = json.loads((FLUTTER_FIXTURES / f"{name}.json").read_text())
    FIXTURE_SCHEMAS[name].model_validate(data)


def test_every_flutter_fixture_is_checked():
    assert sorted(p.stem for p in FLUTTER_FIXTURES.glob("*.json")) == sorted(FIXTURE_SCHEMAS)
