"""Entry point of the ``graph-v1`` AI investigator.

``investigate_with_model(request, *, store, topology, model, limits, clock)``
is the explicit boundary: the graph receives an incident ID, the sealed
store, the domain topology and a ``ChatModel``, nothing else. Each is
type-checked before anything runs (T8): a ``GroundTruth``,
``SimulationOutput``, ``ObservableEvidence``, dict or look-alike is refused.

Before the graph starts it also refuses to run when LangSmith tracing is
switched on in the environment (it would send prompts, which contain
evidence, off the machine), and asks the model whether it is available
(``ModelUnavailableError`` is raised, never turned into an outcome).
"""

import hashlib
import os
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

from sentinelops.diagnostics.context import require_store_and_topology
from sentinelops.diagnostics.errors import IncidentMismatchError
from sentinelops.domain.identifiers import IncidentId
from sentinelops.domain.investigation import InvestigationRecord, InvestigatorSettings
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.investigation.graph import (
    INVESTIGATOR,
    ClaimMode,
    Dependencies,
    InvestigatorLimits,
    Strategy,
    build_graph,
    monotonic,
)
from sentinelops.investigation.model import ChatModel
from sentinelops.investigation.state import InvestigationState

TRACING_VARIABLES = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)


class InvestigationConfigError(Exception):
    """The environment or configuration would break a local-only guarantee."""


class ModelInvestigationRequest(BaseModel):
    """Only the incident: the model chooses its own tool calls."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    incident_id: IncidentId


def investigation_id(incident_id: str, model_name: str, investigator: str = INVESTIGATOR) -> str:
    digest = hashlib.sha256(f"{incident_id}:{investigator}:{model_name}".encode()).hexdigest()
    return f"INV-{digest[:12].upper()}"


def _refuse_remote_tracing() -> None:
    for name in TRACING_VARIABLES:
        if os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no", "off"):
            raise InvestigationConfigError(
                f"{name} is set: LangSmith tracing would send prompts and evidence off this "
                "machine. Unset it to run the local investigator."
            )


def settings_for(
    model: ChatModel, limits: InvestigatorLimits, strategy: Strategy = Strategy.EXPLORATORY
) -> InvestigatorSettings:
    identity = model.identity
    return InvestigatorSettings(
        model_runtime=identity.runtime,
        model_name=identity.name,
        model_digest=identity.digest,
        temperature=identity.temperature,
        sampling_seed=identity.sampling_seed,
        context_tokens=identity.context_tokens,
        max_output_tokens=identity.max_output_tokens,
        request_timeout_s=identity.request_timeout_s,
        max_iterations=limits.max_iterations,
        max_tool_calls=limits.max_tool_calls,
        max_format_retries=limits.max_format_retries,
        max_wall_clock_s=limits.max_wall_clock_s,
        max_observation_chars=limits.max_observation_chars,
        max_evidence_requests=limits.max_evidence_requests
        if strategy is Strategy.RULES_GUIDED
        else None,
    )


def investigate_with_model(
    request: ModelInvestigationRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
    model: ChatModel,
    limits: InvestigatorLimits | None = None,
    clock: Callable[[], float] = monotonic,
    claim_mode: ClaimMode = ClaimMode.GROUNDED,
    strategy: Strategy = Strategy.RULES_GUIDED,
) -> InvestigationRecord:
    """Run one bounded investigation and return its record (result + trace).

    Raises ``TypeError`` (inputs), ``IncidentMismatchError``,
    ``TopologyMismatchError``, ``InvestigationConfigError`` (remote tracing on)
    and ``ModelUnavailableError``. Every other ending is an outcome:
    ``diagnosed``, ``abstained`` or ``failed`` with its reason.
    """

    if type(request) is not ModelInvestigationRequest:
        raise TypeError(
            f"request must be a ModelInvestigationRequest, got {type(request).__name__}"
        )
    require_store_and_topology(store, topology)
    if request.incident_id != store.incident.id:
        raise IncidentMismatchError(request.incident_id, store.incident.id)
    if not isinstance(model, ChatModel) or isinstance(model, BaseModel):
        raise TypeError(f"model must implement ChatModel, got {type(model).__name__}")
    limits = limits or InvestigatorLimits()
    if type(limits) is not InvestigatorLimits:
        raise TypeError("limits must be InvestigatorLimits")
    if type(claim_mode) is not ClaimMode:
        raise TypeError("claim_mode must be a ClaimMode")
    if type(strategy) is not Strategy:
        raise TypeError("strategy must be a Strategy")
    if strategy is Strategy.RULES_GUIDED and claim_mode is not ClaimMode.GROUNDED:
        raise ValueError("the rules-guided strategy only uses grounded claims")

    _refuse_remote_tracing()
    model.check_available()

    settings = settings_for(model, limits, strategy)
    deps = Dependencies(
        store=store,
        topology=topology,
        model=model,
        limits=limits,
        settings=settings,
        clock=clock,
        claim_mode=claim_mode,
        strategy=strategy,
    )
    initial = InvestigationState(
        investigation_id=investigation_id(
            store.incident.id, settings.model_name, deps.investigator
        ),
        incident_id=store.incident.id,
        started_at=clock(),
    )
    final = build_graph(deps).invoke(
        initial, config={"recursion_limit": limits.recursion_limit(), "callbacks": []}
    )
    record = final["record"]
    if type(record) is not InvestigationRecord:
        raise RuntimeError("the investigation graph ended without a record")
    return record
