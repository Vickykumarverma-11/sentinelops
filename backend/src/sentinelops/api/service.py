"""Runs an investigation for the API and records it. No domain logic lives here.

``InvestigationService.run(incident_id, strategy)``:

1. looks the incident up in the catalog (``UnknownIncidentError`` before
   anything is recorded);
2. records the run as ``running`` with a new run ID;
3. runs the selected investigator, unchanged and synchronously:
   - ``rules``: ``diagnostics.investigate_incident`` (``rules-v1``);
   - ``ai``: ``investigation.investigate_with_model`` with the default
     rules-guided strategy (``graph-v2``) and a local Ollama model. If the
     model is unavailable the run ends ``error / model_unavailable``. The
     rules investigator is **never** substituted;
4. stores the ``InvestigationRecord`` (``completed``) or a fixed, safe error
   message (``error``). Exception text is logged on the server, never stored
   or returned, so no path, URL or traceback reaches a client.

Every ending that the investigators model as an outcome (diagnosed,
abstained, failed with a reason, including ``failed / model_unavailable``
mid-run) is a ``completed`` run: the investigation itself ran and produced a
record. ``error`` means no record exists.

Only one AI investigation runs at a time (the local model serves one request
at a time; a second request gets ``InvestigationBusyError``). Rules runs take
well under a second and are not limited.
"""

import logging
import secrets
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from sentinelops.api.catalog import IncidentCatalog
from sentinelops.api.repository import InvestigationRepository, StoredRun
from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident
from sentinelops.investigation import (
    INVESTIGATOR as AI_INVESTIGATOR,
)
from sentinelops.investigation import (
    ChatModel,
    InvestigationConfigError,
    ModelInvestigationRequest,
    ModelUnavailableError,
    investigate_with_model,
)

log = logging.getLogger("sentinelops.api")

StrategyName = Literal["rules", "ai"]
RULES_INVESTIGATOR = "rules-v1"

MODEL_UNAVAILABLE = "model_unavailable"
CONFIGURATION_ERROR = "configuration_error"
INVESTIGATION_ERROR = "investigation_error"


class InvestigationBusyError(Exception):
    """An AI investigation is already running."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_run_id() -> str:
    return f"RUN-{secrets.token_hex(8).upper()}"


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
        self._ai_lock = threading.Lock()

    def run(self, incident_id: str, strategy: StrategyName) -> StoredRun:
        store = self.catalog.get(incident_id)  # UnknownIncidentError: nothing recorded
        if strategy == "ai":
            if not self._ai_lock.acquire(blocking=False):
                raise InvestigationBusyError
            try:
                return self._run(store, strategy)
            finally:
                self._ai_lock.release()
        return self._run(store, strategy)

    def _run(self, store, strategy: StrategyName) -> StoredRun:
        run_id = new_run_id()
        incident_id = store.incident.id
        self.repository.start(
            run_id=run_id, incident_id=incident_id, strategy=strategy, started_at=self.clock()
        )
        investigator = RULES_INVESTIGATOR if strategy == "rules" else AI_INVESTIGATOR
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
                )
        except ModelUnavailableError as error:
            log.warning("run %s: the local model is unavailable: %s", run_id, error)
            self._error(
                run_id,
                MODEL_UNAVAILABLE,
                f"The local model '{self.model_name}' is not available. Start Ollama "
                "(`ollama serve`) and make sure the model is installed, then try again.",
                investigator,
            )
        except InvestigationConfigError as error:
            log.warning("run %s: refused by configuration: %s", run_id, error)
            self._error(
                run_id,
                CONFIGURATION_ERROR,
                "The server environment would send investigation data off this machine "
                "(remote tracing is enabled). Unset it and restart the API.",
                investigator,
            )
        except Exception:  # noqa: BLE001 - recorded as a safe error; details only in the log
            log.exception("run %s: the %s investigation raised", run_id, strategy)
            self._error(
                run_id,
                INVESTIGATION_ERROR,
                "The investigation stopped with an internal error. Details are in the server log.",
                investigator,
            )
        else:
            self.repository.complete(run_id, record, self.clock())
        return self.repository.get(run_id)

    def _error(self, run_id: str, code: str, message: str, investigator: str) -> None:
        self.repository.fail(
            run_id,
            code=code,
            message=message,
            completed_at=self.clock(),
            investigator=investigator,
        )
