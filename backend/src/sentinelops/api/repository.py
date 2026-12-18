"""SQLite persistence of investigation runs (stdlib ``sqlite3``, one table).

A *run* is one accepted request to investigate an incident. Its ID (``RUN-`` +
16 hex) is new for every request, because the domain ``investigation_id`` is
deterministic per incident and investigator, so it cannot identify repeated
runs.

**Lifecycle** (S10.1; every transition is one conditional UPDATE, so an
invalid transition changes nothing and raises ``InvalidTransitionError``)::

    queued ──► running ──► completed        (record persisted in the same UPDATE)
       │          │
       └──────────┴─────► error             (model_unavailable, investigation_error,
                                             interrupted, ...; partial trace kept)

``completed`` and ``error`` are terminal. A run becomes ``completed`` only in
the UPDATE that writes its result and trace, so a completed run without its
record cannot exist (and a CHECK constraint enforces it again).

**Schema** (version 2, ``PRAGMA user_version``)::

    investigations(
        run_id TEXT PRIMARY KEY, incident_id, strategy ('rules' | 'ai'),
        status ('queued' | 'running' | 'completed' | 'error'),
        request_key TEXT UNIQUE,                     -- Idempotency-Key, optional
        created_at, started_at, completed_at, updated_at,   -- ISO 8601 UTC
        investigator, investigation_id, outcome, outcome_reason,
        result_json, trace_json,                     -- completed runs only
        partial_json,                                -- trace so far (running / error)
        progress_tool_calls, progress_model_turns,
        error_code, error_message)                   -- error runs only

``result_json`` / ``trace_json`` are the domain ``InvestigationResult`` and
``InvestigationTrace``; ``partial_json`` is a ``PartialTrace`` of domain trace
objects. Reading a run re-validates all of them, so a row that breaks a
domain invariant is reported as corrupted, never served half-valid.

**Migrations:** ``user_version`` 0 → create v2; 1 → rebuild the table as v2
in one transaction (rows kept; ``started_at`` becomes ``created_at``; the
outcome reason is read from the stored result); 2 →
use; anything else, or unknown tables in a new file, → refuse.

**Concurrency:** one connection per operation (no connection is shared
between threads), WAL journal mode so polling readers never wait for a
writer, and ``busy_timeout`` for writer contention.

Nothing here can hold ground truth: the records carry none (T2), and there
is no column for a scenario, label, secret or file path.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from sentinelops.domain.investigation import (
    CandidateAnalysis,
    CandidateReview,
    InvestigationId,
    InvestigationRecord,
    InvestigationResult,
    InvestigationTrace,
    InvestigatorSettings,
    ModelTurn,
    TraceStep,
)

SCHEMA_VERSION = 2
BUSY_TIMEOUT_MS = 10_000

_TABLE = """
CREATE TABLE investigations (
    run_id TEXT PRIMARY KEY CHECK (run_id GLOB 'RUN-[0-9A-F]*' AND length(run_id) = 20),
    incident_id TEXT NOT NULL,
    strategy TEXT NOT NULL CHECK (strategy IN ('rules', 'ai')),
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'error')),
    request_key TEXT UNIQUE,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    investigator TEXT,
    investigation_id TEXT,
    outcome TEXT CHECK (outcome IN ('diagnosed', 'abstained', 'failed')),
    outcome_reason TEXT,
    result_json TEXT,
    trace_json TEXT,
    partial_json TEXT,
    progress_tool_calls INTEGER NOT NULL DEFAULT 0 CHECK (progress_tool_calls >= 0),
    progress_model_turns INTEGER NOT NULL DEFAULT 0 CHECK (progress_model_turns >= 0),
    error_code TEXT,
    error_message TEXT,
    CHECK ((status = 'completed') = (result_json IS NOT NULL AND trace_json IS NOT NULL
                                     AND outcome IS NOT NULL)),
    CHECK (outcome IS NULL OR status = 'completed'),
    CHECK (outcome_reason IS NULL OR outcome IN ('abstained', 'failed')),
    CHECK ((status = 'error') = (error_code IS NOT NULL)),
    CHECK ((status IN ('completed', 'error')) = (completed_at IS NOT NULL)),
    CHECK (status <> 'queued' OR started_at IS NULL),
    CHECK (status NOT IN ('running', 'completed') OR started_at IS NOT NULL),
    CHECK (status <> 'completed' OR partial_json IS NULL)
);
CREATE INDEX investigations_by_creation ON investigations (created_at DESC, run_id);
CREATE INDEX investigations_by_incident ON investigations (incident_id, created_at DESC);
"""

_MIGRATE_1_TO_2 = (
    "BEGIN;\n"
    "DROP INDEX IF EXISTS investigations_by_start;\n"
    "DROP INDEX IF EXISTS investigations_by_incident;\n"
    "ALTER TABLE investigations RENAME TO investigations_v1;\n"
    + _TABLE
    + """
INSERT INTO investigations (
    run_id, incident_id, strategy, status, created_at, started_at, completed_at,
    updated_at, investigator, investigation_id, outcome, outcome_reason, result_json,
    trace_json, error_code, error_message)
SELECT run_id, incident_id, strategy, status, started_at, started_at, completed_at,
       coalesce(completed_at, started_at), investigator, investigation_id, outcome,
       coalesce(json_extract(result_json, '$.abstention_reason'),
                json_extract(result_json, '$.failure_reason')),
       result_json, trace_json, error_code, error_message
FROM investigations_v1;
DROP TABLE investigations_v1;
PRAGMA user_version = 2;
COMMIT;
"""
)

_COLUMNS = (
    "run_id, incident_id, strategy, status, created_at, started_at, completed_at, "
    "updated_at, investigator, investigation_id, outcome, error_code, error_message, "
    "progress_tool_calls, progress_model_turns, partial_json IS NOT NULL, outcome_reason"
)
_SUMMARY_WIDTH = 17

ACTIVE = ("queued", "running")
INTERRUPTED = "interrupted"
INTERRUPTED_MESSAGE = "The server stopped before this investigation finished. Start a new run."


class RepositoryError(Exception):
    """The database cannot be opened or has an unsupported schema."""


class RunNotFoundError(LookupError):
    pass


class InvalidTransitionError(Exception):
    """The run is not in a state that allows the requested change."""

    def __init__(self, run_id: str, wanted: str) -> None:
        super().__init__(f"{run_id}: cannot {wanted}")
        self.run_id = run_id


class DuplicateRequestError(Exception):
    """A run with this request key already exists."""

    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id


class CorruptedRunError(Exception):
    """A stored run no longer satisfies the domain contracts."""

    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id


class PartialTrace(BaseModel):
    """The audit trail of an unfinished or interrupted run: domain objects only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    investigation_id: InvestigationId
    steps: tuple[TraceStep, ...]
    model_turns: tuple[ModelTurn, ...]
    candidate_analysis: CandidateAnalysis | None
    reviews: tuple[CandidateReview, ...]
    settings: InvestigatorSettings | None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if [s.index for s in self.steps] != list(range(len(self.steps))):
            raise ValueError("partial steps must be numbered 0, 1, 2, ...")
        if [t.index for t in self.model_turns] != list(range(len(self.model_turns))):
            raise ValueError("partial model turns must be numbered 0, 1, 2, ...")
        # A turn may name a step that had not run yet when the snapshot was taken.
        if self.model_turns and self.settings is None:
            raise ValueError("model turns need the model settings")
        return self


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_id: str
    incident_id: str
    strategy: str
    status: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime
    investigator: str | None
    investigation_id: str | None
    outcome: str | None
    error_code: str | None
    error_message: str | None
    progress_tool_calls: int
    progress_model_turns: int
    has_partial: bool
    outcome_reason: str | None  # the abstention or failure reason of a completed run

    @property
    def terminal(self) -> bool:
        return self.status in ("completed", "error")


@dataclass(frozen=True, slots=True)
class StoredRun:
    summary: RunSummary
    record: InvestigationRecord | None  # completed runs only
    partial: PartialTrace | None  # running or error runs with recorded progress


def _text(moment: datetime) -> str:
    offset = moment.utcoffset()
    if offset is None or offset.total_seconds() != 0:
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
            connection = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000)
        except sqlite3.Error as error:
            raise RepositoryError("the investigation database cannot be opened") from error
        with closing(connection):
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            with connection:  # one transaction: commit, or roll back on error
                yield connection

    # --- lifecycle --------------------------------------------------------------------------

    def initialise(self, now: datetime | None = None) -> int:
        """Create, migrate or check the schema; mark unfinished runs interrupted.

        Returns how many runs were marked interrupted.
        """

        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with closing(sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000)) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    tables = db.execute(
                        "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
                    ).fetchone()[0]
                    if tables:
                        raise RepositoryError("the database holds unknown tables; refusing it")
                    db.executescript(
                        f"BEGIN;\n{_TABLE}\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;"
                    )
                elif version == 1:
                    db.executescript(_MIGRATE_1_TO_2)
                elif version != SCHEMA_VERSION:
                    raise RepositoryError(
                        f"database schema version {version} is not supported "
                        f"(this build uses {SCHEMA_VERSION})"
                    )
                db.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError as error:
            raise RepositoryError("the investigation database is not usable") from error
        return self.interrupt_unfinished(now or datetime.now(UTC))

    def interrupt_unfinished(self, now: datetime, message: str = INTERRUPTED_MESSAGE) -> int:
        """Every queued or running run becomes ``error / interrupted`` (partial trace kept)."""

        with self._connect() as db:
            cursor = db.execute(
                "UPDATE investigations SET status = 'error', completed_at = ?, updated_at = ?, "
                "error_code = ?, error_message = ? WHERE status IN ('queued', 'running')",
                (_text(now), _text(now), INTERRUPTED, message),
            )
            return cursor.rowcount

    def ping(self) -> bool:
        try:
            with self._connect() as db:
                db.execute("SELECT 1 FROM investigations LIMIT 1").fetchall()
            return True
        except (sqlite3.Error, RepositoryError):
            return False

    # --- writes -----------------------------------------------------------------------------

    def create(
        self,
        *,
        run_id: str,
        incident_id: str,
        strategy: str,
        created_at: datetime,
        request_key: str | None = None,
    ) -> None:
        """Persist a new ``queued`` run. ``DuplicateRequestError`` if the key exists."""

        try:
            with self._connect() as db:
                db.execute(
                    "INSERT INTO investigations (run_id, incident_id, strategy, status, "
                    "request_key, created_at, updated_at) VALUES (?, ?, ?, 'queued', ?, ?, ?)",
                    (
                        run_id,
                        incident_id,
                        strategy,
                        request_key,
                        _text(created_at),
                        _text(created_at),
                    ),
                )
        except sqlite3.IntegrityError:
            existing = self.find_by_request_key(request_key) if request_key else None
            if existing is None:
                raise
            raise DuplicateRequestError(existing.run_id) from None

    def find_by_request_key(self, request_key: str) -> RunSummary | None:
        with self._connect() as db:
            row = db.execute(
                f"SELECT {_COLUMNS} FROM investigations WHERE request_key = ?", (request_key,)
            ).fetchone()
        return None if row is None else _summary(row)

    def mark_running(self, run_id: str, started_at: datetime, investigator: str) -> None:
        self._transition(
            run_id,
            "start",
            "status = 'running', started_at = ?, updated_at = ?, investigator = ?",
            (_text(started_at), _text(started_at), investigator),
            ("queued",),
        )

    def record_progress(self, run_id: str, partial: PartialTrace, now: datetime) -> None:
        self._transition(
            run_id,
            "record progress",
            "partial_json = ?, progress_tool_calls = ?, progress_model_turns = ?, "
            "updated_at = ?, investigation_id = ?",
            (
                partial.model_dump_json(),
                len(partial.steps),
                len(partial.model_turns),
                _text(now),
                partial.investigation_id,
            ),
            ("running",),
        )

    def complete(self, run_id: str, record: InvestigationRecord, completed_at: datetime) -> None:
        result = record.result
        self._transition(
            run_id,
            "complete",
            "status = 'completed', completed_at = ?, updated_at = ?, investigator = ?, "
            "investigation_id = ?, outcome = ?, outcome_reason = ?, result_json = ?, "
            "trace_json = ?, partial_json = NULL, progress_tool_calls = ?, "
            "progress_model_turns = ?",
            (
                _text(completed_at),
                _text(completed_at),
                result.investigator,
                result.investigation_id,
                result.outcome.value,
                _reason(result),
                result.model_dump_json(),
                record.trace.model_dump_json(),
                len(record.trace.steps),
                len(record.trace.model_turns),
            ),
            ("running",),
        )

    def fail(
        self,
        run_id: str,
        *,
        code: str,
        message: str,
        completed_at: datetime,
        partial: PartialTrace | None = None,
    ) -> None:
        """``queued | running → error``. A given partial trace replaces the stored one."""

        assignments = "status = 'error', completed_at = ?, updated_at = ?, error_code = ?, "
        assignments += "error_message = ?"
        values: tuple = (_text(completed_at), _text(completed_at), code, message[:500])
        if partial is not None:
            assignments += (
                ", partial_json = ?, progress_tool_calls = ?, progress_model_turns = ?, "
                "investigation_id = ?"
            )
            values += (
                partial.model_dump_json(),
                len(partial.steps),
                len(partial.model_turns),
                partial.investigation_id,
            )
        self._transition(run_id, "fail", assignments, values, ACTIVE)

    def _transition(
        self, run_id: str, wanted: str, assignments: str, values: tuple, allowed: tuple[str, ...]
    ) -> None:
        marks = ", ".join("?" for _ in allowed)
        with self._connect() as db:
            cursor = db.execute(
                f"UPDATE investigations SET {assignments} "  # noqa: S608 - fixed fragments
                f"WHERE run_id = ? AND status IN ({marks})",
                (*values, run_id, *allowed),
            )
            if cursor.rowcount == 1:
                return
            exists = db.execute(
                "SELECT 1 FROM investigations WHERE run_id = ?", (run_id,)
            ).fetchone()
        if exists is None:
            raise RunNotFoundError(run_id)
        raise InvalidTransitionError(run_id, wanted)

    # --- reads ------------------------------------------------------------------------------

    def get(self, run_id: str) -> StoredRun:
        with self._connect() as db:
            row = db.execute(
                f"SELECT {_COLUMNS}, result_json, trace_json, partial_json "
                "FROM investigations WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        try:
            summary = _summary(row[:_SUMMARY_WIDTH])
            result_json, trace_json, partial_json = row[_SUMMARY_WIDTH:]
            record = None
            if summary.status == "completed":
                record = InvestigationRecord(
                    result=InvestigationResult.model_validate_json(result_json),
                    trace=InvestigationTrace.model_validate_json(trace_json),
                )
                if (
                    record.result.outcome.value != summary.outcome
                    or _reason(record.result) != summary.outcome_reason
                    or record.result.incident_id != summary.incident_id
                ):
                    raise ValueError("summary columns disagree with the record")
            partial = (
                PartialTrace.model_validate_json(partial_json) if partial_json is not None else None
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise CorruptedRunError(run_id) from error
        return StoredRun(summary=summary, record=record, partial=partial)

    def list_recent(self, *, limit: int = 50, incident_id: str | None = None) -> list[RunSummary]:
        query = f"SELECT {_COLUMNS} FROM investigations"
        params: tuple = ()
        if incident_id is not None:
            query += " WHERE incident_id = ?"
            params = (incident_id,)
        query += " ORDER BY created_at DESC, run_id LIMIT ?"
        with self._connect() as db:
            rows = db.execute(query, (*params, limit)).fetchall()
        summaries = []
        for row in rows:
            try:
                summaries.append(_summary(row))
            except (ValueError, TypeError):
                continue  # an unreadable row is skipped in lists; get() reports it
        return summaries

    def count_active(self, strategy: str) -> int:
        with self._connect() as db:
            return db.execute(
                "SELECT count(*) FROM investigations WHERE strategy = ? "
                "AND status IN ('queued', 'running')",
                (strategy,),
            ).fetchone()[0]


def _reason(result: InvestigationResult) -> str | None:
    reason = result.abstention_reason or result.failure_reason
    return None if reason is None else reason.value


def _summary(row: tuple) -> RunSummary:
    created, updated = _moment(row[4]), _moment(row[7])
    if created is None or updated is None:
        raise ValueError("missing timestamps")
    return RunSummary(
        run_id=row[0],
        incident_id=row[1],
        strategy=row[2],
        status=row[3],
        created_at=created,
        started_at=_moment(row[5]),
        completed_at=_moment(row[6]),
        updated_at=updated,
        investigator=row[8],
        investigation_id=row[9],
        outcome=row[10],
        error_code=row[11],
        error_message=row[12],
        progress_tool_calls=row[13],
        progress_model_turns=row[14],
        has_partial=bool(row[15]),
        outcome_reason=row[16],
    )
