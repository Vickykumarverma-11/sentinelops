"""SQLite persistence of investigation runs (stdlib ``sqlite3``, one table).

A *run* is one API request to investigate an incident. Its ID (``RUN-`` + 16
hex) is new for every request, because the domain ``investigation_id`` is
deterministic per incident and investigator (``rules-v1``: one ID per
incident), so it cannot identify repeated runs.

**Schema** (version 1, tracked in ``PRAGMA user_version``)::

    investigations(
        run_id TEXT PRIMARY KEY,
        incident_id TEXT, strategy TEXT ('rules' | 'ai'),
        status TEXT ('running' | 'completed' | 'error'),
        started_at TEXT, completed_at TEXT,          -- ISO 8601 UTC
        investigator TEXT, investigation_id TEXT, outcome TEXT,
        result_json TEXT, trace_json TEXT,           -- completed runs only
        error_code TEXT, error_message TEXT)         -- error runs only

``result_json`` and ``trace_json`` are the domain ``InvestigationResult`` and
``InvestigationTrace`` serialised by Pydantic. Reading a run rebuilds the
``InvestigationRecord``, so every domain invariant (R2, "a diagnosis is the
accepted proposal", ...) is re-checked: a row that fails is reported as
corrupted, never served half-valid. The summary columns (outcome, ...) let
lists work without parsing the JSON.

Migration: a database at ``user_version`` 0 gets the schema created; at 1 it
is used as is; anything newer is refused. A run left ``running`` by a server
that stopped mid-investigation is marked ``error / interrupted`` at startup.

Nothing here can hold ground truth: the records carry none (T2), and there is
no column for a scenario, label, secret or file path.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from sentinelops.domain.investigation import (
    InvestigationRecord,
    InvestigationResult,
    InvestigationTrace,
)

SCHEMA_VERSION = 1

_SCHEMA = """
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
"""

_COLUMNS = (
    "run_id, incident_id, strategy, status, started_at, completed_at, investigator, "
    "investigation_id, outcome, error_code, error_message"
)

INTERRUPTED = "interrupted"


class RepositoryError(Exception):
    """The database cannot be opened or has an unsupported schema."""


class RunNotFoundError(LookupError):
    pass


class CorruptedRunError(Exception):
    """A stored run no longer satisfies the domain contracts."""

    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_id: str
    incident_id: str
    strategy: str
    status: str
    started_at: datetime
    completed_at: datetime | None
    investigator: str | None
    investigation_id: str | None
    outcome: str | None
    error_code: str | None
    error_message: str | None


@dataclass(frozen=True, slots=True)
class StoredRun:
    summary: RunSummary
    record: InvestigationRecord | None  # completed runs only


def _text(moment: datetime) -> str:
    if moment.utcoffset() is None or moment.utcoffset().total_seconds() != 0:
        raise ValueError("timestamps must be timezone-aware UTC")
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _moment(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text).astimezone(UTC)


class InvestigationRepository:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        try:
            connection = sqlite3.connect(self.path, timeout=10.0)
        except sqlite3.Error as error:
            raise RepositoryError("the investigation database cannot be opened") from error
        with closing(connection):
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:  # one transaction: commit, or roll back on error
                yield connection

    # --- lifecycle --------------------------------------------------------------------------

    def initialise(self) -> int:
        """Create or check the schema; mark runs a stopped server left running.

        Returns how many runs were marked interrupted.
        """

        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connect() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    tables = db.execute(
                        "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
                    ).fetchone()[0]
                    if tables:
                        raise RepositoryError("the database holds unknown tables; refusing it")
                    db.executescript(_SCHEMA)
                    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                elif version != SCHEMA_VERSION:
                    raise RepositoryError(
                        f"database schema version {version} is not supported "
                        f"(this build uses {SCHEMA_VERSION})"
                    )
                cursor = db.execute(
                    "UPDATE investigations SET status = 'error', completed_at = ?, "
                    "error_code = ?, error_message = ? WHERE status = 'running'",
                    (
                        _text(datetime.now(UTC)),
                        INTERRUPTED,
                        "The server stopped before this investigation finished.",
                    ),
                )
                return cursor.rowcount
        except sqlite3.DatabaseError as error:
            raise RepositoryError("the investigation database is not usable") from error

    def ping(self) -> bool:
        try:
            with self._connect() as db:
                db.execute("SELECT 1 FROM investigations LIMIT 1").fetchall()
            return True
        except (sqlite3.Error, RepositoryError):
            return False

    # --- writes -----------------------------------------------------------------------------

    def start(self, *, run_id: str, incident_id: str, strategy: str, started_at: datetime) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO investigations (run_id, incident_id, strategy, status, started_at) "
                "VALUES (?, ?, ?, 'running', ?)",
                (run_id, incident_id, strategy, _text(started_at)),
            )

    def complete(self, run_id: str, record: InvestigationRecord, completed_at: datetime) -> None:
        result = record.result
        self._finish(
            run_id,
            "status = 'completed', completed_at = ?, investigator = ?, investigation_id = ?, "
            "outcome = ?, result_json = ?, trace_json = ?",
            (
                _text(completed_at),
                result.investigator,
                result.investigation_id,
                result.outcome.value,
                result.model_dump_json(),
                record.trace.model_dump_json(),
            ),
        )

    def fail(
        self,
        run_id: str,
        *,
        code: str,
        message: str,
        completed_at: datetime,
        investigator: str | None = None,
    ) -> None:
        self._finish(
            run_id,
            "status = 'error', completed_at = ?, error_code = ?, error_message = ?, "
            "investigator = ?",
            (_text(completed_at), code, message[:500], investigator),
        )

    def _finish(self, run_id: str, assignments: str, values: tuple) -> None:
        with self._connect() as db:
            cursor = db.execute(
                f"UPDATE investigations SET {assignments} "  # noqa: S608 - fixed fragments
                "WHERE run_id = ? AND status = 'running'",
                (*values, run_id),
            )
            if cursor.rowcount != 1:
                raise RunNotFoundError(run_id)

    # --- reads ------------------------------------------------------------------------------

    def get(self, run_id: str) -> StoredRun:
        with self._connect() as db:
            row = db.execute(
                f"SELECT {_COLUMNS}, result_json, trace_json FROM investigations WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        try:
            summary = _summary(row[:11])
            record = None
            if summary.status == "completed":
                record = InvestigationRecord(
                    result=InvestigationResult.model_validate_json(row[11]),
                    trace=InvestigationTrace.model_validate_json(row[12]),
                )
                if (
                    record.result.outcome.value != summary.outcome
                    or record.result.incident_id != summary.incident_id
                ):
                    raise ValueError("summary columns disagree with the record")
        except (ValidationError, ValueError, TypeError) as error:
            raise CorruptedRunError(run_id) from error
        return StoredRun(summary=summary, record=record)

    def list_recent(self, *, limit: int = 50, incident_id: str | None = None) -> list[RunSummary]:
        query = f"SELECT {_COLUMNS} FROM investigations"
        params: tuple = ()
        if incident_id is not None:
            query += " WHERE incident_id = ?"
            params = (incident_id,)
        query += " ORDER BY started_at DESC, run_id LIMIT ?"
        with self._connect() as db:
            rows = db.execute(query, (*params, limit)).fetchall()
        summaries = []
        for row in rows:
            try:
                summaries.append(_summary(row))
            except (ValueError, TypeError):
                continue  # an unreadable row is skipped in lists; get() reports it
        return summaries


def _summary(row: tuple) -> RunSummary:
    started = _moment(row[4])
    if started is None:
        raise ValueError("missing start time")
    return RunSummary(
        run_id=row[0],
        incident_id=row[1],
        strategy=row[2],
        status=row[3],
        started_at=started,
        completed_at=_moment(row[5]),
        investigator=row[6],
        investigation_id=row[7],
        outcome=row[8],
        error_code=row[9],
        error_message=row[10],
    )
