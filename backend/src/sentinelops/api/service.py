"""Accepts investigations, runs them in background threads, and records them.

No domain logic lives here; the investigators run unchanged.

**Execution model (S10.1, ADR-018).** ``submit`` validates the request,
persists a ``queued`` run and returns at once; a daemon worker thread then
moves it ``running`` → ``completed`` | ``error``. SQLite is the only source
of truth: clients poll the stored run. Concretely:

- ``rules``: ``diagnostics.investigate_incident`` (``rules-v1``). At most
  ``RULES_WORKERS`` run at the same time; up to ``MAX_ACTIVE_RULES`` may be
  queued or running (more get ``InvestigationBusyError``).
- ``ai``: ``investigation.investigate_with_model`` (``graph-v2``) with the
  local model. One at a time; a second request while one is queued or
  running gets ``InvestigationBusyError``. The rules investigator is
  **never** substituted. After every graph step the trace so far is
  persisted (``partial_json``), so a run that crashes keeps it.
- A model that is unavailable at the start ends the run ``error /
  model_unavailable``; one lost mid-run is the domain outcome ``failed /
  model_unavailable`` (a completed run with its full trace).
- Any other exception ends the run ``error / investigation_error`` with the
  last partial trace. Exception text goes to the server log only.

**Duplicates.** A request may carry an idempotency key (the dashboard sends
one per click). A second request with the same key returns the first run;
the key is unique in SQLite, so two racing requests cannot both create runs.

**Not durable.** Worker threads live in the API process. ``shutdown()`` (the
app lifespan's exit) and the next startup mark every unfinished run
``error / interrupted``; nothing is resumed. A worker that outlives the
shutdown cannot overwrite that: its later writes are rejected as invalid
transitions.
"""

import logging
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sentinelops.api.catalog import IncidentCatalog
from sentinelops.api.repository import (
    DuplicateRequestError,
    InvalidTransitionError,
    InvestigationRepository,
    PartialTrace,
    RunNotFoundError,
    StoredRun,
)
from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.investigation import (
    INVESTIGATOR as AI_INVESTIGATOR,
)
from sentinelops.investigation import (
    ChatModel,
    InvestigationConfigError,
    InvestigationProgress,
    ModelInvestigationRequest,
    ModelUnavailableError,
    investigate_with_model,
)

log = logging.getLogger("sentinelops.api")

StrategyName = Literal["rules", "ai"]
RULES_INVESTIGATOR = "rules-v1"
RULES_WORKERS = 4
MAX_ACTIVE_RULES = 32

MODEL_UNAVAILABLE = "model_unavailable"
CONFIGURATION_ERROR = "configuration_error"
INVESTIGATION_ERROR = "investigation_error"
SHUTDOWN_MESSAGE = "The API was shut down before this investigation finished. Start a new run."


class InvestigationBusyError(Exception):
    def __init__(self, strategy: StrategyName) -> None:
        super().__init__(strategy)
        self.strategy = strategy


class IdempotencyConflictError(Exception):
    """The idempotency key was used for a different incident or strategy."""


class ServiceClosedError(Exception):
    """The service is shutting down and accepts no new runs."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_run_id() -> str:
    return f"RUN-{secrets.token_hex(8).upper()}"


@dataclass(frozen=True, slots=True)
class Submission:
    run: StoredRun
    created: bool  # False: an existing run was returned for a repeated idempotency key


class InvestigationService:
    def __init__(
        self,
        *,
        catalog: IncidentCatalog,
        repository: InvestigationRepository,
        model_factory: Callable[[], ChatModel],
        model_name: str,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.catalog = catalog
        self.repository = repository
        self.model_factory = model_factory
        self.model_name = model_name
        self.clock = clock
        self._lock = threading.Lock()  # guards the counters, the thread set and _closed
        # Serialises key check -> slot reservation -> insert (a few milliseconds), so racing
        # requests with one idempotency key all see the first one's run, never a 409.
        self._submit_lock = threading.Lock()
        self._active = {"rules": 0, "ai": 0}
        self._limits = {"rules": MAX_ACTIVE_RULES, "ai": 1}
        self._rules_slots = threading.BoundedSemaphore(RULES_WORKERS)
        self._threads: set[threading.Thread] = set()
        self._closed = False

    # --- submission -------------------------------------------------------------------------

    def submit(
        self, incident_id: str, strategy: StrategyName, request_key: str | None = None
    ) -> Submission:
        store = self.catalog.get(incident_id)  # UnknownIncidentError: nothing recorded
        with self._submit_lock:
            if request_key is not None:
                existing = self._existing(request_key, incident_id, strategy)
                if existing is not None:
                    return Submission(existing, created=False)
            with self._lock:
                if self._closed:
                    raise ServiceClosedError
                if self._active[strategy] >= self._limits[strategy]:
                    raise InvestigationBusyError(strategy)
                self._active[strategy] += 1  # reserved before the row exists
            run_id = new_run_id()
            try:
                self.repository.create(
                    run_id=run_id,
                    incident_id=incident_id,
                    strategy=strategy,
                    created_at=self.clock(),
                    request_key=request_key,
                )
            except DuplicateRequestError:  # another process used the key (one API per DB)
                self._release(strategy)
                existing = self._existing(request_key or "", incident_id, strategy)
                if existing is None:  # pragma: no cover - the key's row was just seen
                    raise
                return Submission(existing, created=False)
            except BaseException:
                self._release(strategy)
                raise
        accepted = self.repository.get(run_id)  # the persisted queued run, before any work
        worker = threading.Thread(
            target=self._work,
            args=(run_id, store, strategy),
            name=f"investigation-{run_id}",
            daemon=True,  # never delays process exit; unfinished runs are marked interrupted
        )
        with self._lock:
            self._threads.add(worker)
        worker.start()
        return Submission(accepted, created=True)

    def _existing(self, key: str, incident_id: str, strategy: str) -> StoredRun | None:
        summary = self.repository.find_by_request_key(key)
        if summary is None:
            return None
        if summary.incident_id != incident_id or summary.strategy != strategy:
            raise IdempotencyConflictError
        return self.repository.get(summary.run_id)

    def _release(self, strategy: str) -> None:
        with self._lock:
            self._active[strategy] -= 1

    # --- execution --------------------------------------------------------------------------

    def _work(self, run_id: str, store: SealedEvidenceStore, strategy: StrategyName) -> None:
        try:
            if strategy == "rules":
                with self._rules_slots:
                    self._execute(run_id, store, strategy)
            else:
                self._execute(run_id, store, strategy)
        except Exception:  # noqa: BLE001 - a worker must never die silently
            log.exception("run %s: the worker failed outside the investigation", run_id)
        finally:
            self._release(strategy)
            with self._lock:
                self._threads.discard(threading.current_thread())

    def _execute(self, run_id: str, store: SealedEvidenceStore, strategy: StrategyName) -> None:
        investigator = RULES_INVESTIGATOR if strategy == "rules" else AI_INVESTIGATOR
        if not self._write(self.repository.mark_running, run_id, self.clock(), investigator):
            return
        incident_id = store.incident.id
        last: list[PartialTrace] = []  # the most recent partial trace that was persisted

        def on_progress(progress: InvestigationProgress) -> None:
            partial = PartialTrace(
                investigation_id=progress.investigation_id,
                steps=progress.trace_steps,
                model_turns=progress.model_turns,
                candidate_analysis=progress.candidate_analysis,
                reviews=progress.reviews,
                settings=progress.settings,
            )
            if last and _same_size(last[0], partial):
                return  # nothing new was recorded by this graph step
            self.repository.record_progress(run_id, partial, self.clock())
            last[:] = [partial]

        try:
            if strategy == "rules":
                record = investigate_incident(
                    RulesInvestigationRequest(incident_id=incident_id),
                    store=store,
                    topology=self.catalog.topology,
                )
            else:
                record = investigate_with_model(
                    ModelInvestigationRequest(incident_id=incident_id),
                    store=store,
                    topology=self.catalog.topology,
                    model=self.model_factory(),
                    on_progress=on_progress,
                )
        except ModelUnavailableError as error:
            log.warning("run %s: the local model is unavailable: %s", run_id, error)
            self._fail(
                run_id,
                MODEL_UNAVAILABLE,
                f"The local model '{self.model_name}' is not available. Start Ollama "
                "(`ollama serve`) and make sure the model is installed, then try again.",
                last,
            )
        except InvestigationConfigError as error:
            log.warning("run %s: refused by configuration: %s", run_id, error)
            self._fail(
                run_id,
                CONFIGURATION_ERROR,
                "The server environment would send investigation data off this machine "
                "(remote tracing is enabled). Unset it and restart the API.",
                last,
            )
        except Exception:  # noqa: BLE001 - recorded as a safe error; details only in the log
            log.exception("run %s: the %s investigation raised", run_id, strategy)
            self._fail(
                run_id,
                INVESTIGATION_ERROR,
                "The investigation stopped with an internal error. Details are in the server "
                "log. The steps recorded before the error are kept in the trace.",
                last,
            )
        else:
            self._write(self.repository.complete, run_id, record, self.clock())

    def _fail(self, run_id: str, code: str, message: str, last: list[PartialTrace]) -> None:
        self._write(
            self.repository.fail,
            run_id,
            code=code,
            message=message,
            completed_at=self.clock(),
            partial=last[0] if last else None,
        )

    def _write(self, operation: Callable, run_id: str, *args, **kwargs) -> bool:
        """Run one state transition; False when the run was already ended elsewhere."""

        try:
            operation(run_id, *args, **kwargs)
            return True
        except (InvalidTransitionError, RunNotFoundError):
            # Shutdown or restart recovery marked the run interrupted first: keep that.
            log.warning("run %s: %s refused; the run was already ended", run_id, operation.__name__)
            return False

    # --- lifecycle --------------------------------------------------------------------------

    def shutdown(self) -> int:
        """Accept no more runs; mark unfinished runs interrupted. Returns how many."""

        with self._lock:
            self._closed = True
        try:
            count = self.repository.interrupt_unfinished(self.clock(), message=SHUTDOWN_MESSAGE)
        except Exception:  # noqa: BLE001 - shutdown must finish; startup recovery repeats this
            log.exception("shutdown: could not mark unfinished investigations interrupted")
            return 0
        if count:
            log.warning("shutdown: marked %d unfinished investigation(s) interrupted", count)
        return count

    def wait_idle(self, timeout_s: float = 30.0) -> bool:
        """Wait for the worker threads (tests and orderly shutdown). True if all ended."""

        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join(timeout_s)
        return not any(thread.is_alive() for thread in threads)


def _same_size(a: PartialTrace, b: PartialTrace) -> bool:
    return (
        len(a.steps) == len(b.steps)
        and len(a.model_turns) == len(b.model_turns)
        and len(a.reviews) == len(b.reviews)
        and (a.candidate_analysis is None) == (b.candidate_analysis is None)
    )
