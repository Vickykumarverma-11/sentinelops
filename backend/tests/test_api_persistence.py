"""S10/S10.1: SQLite persistence of investigation runs (``sentinelops.api.repository``).

Schema, round trips, the run lifecycle (every allowed and refused transition),
partial traces, migrations, restart recovery, corruption and contention.
"""

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta, timezone

import pytest
from api_support import simulate
from conftest import approved_topology

from sentinelops.api.repository import (
    INTERRUPTED,
    SCHEMA_VERSION,
    CorruptedRunError,
    DuplicateRequestError,
    InvalidTransitionError,
    InvestigationRepository,
    PartialTrace,
    RepositoryError,
    RunNotFoundError,
)
from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident
from sentinelops.domain.investigation import InvestigationRecord

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)

V1_SCHEMA = """
CREATE TABLE investigations (
    run_id TEXT PRIMARY KEY CHECK (run_id GLOB 'RUN-[0-9A-F]*' AND length(run_id) = 20),
    incident_id TEXT NOT NULL,
    strategy TEXT NOT NULL CHECK (strategy IN ('rules', 'ai')),
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'error')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    investigator TEXT,
    investigation_id TEXT,
    outcome TEXT CHECK (outcome IN ('diagnosed', 'abstained', 'failed')),
    result_json TEXT,
    trace_json TEXT,
    error_code TEXT,
    error_message TEXT,
    CHECK ((status = 'completed') = (result_json IS NOT NULL AND trace_json IS NOT NULL
                                     AND outcome IS NOT NULL)),
    CHECK ((status = 'error') = (error_code IS NOT NULL)),
    CHECK ((status = 'running') = (completed_at IS NULL))
);
CREATE INDEX investigations_by_start ON investigations (started_at DESC, run_id);
CREATE INDEX investigations_by_incident ON investigations (incident_id, started_at DESC);
PRAGMA user_version = 1;
"""


@pytest.fixture(scope="module")
def record() -> InvestigationRecord:
    store = simulate().store
    return investigate_incident(
        RulesInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
    )


@pytest.fixture(scope="module")
def abstained() -> InvestigationRecord:
    from ai_doubles import ScriptedModel, review

    from sentinelops.investigation import ModelInvestigationRequest, investigate_with_model

    store = simulate().store
    return investigate_with_model(
        ModelInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
        model=ScriptedModel(
            [review("C1", "insufficient", abstention_reason="insufficient_evidence")]
        ),
    )


@pytest.fixture
def repo(tmp_path) -> InvestigationRepository:
    repository = InvestigationRepository(tmp_path / "nested" / "runs.db")
    repository.initialise()
    return repository


def partial_of(record: InvestigationRecord, steps: int) -> PartialTrace:
    return PartialTrace(
        investigation_id=record.result.investigation_id,
        steps=record.trace.steps[:steps],
        model_turns=(),
        candidate_analysis=None,
        reviews=(),
        settings=None,
    )


def create(repo, run_id="RUN-0000000000000001", at=T0, strategy="rules", key=None):
    repo.create(
        run_id=run_id, incident_id="INC-AB4B24", strategy=strategy, created_at=at, request_key=key
    )
    return run_id


def start(repo, run_id="RUN-0000000000000001", at=T0, strategy="rules"):
    create(repo, run_id, at, strategy)
    repo.mark_running(run_id, at, "rules-v1" if strategy == "rules" else "graph-v2")
    return run_id


# --- schema ---------------------------------------------------------------------------------


def test_initialise_creates_the_schema_once(repo):
    with sqlite3.connect(repo.path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        columns = [row[1] for row in db.execute("PRAGMA table_info(investigations)")]
    assert columns == [
        "run_id",
        "incident_id",
        "strategy",
        "status",
        "request_key",
        "created_at",
        "started_at",
        "completed_at",
        "updated_at",
        "investigator",
        "investigation_id",
        "outcome",
        "outcome_reason",
        "result_json",
        "trace_json",
        "partial_json",
        "progress_tool_calls",
        "progress_model_turns",
        "error_code",
        "error_message",
    ]
    assert repo.initialise() == 0  # idempotent
    assert repo.ping()


def test_no_column_can_hold_hidden_labels(repo):
    with sqlite3.connect(repo.path) as db:
        schema = db.execute("SELECT group_concat(sql, ' ') FROM sqlite_master").fetchone()[0]
    for word in ("scenario", "ground_truth", "expected", "role", "fingerprint", "seed", "secret"):
        assert word not in schema.lower()


# --- lifecycle ------------------------------------------------------------------------------


def test_a_created_run_is_queued_and_persisted_before_anything_runs(repo):
    run_id = create(repo)
    stored = InvestigationRepository(repo.path).get(run_id)  # a separate reader sees it
    summary = stored.summary
    assert summary.status == "queued" and not summary.terminal
    assert summary.started_at is None and summary.completed_at is None
    assert summary.created_at == T0 and summary.updated_at == T0
    assert stored.record is None and stored.partial is None
    assert repo.count_active("rules") == 1 and repo.count_active("ai") == 0


def test_a_completed_run_round_trips_exactly(repo, record):
    run_id = start(repo)
    repo.record_progress(run_id, partial_of(record, 3), T0 + timedelta(seconds=1))
    repo.complete(run_id, record, T0 + timedelta(seconds=2))
    stored = repo.get(run_id)
    assert stored.record == record
    assert stored.record.model_dump_json() == record.model_dump_json()
    assert stored.partial is None  # the full trace replaces the partial one
    summary = stored.summary
    assert (summary.status, summary.outcome, summary.investigator) == (
        "completed",
        "diagnosed",
        "rules-v1",
    )
    assert summary.investigation_id == record.result.investigation_id
    assert summary.started_at == T0 and summary.started_at.tzinfo is UTC
    assert summary.completed_at == T0 + timedelta(seconds=2)
    assert summary.progress_tool_calls == len(record.trace.steps)
    assert repo.count_active("rules") == 0


def test_progress_is_persisted_while_running(repo, record):
    run_id = start(repo, strategy="ai")
    repo.record_progress(run_id, partial_of(record, 4), T0 + timedelta(seconds=5))
    stored = InvestigationRepository(repo.path).get(run_id)
    assert stored.summary.status == "running"
    assert stored.summary.progress_tool_calls == 4 and stored.summary.has_partial
    assert stored.partial == partial_of(record, 4)
    assert stored.summary.updated_at == T0 + timedelta(seconds=5)


def test_a_failed_run_keeps_its_partial_trace(repo, record):
    run_id = start(repo, strategy="ai")
    repo.record_progress(run_id, partial_of(record, 4), T0)
    repo.fail(run_id, code="investigation_error", message="stopped", completed_at=T0)
    stored = repo.get(run_id)
    assert stored.summary.status == "error" and stored.summary.terminal
    assert stored.partial == partial_of(record, 4)  # kept although fail() was given none
    assert stored.record is None


def test_fail_can_store_the_last_partial_trace(repo, record):
    run_id = start(repo, strategy="ai")
    repo.fail(
        run_id,
        code="investigation_error",
        message="stopped",
        completed_at=T0,
        partial=partial_of(record, 6),
    )
    assert len(repo.get(run_id).partial.steps) == 6


def test_an_error_run_keeps_its_code_and_message(repo):
    run_id = start(repo, strategy="ai")
    repo.fail(run_id, code="model_unavailable", message="m" * 900, completed_at=T0)
    stored = repo.get(run_id)
    assert stored.record is None and stored.partial is None
    assert stored.summary.status == "error" and stored.summary.error_code == "model_unavailable"
    assert len(stored.summary.error_message) == 500


def test_a_queued_run_can_fail_before_it_starts(repo):
    run_id = create(repo)
    repo.fail(run_id, code="interrupted", message="x", completed_at=T0)
    assert repo.get(run_id).summary.status == "error"


@pytest.mark.parametrize(
    "operation",
    [
        lambda repo, run_id, record: repo.complete(run_id, record, T0),  # queued -> completed
        lambda repo, run_id, record: repo.record_progress(run_id, partial_of(record, 1), T0),
    ],
)
def test_a_queued_run_cannot_skip_running(repo, record, operation):
    run_id = create(repo)
    with pytest.raises(InvalidTransitionError):
        operation(repo, run_id, record)
    assert repo.get(run_id).summary.status == "queued"


def test_terminal_runs_refuse_every_transition(repo, record):
    completed = start(repo, "RUN-0000000000000001")
    repo.complete(completed, record, T0)
    failed = start(repo, "RUN-0000000000000002")
    repo.fail(failed, code="x", message="y", completed_at=T0)
    for run_id in (completed, failed):
        before = repo.get(run_id)
        with pytest.raises(InvalidTransitionError):
            repo.mark_running(run_id, T0, "rules-v1")
        with pytest.raises(InvalidTransitionError):
            repo.record_progress(run_id, partial_of(record, 1), T0)
        with pytest.raises(InvalidTransitionError):
            repo.complete(run_id, record, T0)
        with pytest.raises(InvalidTransitionError):
            repo.fail(run_id, code="x", message="y", completed_at=T0)
        assert repo.get(run_id) == before


def test_a_running_run_cannot_start_twice(repo):
    run_id = start(repo)
    with pytest.raises(InvalidTransitionError):
        repo.mark_running(run_id, T0, "rules-v1")


def test_transitions_on_unknown_runs_are_not_found(repo, record):
    with pytest.raises(RunNotFoundError):
        repo.complete("RUN-00000000000000FF", record, T0)
    with pytest.raises(RunNotFoundError):
        repo.get("RUN-00000000000000FF")


def test_a_request_key_creates_one_run_only(repo):
    create(repo, "RUN-0000000000000001", key="click-0001")
    with pytest.raises(DuplicateRequestError) as raised:
        create(repo, "RUN-0000000000000002", key="click-0001")
    assert raised.value.run_id == "RUN-0000000000000001"
    assert repo.find_by_request_key("click-0001").run_id == "RUN-0000000000000001"
    assert [r.run_id for r in repo.list_recent()] == ["RUN-0000000000000001"]
    create(repo, "RUN-0000000000000003")  # runs without a key are independent
    create(repo, "RUN-0000000000000004")


def test_timestamps_must_be_utc(repo):
    with pytest.raises(ValueError):
        create(repo, at=datetime(2026, 12, 18, 9, 0))
    with pytest.raises(ValueError):
        create(repo, at=datetime(2026, 12, 18, 9, 0, tzinfo=timezone(timedelta(hours=5))))


# --- restart recovery -----------------------------------------------------------------------


def test_restart_marks_unfinished_runs_interrupted_and_keeps_partial_traces(repo, record):
    finished = start(repo, "RUN-0000000000000001")
    repo.complete(finished, record, T0)
    running = start(repo, "RUN-0000000000000002", strategy="ai")
    repo.record_progress(running, partial_of(record, 5), T0)
    queued = create(repo, "RUN-0000000000000003")
    reopened = InvestigationRepository(repo.path)
    assert reopened.initialise() == 2
    for run_id in (running, queued):
        summary = reopened.get(run_id).summary
        assert (summary.status, summary.error_code) == ("error", INTERRUPTED)
        assert summary.completed_at is not None
    assert len(reopened.get(running).partial.steps) == 5
    assert reopened.get(finished).record == record
    assert reopened.initialise() == 0


# --- reads and corruption -------------------------------------------------------------------


def test_lists_are_newest_first_filtered_and_limited(repo):
    for n in range(5):
        create(repo, f"RUN-000000000000000{n}", T0 + timedelta(minutes=n))
    runs = repo.list_recent(limit=3)
    assert [r.run_id for r in runs] == [f"RUN-000000000000000{n}" for n in (4, 3, 2)]
    assert repo.list_recent(incident_id="INC-000000") == []
    assert len(repo.list_recent(incident_id="INC-AB4B24")) == 5


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("result_json", "not json"),
        ("result_json", "{}"),
        ("trace_json", '{"steps": "x"}'),
        ("outcome", "abstained"),  # the summary column disagrees with the record
        ("incident_id", "INC-000000"),
    ],
)
def test_corrupted_rows_are_detected(repo, record, column, value):
    run_id = start(repo)
    repo.complete(run_id, record, T0)
    with sqlite3.connect(repo.path) as db:
        db.execute(f"UPDATE investigations SET {column} = ? WHERE run_id = ?", (value, run_id))
    with pytest.raises(CorruptedRunError):
        repo.get(run_id)


def test_a_reason_on_a_diagnosed_run_is_refused_by_the_schema(repo, record):
    run_id = start(repo)
    repo.complete(run_id, record, T0)
    with pytest.raises(sqlite3.IntegrityError), sqlite3.connect(repo.path) as db:
        db.execute(
            "UPDATE investigations SET outcome_reason = 'insufficient_evidence' WHERE run_id = ?",
            (run_id,),
        )


@pytest.mark.parametrize("value", ["not json", "{}", '{"investigation_id": "x"}'])
def test_a_corrupted_partial_trace_is_detected(repo, record, value):
    run_id = start(repo, strategy="ai")
    repo.record_progress(run_id, partial_of(record, 2), T0)
    with sqlite3.connect(repo.path) as db:
        db.execute("UPDATE investigations SET partial_json = ? WHERE run_id = ?", (value, run_id))
    with pytest.raises(CorruptedRunError):
        repo.get(run_id)


def test_a_partial_trace_with_misnumbered_steps_is_corrupted(repo, record):
    run_id = start(repo, strategy="ai")
    partial = partial_of(record, 3).model_dump(mode="json")
    partial["steps"] = partial["steps"][1:]  # starts at index 1
    with sqlite3.connect(repo.path) as db:
        db.execute(
            "UPDATE investigations SET partial_json = ? WHERE run_id = ?",
            (json.dumps(partial), run_id),
        )
    with pytest.raises(CorruptedRunError):
        repo.get(run_id)


def test_a_record_breaking_a_domain_invariant_is_corrupted(repo, record):
    """A result whose trace says something else (R2 / record invariants) is refused."""

    run_id = start(repo)
    repo.complete(run_id, record, T0)
    trace = record.trace.model_dump(mode="json") | {"final_outcome": "abstained"}
    with sqlite3.connect(repo.path) as db:
        db.execute(
            "UPDATE investigations SET trace_json = ? WHERE run_id = ?",
            (json.dumps(trace), run_id),
        )
    with pytest.raises(CorruptedRunError):
        repo.get(run_id)


def test_an_unreadable_row_is_skipped_in_lists(repo):
    create(repo, "RUN-0000000000000001")
    create(repo, "RUN-0000000000000002", T0 + timedelta(minutes=1))
    with sqlite3.connect(repo.path) as db:
        db.execute(
            "UPDATE investigations SET created_at = 'garbage' WHERE run_id = ?",
            ("RUN-0000000000000002",),
        )
    assert [r.run_id for r in repo.list_recent()] == ["RUN-0000000000000001"]


_INSERT = (
    "INSERT INTO investigations (run_id, incident_id, strategy, status, created_at, "
    "updated_at, started_at, completed_at, result_json, trace_json, outcome, error_code) "
    "VALUES (?, 'INC-AB4B24', ?, ?, 'x', 'x', ?, ?, ?, ?, ?, ?)"
)


@pytest.mark.parametrize(
    "params",
    [
        ("RUN-0000000000000009", "magic", "queued", None, None, None, None, None, None),
        ("bad", "rules", "queued", None, None, None, None, None, None),
        ("RUN-0000000000000009", "rules", "paused", None, None, None, None, None, None),
        # completed without a record
        ("RUN-0000000000000009", "rules", "completed", "x", "y", None, None, None, None),
        # queued but already started
        ("RUN-0000000000000009", "rules", "queued", "x", None, None, None, None, None),
        # running without a start time
        ("RUN-0000000000000009", "rules", "running", None, None, None, None, None, None),
        # running but finished
        ("RUN-0000000000000009", "rules", "running", "x", "y", None, None, None, None),
        # error without a code
        ("RUN-0000000000000009", "rules", "error", "x", "y", None, None, None, None),
        # an outcome on a run that did not complete
        ("RUN-0000000000000009", "rules", "error", "x", "y", None, None, "failed", "e"),
    ],
)
def test_the_schema_rejects_inconsistent_rows(repo, params):
    with pytest.raises(sqlite3.IntegrityError), sqlite3.connect(repo.path) as db:
        db.execute(_INSERT, params)


# --- migrations -----------------------------------------------------------------------------


def test_a_version_1_database_is_migrated_with_its_runs(tmp_path, record, abstained):
    path = tmp_path / "v1.db"
    with sqlite3.connect(path) as db:
        db.executescript(V1_SCHEMA)
        db.execute(
            "INSERT INTO investigations VALUES (?, 'INC-AB4B24', 'rules', 'completed', ?, ?, "
            "'rules-v1', ?, 'diagnosed', ?, ?, NULL, NULL)",
            (
                "RUN-0000000000000001",
                T0.isoformat(),
                (T0 + timedelta(seconds=1)).isoformat(),
                record.result.investigation_id,
                record.result.model_dump_json(),
                record.trace.model_dump_json(),
            ),
        )
        db.execute(
            "INSERT INTO investigations (run_id, incident_id, strategy, status, started_at) "
            "VALUES ('RUN-0000000000000002', 'INC-AB4B24', 'ai', 'running', ?)",
            (T0.isoformat(),),
        )
        db.execute(
            "INSERT INTO investigations VALUES ('RUN-0000000000000004', 'INC-AB4B24', 'ai', "
            "'completed', ?, ?, 'graph-v2', ?, 'abstained', ?, ?, NULL, NULL)",
            (
                T0.isoformat(),
                T0.isoformat(),
                abstained.result.investigation_id,
                abstained.result.model_dump_json(),
                abstained.trace.model_dump_json(),
            ),
        )
    repo = InvestigationRepository(path)
    assert repo.initialise() == 1  # the v1 run left running is interrupted
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"investigations"}
    migrated = repo.get("RUN-0000000000000001")
    assert migrated.record == record
    assert migrated.summary.created_at == T0 == migrated.summary.started_at
    assert repo.get("RUN-0000000000000002").summary.error_code == INTERRUPTED
    reasoned = repo.get("RUN-0000000000000004")  # the reason column is filled from the result
    assert reasoned.record == abstained
    assert reasoned.summary.outcome_reason == "insufficient_evidence"
    create(repo, "RUN-0000000000000003")  # the new columns work after migration


def test_a_newer_schema_is_refused(tmp_path):
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(RepositoryError, match="not supported"):
        InvestigationRepository(path).initialise()


def test_a_foreign_database_is_refused(tmp_path):
    path = tmp_path / "other.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE something (x)")
    with pytest.raises(RepositoryError, match="unknown tables"):
        InvestigationRepository(path).initialise()


def test_a_file_that_is_not_sqlite_is_refused(tmp_path):
    path = tmp_path / "garbage.db"
    path.write_bytes(b"this is not a database" * 100)
    with pytest.raises(RepositoryError):
        InvestigationRepository(path).initialise()


# --- contention -----------------------------------------------------------------------------


def test_concurrent_writers_and_readers_do_not_lose_updates(repo, record):
    """16 threads each drive their own run through the whole lifecycle while 4 threads poll."""

    errors: list[BaseException] = []
    done = threading.Event()

    def writer(n: int) -> None:
        try:
            run_id = f"RUN-{n:016X}"
            create(repo, run_id, T0 + timedelta(seconds=n))
            repo.mark_running(run_id, T0, "rules-v1")
            for steps in range(1, 6):
                repo.record_progress(run_id, partial_of(record, steps), T0)
            repo.complete(run_id, record, T0)
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)

    def reader() -> None:
        try:
            while not done.is_set():
                for summary in repo.list_recent(limit=50):
                    repo.get(summary.run_id)  # every row is always readable and valid
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    readers = [threading.Thread(target=reader) for _ in range(4)]
    writers = [threading.Thread(target=writer, args=(n,)) for n in range(16)]
    for thread in readers + writers:
        thread.start()
    for thread in writers:
        thread.join()
    done.set()
    for thread in readers:
        thread.join()
    assert errors == []
    runs = repo.list_recent(limit=50)
    assert len(runs) == 16 and {r.status for r in runs} == {"completed"}


def test_a_long_write_lock_is_waited_for_not_failed(repo):
    """Another connection holding the write lock briefly delays a write; it does not fail it."""

    blocker = sqlite3.connect(repo.path, isolation_level=None, check_same_thread=False)
    blocker.execute("BEGIN IMMEDIATE")
    released = threading.Timer(0.3, lambda: blocker.execute("COMMIT"))
    released.start()
    try:
        create(repo)  # waits on busy_timeout until the blocker commits
    finally:
        released.join()
        blocker.close()
    assert repo.get("RUN-0000000000000001").summary.status == "queued"
