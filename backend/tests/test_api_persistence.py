"""S10: SQLite persistence of investigation runs (``sentinelops.api.repository``)."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta, timezone

import pytest
from api_support import simulate
from conftest import approved_topology

from sentinelops.api.repository import (
    INTERRUPTED,
    SCHEMA_VERSION,
    CorruptedRunError,
    InvestigationRepository,
    RepositoryError,
    RunNotFoundError,
)
from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident
from sentinelops.domain.investigation import InvestigationRecord

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def record() -> InvestigationRecord:
    store = simulate().store
    return investigate_incident(
        RulesInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
    )


@pytest.fixture
def repo(tmp_path) -> InvestigationRepository:
    repository = InvestigationRepository(tmp_path / "nested" / "runs.db")
    repository.initialise()
    return repository


def start(repo, run_id="RUN-0000000000000001", at=T0, strategy="rules"):
    repo.start(run_id=run_id, incident_id="INC-AB4B24", strategy=strategy, started_at=at)
    return run_id


def test_initialise_creates_the_schema_once(repo):
    with sqlite3.connect(repo.path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        columns = [row[1] for row in db.execute("PRAGMA table_info(investigations)")]
    assert columns == [
        "run_id",
        "incident_id",
        "strategy",
        "status",
        "started_at",
        "completed_at",
        "investigator",
        "investigation_id",
        "outcome",
        "result_json",
        "trace_json",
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


def test_a_completed_run_round_trips_exactly(repo, record):
    run_id = start(repo)
    repo.complete(run_id, record, T0 + timedelta(seconds=2))
    stored = repo.get(run_id)
    assert stored.record == record
    assert stored.record.model_dump_json() == record.model_dump_json()
    summary = stored.summary
    assert (summary.status, summary.outcome, summary.investigator) == (
        "completed",
        "diagnosed",
        "rules-v1",
    )
    assert summary.investigation_id == record.result.investigation_id
    assert summary.started_at == T0 and summary.started_at.tzinfo is UTC
    assert summary.completed_at == T0 + timedelta(seconds=2)


def test_an_error_run_keeps_its_code_and_message(repo):
    run_id = start(repo, strategy="ai")
    repo.fail(
        run_id, code="model_unavailable", message="m" * 900, completed_at=T0, investigator="x"
    )
    stored = repo.get(run_id)
    assert stored.record is None
    assert stored.summary.status == "error" and stored.summary.error_code == "model_unavailable"
    assert len(stored.summary.error_message) == 500


def test_a_run_finishes_only_once(repo, record):
    run_id = start(repo)
    repo.complete(run_id, record, T0)
    with pytest.raises(RunNotFoundError):
        repo.fail(run_id, code="x", message="y", completed_at=T0)
    with pytest.raises(RunNotFoundError):
        repo.complete("RUN-00000000000000FF", record, T0)


def test_unknown_run_is_not_found(repo):
    with pytest.raises(RunNotFoundError):
        repo.get("RUN-00000000000000FF")


def test_timestamps_must_be_utc(repo):
    with pytest.raises(ValueError):
        start(repo, at=datetime(2026, 12, 18, 9, 0))
    with pytest.raises(ValueError):
        start(repo, at=datetime(2026, 12, 18, 9, 0, tzinfo=timezone(timedelta(hours=5))))


def test_restart_marks_unfinished_runs_interrupted(repo, record):
    finished = start(repo, "RUN-0000000000000001")
    repo.complete(finished, record, T0)
    unfinished = start(repo, "RUN-0000000000000002")
    reopened = InvestigationRepository(repo.path)
    assert reopened.initialise() == 1
    assert reopened.get(unfinished).summary.error_code == INTERRUPTED
    assert reopened.get(finished).record == record


def test_lists_are_newest_first_filtered_and_limited(repo):
    for n in range(5):
        start(repo, f"RUN-000000000000000{n}", T0 + timedelta(minutes=n))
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
    start(repo, "RUN-0000000000000001")
    start(repo, "RUN-0000000000000002", T0 + timedelta(minutes=1))
    with sqlite3.connect(repo.path) as db:
        db.execute(
            "UPDATE investigations SET started_at = 'garbage' WHERE run_id = ?",
            ("RUN-0000000000000002",),
        )
    assert [r.run_id for r in repo.list_recent()] == ["RUN-0000000000000001"]


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        (
            "INSERT INTO investigations (run_id, incident_id, strategy, status, started_at) "
            "VALUES ('RUN-0000000000000009', 'INC-AB4B24', 'magic', 'running', 'x')",
            (),
        ),
        (
            "INSERT INTO investigations (run_id, incident_id, strategy, status, started_at) "
            "VALUES ('bad', 'INC-AB4B24', 'rules', 'running', 'x')",
            (),
        ),
        (
            "INSERT INTO investigations (run_id, incident_id, strategy, status, started_at, "
            "completed_at) VALUES ('RUN-0000000000000009', 'INC-AB4B24', 'rules', 'completed', "
            "'x', 'y')",
            (),
        ),
    ],
)
def test_the_schema_rejects_inconsistent_rows(repo, sql, params):
    with pytest.raises(sqlite3.IntegrityError), sqlite3.connect(repo.path) as db:
        db.execute(sql, params)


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
