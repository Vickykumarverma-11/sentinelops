"""``InvestigationState``: the graph's only memory (AI_INVESTIGATOR.md §4).

JSON-safe by construction: strings, numbers, lists and frozen domain models.
No evidence objects (``LogEvent`` is not picklable), no store, topology or
model handle (those are bound into the nodes by the harness), and no field
that could hold hidden data: there is no scenario, seed, role, expected
outcome, ground truth or fingerprint field, and ``extra="forbid"`` rejects
any attempt to add one. Tests serialise and deep-copy the state after every
node.
"""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sentinelops.domain.claims import ProposedDiagnosis
from sentinelops.domain.investigation import (
    AbstentionReason,
    CandidateAnalysis,
    CandidateReview,
    ClaimConstructionReport,
    FailureReason,
    InvestigationOutcome,
    InvestigationRecord,
    ModelTurn,
    TraceStep,
    ValidationReport,
)
from sentinelops.investigation.schemas import (
    AgentAction,
    DiagnosisOutput,
    GroundedDiagnosisOutput,
)


class Phase(StrEnum):
    GATHERING = "gathering"
    REVIEWING = "reviewing"  # S9.2
    DIAGNOSING = "diagnosing"
    CONSTRUCTING = "constructing"
    VALIDATING = "validating"
    FINISHED = "finished"


class Message(BaseModel):
    """A chat message. ``author`` is the chat role (system/user/assistant); the field is
    not called ``role``, a name reserved for hidden labels (T2)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    author: Literal["system", "user", "assistant"]
    content: str


class Observation(BaseModel):
    """What one executed tool call showed the model."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    step: int
    tool: str
    input_json: str
    shown_evidence_ids: tuple[str, ...]
    reduced: bool


class Terminal(BaseModel):
    """The deterministic end decision, before the record is assembled."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    outcome: InvestigationOutcome
    abstention_reason: AbstentionReason | None = None
    failure_reason: FailureReason | None = None
    reason: str


class ReviewAction(StrEnum):
    """S9.2: what an accepted (or refused) review leads to. Routing reads only this."""

    REQUEST_EVIDENCE = "request_evidence"
    RETRY = "retry"  # the review could not be used; one bounded retry
    CONCLUDE = "conclude"  # to claim construction (abstentions end in the review node)


class PendingCall(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    tool: str
    input_json: str


class InvestigationState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    investigation_id: str
    incident_id: str
    started_at: float
    phase: Phase = Phase.GATHERING

    # Observable context.
    incident: dict[str, Any] = Field(default_factory=dict)
    topology: dict[str, Any] = Field(default_factory=dict)
    messages: list[Message] = Field(default_factory=list)

    # Gathering.
    observations: list[Observation] = Field(default_factory=list)
    evidence_ids_seen: list[str] = Field(default_factory=list)  # sorted
    hypotheses: list[str] = Field(default_factory=list)  # model-generated, unvalidated
    pending_action: AgentAction | None = None
    pending_error: str | None = None  # the last reply did not parse as an action
    pending_call: PendingCall | None = None
    last_result: str | None = None  # rendered output waiting to be stored
    last_result_reduced: bool = False
    last_shown_ids: list[str] = Field(default_factory=list)
    executed_calls: dict[str, int] = Field(default_factory=dict)  # input JSON -> step index

    # Rules-guided review (S9.2).
    candidate_analysis: CandidateAnalysis | None = None  # deterministic candidates + bundles
    reviews: list[CandidateReview] = Field(default_factory=list)  # parsed model reviews
    review_action: ReviewAction | None = None
    review_attempts: int = 0  # consecutive unusable reviews (bounded by max_format_retries)
    evidence_requests_used: int = 0

    # Counters (compared with the limits on every routing decision).
    iterations_used: int = 0
    tool_calls_used: int = 0
    format_attempts: int = 0
    sufficiency_prompts: int = 0

    # Diagnosis and validation.
    diagnosis: GroundedDiagnosisOutput | DiagnosisOutput | None = None  # model output, unvalidated
    construction: ClaimConstructionReport | None = None  # grounded mode: the constructor's verdict
    proposal: ProposedDiagnosis | None = None  # claims awaiting validation
    validation: ValidationReport | None = None

    # Audit trail and result.
    trace_steps: list[TraceStep] = Field(default_factory=list)
    model_turns: list[ModelTurn] = Field(default_factory=list)
    terminal: Terminal | None = None
    record: InvestigationRecord | None = None
