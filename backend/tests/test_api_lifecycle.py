"""S10.1: asynchronous investigation lifecycle through the HTTP API.

A *gated* model double blocks inside ``chat`` until the test releases it, so
a real AI run can be observed while it is queued or running: persistence
before execution, polling, partial traces, the AI concurrency bound, rules
runs while AI is busy or the model is down, idempotent submission, crashes
mid-run, shutdown and restart recovery. No network, no Ollama.
"""

import json
import threading
import time
from datetime import UTC, datetime

import pytest
from ai_doubles import ScriptedModel, careful_reviewer
from api_support import INCIDENT, UnavailableModel, build_catalog, client, simulate

from sentinelops.api.repository import PartialTrace
from sentinelops.api.service import SHUTDOWN_MESSAGE, ServiceClosedError
from sentinelops.investigation import InvestigationProgress, ModelUnavailableError

RULES = {"incident_id": INCIDENT, "strategy": "rules"}
AI = {"incident_id": INCIDENT, "strategy": "ai"}
URL = "/api/v1/investigations"


@pytest.fixture(scope="module")
def catalog_dir(tmp_path_factory):
    return build_catalog(tmp_path_factory.mktemp("catalog"), simulate())


class Gate:
    """A model reply that waits until the test opens the gate."""

    def __init__(self, then=careful_reviewer) -> None:
        self.entered = threading.Event()
        self.opened = threading.Event()
        self.then = then

    def __call__(self, messages):
        self.entered.set()
        assert self.opened.wait(30), "the test never opened the gate"
        if isinstance(self.then, Exception):
            raise self.then
        return self.then(messages)


def gated_client(tmp_path, catalog_dir, gate: Gate, *rest, **kwargs):
    return client(tmp_path, catalog_dir, lambda: ScriptedModel([gate, *rest]), **kwargs)


def service(api):
    return api.app.state.services.investigations


def poll(api, run_id: str, *, until, timeout_s: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while True:
        run = api.get(f"{URL}/{run_id}").json()
        if until(run):
            return run
        assert time.monotonic() < deadline, f"run never reached the state: {run['status']}"
        time.sleep(0.01)


def error_code(response) -> str:
    return response.json()["error"]["code"]


# --- accepted before execution, then polled -------------------------------------------------


def test_an_ai_run_is_persisted_and_returned_before_the_model_answers(tmp_path, catalog_dir):
    gate = Gate()
    with gated_client(tmp_path, catalog_dir, gate) as api:
        began = time.monotonic()
        response = api.post(URL, json=AI)
        returned_after = time.monotonic() - began
        assert response.status_code == 202
        accepted = response.json()
        assert accepted["status"] == "queued" and accepted["verdict"] == "queued"
        assert accepted["terminal"] is False and accepted["poll_after_ms"] == 2000
        assert accepted["started_at"] is None and accepted["diagnosis"] is None
        assert returned_after < 5  # the model has not answered: the request did not wait

        assert gate.entered.wait(10)
        running = api.get(f"{URL}/{accepted['run_id']}").json()
        assert running["status"] == "running" and running["verdict"] == "running"
        assert running["investigator"] == "graph-v2"
        assert running["elapsed_ms"] is not None and running["elapsed_ms"] >= 0
        assert running["completed_at"] is None and running["duration_ms"] is None
        assert running["progress"]["tool_calls"] > 0  # deterministic steps before the model
        assert running["trace_available"] is True and running["trace_complete"] is False
        assert running["outcome"] is None and running["diagnosis"] is None

        gate.opened.set()
        done = poll(api, accepted["run_id"], until=lambda r: r["terminal"])
    assert done["status"] == "completed" and done["verdict"] == "diagnosed"
    assert done["poll_after_ms"] is None and done["trace_complete"] is True
    assert done["progress"]["model_turns"] >= 1


def test_the_partial_trace_of_a_running_run_is_served_and_ordered(tmp_path, catalog_dir):
    gate = Gate()
    with gated_client(tmp_path, catalog_dir, gate) as api:
        run_id = api.post(URL, json=AI).json()["run_id"]
        assert gate.entered.wait(10)
        trace = api.get(f"{URL}/{run_id}/trace").json()
        gate.opened.set()
        assert service(api).wait_idle()
        final = api.get(f"{URL}/{run_id}/trace").json()
    assert trace["complete"] is False and trace["run_status"] == "running"
    assert trace["final_outcome"] is None
    kinds = [e["kind"] for e in trace["events"]]
    assert kinds and set(kinds) <= {"tool_call", "candidate_analysis"}
    assert "final_decision" not in kinds and "validation" not in kinds
    assert trace["model_settings"]["name"] == "scripted-double"
    # The running snapshot is a prefix of the final, complete trace.
    assert final["complete"] is True
    assert [e["title"] for e in final["events"][: len(kinds)]] == [
        e["title"] for e in trace["events"]
    ]


def test_a_queued_rules_run_has_an_empty_trace_until_it_runs(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        repository = api.app.state.services.repository
        repository.create(
            run_id="RUN-0000000000000ABC",
            incident_id=INCIDENT,
            strategy="rules",
            created_at=datetime.now(UTC),
        )
        trace = api.get(f"{URL}/RUN-0000000000000ABC/trace").json()
    assert trace["complete"] is False and trace["events"] == []
    assert trace["run_status"] == "queued"


# --- concurrency ----------------------------------------------------------------------------


def test_concurrent_rules_investigations_all_complete(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        results: list[int] = []

        def submit() -> None:
            results.append(api.post(URL, json=RULES).status_code)

        threads = [threading.Thread(target=submit) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert service(api).wait_idle()
        runs = api.get(f"{URL}?limit=50").json()["runs"]
    assert results == [202] * 12
    assert len({r["run_id"] for r in runs}) == 12
    assert {r["verdict"] for r in runs} == {"diagnosed"}


def test_only_one_ai_run_at_a_time_and_rules_stay_responsive(tmp_path, catalog_dir):
    gate = Gate()
    with gated_client(tmp_path, catalog_dir, gate) as api:
        first = api.post(URL, json=AI).json()
        assert gate.entered.wait(10)

        second = api.post(URL, json=AI)
        assert second.status_code == 409 and error_code(second) == "investigation_in_progress"

        # A rules investigation completes while the AI run is blocked in the model.
        rules = api.post(URL, json=RULES).json()
        rules_done = poll(api, rules["run_id"], until=lambda r: r["terminal"])
        assert rules_done["verdict"] == "diagnosed"
        assert api.get(f"{URL}/{first['run_id']}").json()["status"] == "running"

        gate.opened.set()
        poll(api, first["run_id"], until=lambda r: r["terminal"])
        third = api.post(URL, json=AI)  # the slot is free again
        assert third.status_code == 202
        assert service(api).wait_idle()
        runs = api.get(URL).json()["runs"]
    assert len(runs) == 3  # the refused request recorded nothing


def test_the_ai_slot_is_released_after_every_ending(tmp_path, catalog_dir):
    endings = [ModelUnavailableError("gone"), RuntimeError("boom"), careful_reviewer]
    with client(tmp_path, catalog_dir, lambda: ScriptedModel([endings.pop(0)])) as api:
        for _ in range(3):
            response = api.post(URL, json=AI)
            assert response.status_code == 202, response.text
            assert service(api).wait_idle()
        verdicts = [r["verdict"] for r in api.get(URL).json()["runs"]]
    assert sorted(verdicts) == ["diagnosed", "error", "model_unavailable"]


def test_rules_investigations_work_while_the_model_is_unavailable(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir, UnavailableModel) as api:
        assert api.get("/api/v1/health").json()["model"]["available"] is False
        rules = api.post(URL, json=RULES).json()
        ai = api.post(URL, json=AI).json()
        assert service(api).wait_idle()
        rules_run = api.get(f"{URL}/{rules['run_id']}").json()
        ai_run = api.get(f"{URL}/{ai['run_id']}").json()
    assert rules_run["verdict"] == "diagnosed" and rules_run["investigator"] == "rules-v1"
    assert ai_run["verdict"] == "model_unavailable" and ai_run["status"] == "error"
    assert ai_run["investigator"] == "graph-v2"  # no silent fallback to rules
    assert ai_run["diagnosis"] is None and ai_run["trace_available"] is False


# --- duplicate submission -------------------------------------------------------------------


def test_a_repeated_idempotency_key_returns_the_same_run(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        headers = {"Idempotency-Key": "ui-click-000001"}
        first = api.post(URL, json=RULES, headers=headers)
        assert service(api).wait_idle()
        again = api.post(URL, json=RULES, headers=headers)
        runs = api.get(URL).json()["runs"]
    assert first.status_code == 202 and again.status_code == 200
    assert again.json()["run_id"] == first.json()["run_id"]
    assert again.json()["status"] == "completed"  # the retry sees the run's current state
    assert len(runs) == 1


def test_racing_requests_with_one_key_create_one_run(tmp_path, catalog_dir):
    gate = Gate()
    with gated_client(tmp_path, catalog_dir, gate) as api:
        codes: list[int] = []
        ids: list[str] = []

        def submit() -> None:
            response = api.post(URL, json=AI, headers={"Idempotency-Key": "double-click-01"})
            codes.append(response.status_code)
            ids.append(response.json()["run_id"])

        threads = [threading.Thread(target=submit) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        gate.opened.set()
        assert service(api).wait_idle()
        runs = api.get(URL).json()["runs"]
    assert sorted(codes) == [200] * 7 + [202]  # never 409: the duplicates are the same run
    assert len(set(ids)) == 1 and len(runs) == 1


def test_a_key_reused_for_another_request_is_refused(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        api.post(URL, json=RULES, headers={"Idempotency-Key": "ui-click-000002"})
        reused = api.post(URL, json=AI, headers={"Idempotency-Key": "ui-click-000002"})
        assert service(api).wait_idle()
        runs = api.get(URL).json()["runs"]
    assert reused.status_code == 409 and error_code(reused) == "idempotency_key_reused"
    assert len(runs) == 1


@pytest.mark.parametrize("key", ["short", "x" * 65, "has space!", "../../etc"])
def test_a_malformed_idempotency_key_is_422(tmp_path, catalog_dir, key):
    with client(tmp_path, catalog_dir) as api:
        response = api.post(URL, json=RULES, headers={"Idempotency-Key": key})
        runs = api.get(URL).json()["runs"]
    assert response.status_code == 422 and error_code(response) == "invalid_request"
    assert key not in response.text and runs == []


def test_the_client_going_away_does_not_cancel_the_run(tmp_path, catalog_dir):
    """The POST returns before the work; a client that times out and retries with its key
    finds the same run, which finished without any client waiting on it."""

    gate = Gate()
    with gated_client(tmp_path, catalog_dir, gate) as api:
        headers = {"Idempotency-Key": "timeout-retry-01"}
        run_id = api.post(URL, json=AI, headers=headers).json()["run_id"]
        assert gate.entered.wait(10)
        # ... the client gives up here; nobody polls while the model works ...
        gate.opened.set()
        assert service(api).wait_idle()
        retried = api.post(URL, json=AI, headers=headers)
    assert retried.status_code == 200
    assert retried.json()["run_id"] == run_id and retried.json()["verdict"] == "diagnosed"


# --- failures keep their partial trace ------------------------------------------------------


def test_a_crash_mid_investigation_keeps_the_partial_trace(tmp_path, catalog_dir):
    gate = Gate(then=RuntimeError("secret detail /Users/someone/x.py"))
    with gated_client(tmp_path, catalog_dir, gate) as api:
        run_id = api.post(URL, json=AI).json()["run_id"]
        assert gate.entered.wait(10)
        steps_before = api.get(f"{URL}/{run_id}").json()["progress"]["tool_calls"]
        gate.opened.set()
        assert service(api).wait_idle()
        run = api.get(f"{URL}/{run_id}").json()
        trace_response = api.get(f"{URL}/{run_id}/trace")
    trace = trace_response.json()
    assert run["status"] == "error" and run["error"]["code"] == "investigation_error"
    assert run["trace_available"] is True and run["trace_complete"] is False
    assert run["progress"]["tool_calls"] == steps_before > 0
    assert trace["complete"] is False and trace["run_status"] == "error"
    assert trace["counts"]["tool_calls"] == steps_before
    assert trace["events"][-1]["kind"] == "run_error"
    assert trace["events"][-1]["status"] == "error"
    for text in (json.dumps(run), trace_response.text):
        assert "secret" not in text and "/Users" not in text and "Traceback" not in text


def test_a_model_lost_mid_run_keeps_its_full_trace(tmp_path, catalog_dir):
    gate = Gate(then=ModelUnavailableError("connection refused"))
    with gated_client(tmp_path, catalog_dir, gate) as api:
        run_id = api.post(URL, json=AI).json()["run_id"]
        gate.opened.set()
        assert service(api).wait_idle()
        run = api.get(f"{URL}/{run_id}").json()
        trace = api.get(f"{URL}/{run_id}/trace").json()
    assert run["status"] == "completed" and run["verdict"] == "model_unavailable"
    assert run["failure_reason"] == "model_unavailable"
    assert trace["complete"] is True and trace["final_outcome"] == "failed"


def test_a_failing_progress_write_does_not_change_the_investigation(
    tmp_path, catalog_dir, monkeypatch
):
    with client(tmp_path, catalog_dir, lambda: ScriptedModel([careful_reviewer])) as api:
        repository = api.app.state.services.repository

        def broken(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(repository, "record_progress", broken)
        run_id = api.post(URL, json=AI).json()["run_id"]
        assert service(api).wait_idle()
        run = api.get(f"{URL}/{run_id}").json()
    assert run["verdict"] == "diagnosed"  # progress is best-effort; the result is not


# --- shutdown and restart -------------------------------------------------------------------


def test_shutdown_marks_a_running_run_interrupted_and_the_worker_cannot_undo_it(
    tmp_path, catalog_dir
):
    gate = Gate()
    with gated_client(tmp_path, catalog_dir, gate) as api:
        services = api.app.state.services
        run_id = api.post(URL, json=AI).json()["run_id"]
        assert gate.entered.wait(10)
    # The lifespan has exited (an orderly shutdown) while the model was still working.
    stored = services.repository.get(run_id)
    assert stored.summary.status == "error" and stored.summary.error_code == "interrupted"
    assert stored.summary.error_message == SHUTDOWN_MESSAGE
    assert stored.partial is not None and len(stored.partial.steps) > 0
    with pytest.raises(ServiceClosedError):
        services.investigations.submit(INCIDENT, "rules")
    gate.opened.set()  # the orphaned worker finishes ...
    assert services.investigations.wait_idle()
    after = services.repository.get(run_id)  # ... and its completion is refused
    assert after.summary.status == "error" and after.record is None


def test_restart_recovers_an_unfinished_run_with_its_partial_trace(tmp_path, catalog_dir):
    with client(tmp_path, catalog_dir) as api:
        repository = api.app.state.services.repository
        record = None
        rules_id = api.post(URL, json=RULES).json()["run_id"]
        assert service(api).wait_idle()
        record = repository.get(rules_id).record
        now = datetime.now(UTC)
        repository.create(
            run_id="RUN-00000000000000CD", incident_id=INCIDENT, strategy="ai", created_at=now
        )
        repository.mark_running("RUN-00000000000000CD", now, "graph-v2")
        repository.record_progress(
            "RUN-00000000000000CD",
            PartialTrace(
                investigation_id=record.result.investigation_id,
                steps=record.trace.steps[:3],
                model_turns=(),
                candidate_analysis=None,
                reviews=(),
                settings=None,
            ),
            now,
        )
        api.app.state.services.investigations.shutdown = lambda: 0  # a crash, not a shutdown
    with client(tmp_path, catalog_dir) as restarted:
        run = restarted.get(f"{URL}/RUN-00000000000000CD").json()
        trace = restarted.get(f"{URL}/RUN-00000000000000CD/trace").json()
        fresh = restarted.post(URL, json=AI)  # the AI slot is not held by the dead run
    assert run["status"] == "error" and run["error"]["code"] == "interrupted"
    assert run["terminal"] is True and run["trace_available"] is True
    assert [e["kind"] for e in trace["events"]] == ["tool_call"] * 3 + ["run_error"]
    assert fresh.status_code == 202


# --- the progress callback itself -----------------------------------------------------------


def test_progress_reports_only_trace_objects(tmp_path, catalog_dir):
    from conftest import approved_topology

    from sentinelops.investigation import ModelInvestigationRequest, investigate_with_model

    reports: list[InvestigationProgress] = []
    store = simulate().store
    record = investigate_with_model(
        ModelInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
        model=ScriptedModel([careful_reviewer]),
        on_progress=reports.append,
    )
    assert reports and set(vars(type(reports[0]))["__slots__"]) == {
        "investigation_id",
        "trace_steps",
        "model_turns",
        "candidate_analysis",
        "reviews",
        "settings",
    }
    last = reports[-1]
    assert last.trace_steps == record.trace.steps
    assert last.model_turns == record.trace.model_turns
    sizes = [len(r.trace_steps) for r in reports]
    assert sizes == sorted(sizes)  # the trace only grows


def test_a_raising_progress_callback_cannot_change_the_result(catalog_dir):
    from conftest import approved_topology

    from sentinelops.investigation import ModelInvestigationRequest, investigate_with_model

    store = simulate().store

    def run(callback):
        return investigate_with_model(
            ModelInvestigationRequest(incident_id=store.incident.id),
            store=store,
            topology=approved_topology(),
            model=ScriptedModel([careful_reviewer]),
            on_progress=callback,
            clock=iter(range(10_000)).__next__,
        )

    def explode(progress):
        raise RuntimeError("callback failure")

    assert run(explode) == run(None)
