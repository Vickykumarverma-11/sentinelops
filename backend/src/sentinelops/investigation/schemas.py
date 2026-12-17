"""What the model may say: two strict, bounded output schemas.

``AgentAction`` (each loop turn): a short tentative hypothesis, then either a
tool call (name + JSON arguments) or ``conclude``. The tool name is a plain
string here on purpose: an unknown name must reach the allowlist check and be
recorded as a rejected request, not disappear in a parse error.

The final answer (AI_INVESTIGATOR.md §6.1) is either a ``diagnosis`` (root
cause + claims) or an ``abstention`` with a reason, in one of two forms:

- ``GroundedDiagnosisOutput`` (S9.1, default): each claim is a
  ``ClaimProposal``: an evidence ID, the observation it concerns and the
  model's reading of it. No factual field (service, check type, target,
  error type, timestamp, metric value) can be written by the model; the
  deterministic constructor copies them from the stored record.
- ``ReviewOutput`` (S9.2, ``graph-v2``): the model reviews deterministic
  candidates. It picks a candidate by ID (it never writes a root cause),
  gives a verdict, may request one more tool call, and on a diagnosis gives
  grounded ``ClaimProposal``s. Only enums route the graph.
- ``DiagnosisOutput`` (S9, kept as the ablation baseline ``graph-v1``):
  claims are the full ``EvidenceClaim`` union, every field restated by the
  model, compared with the store by the validator.

The JSON schemas sent to the runtime make every field required, which helps
grammar-constrained decoding; parsing here stays authoritative.
"""

import copy
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sentinelops.domain.claims import MAX_PROPOSALS, ClaimProposal, EvidenceClaim
from sentinelops.domain.investigation import AbstentionReason, ReviewVerdict, SignalGroup
from sentinelops.domain.root_cause import RootCause
from sentinelops.investigation.tools import TOOL_NAMES

MAX_CLAIMS = 30
MAX_CONTRADICTING = 30
NO_TOOL = "none"

_CONFIG = ConfigDict(frozen=True, extra="forbid", strict=True)


class AgentAction(BaseModel):
    model_config = _CONFIG

    hypothesis: Annotated[str, StringConstraints(min_length=1, max_length=400)]
    next_step: Literal["call_tool", "conclude"]
    tool: Annotated[str, StringConstraints(max_length=100)] | None = None
    arguments: dict[str, Any] | None = None


class _FinalAnswer(BaseModel):
    model_config = _CONFIG

    decision: Literal["diagnosis", "abstention"]
    root_cause: RootCause | None = None
    abstention_reason: AbstentionReason | None = None
    contradicting_evidence_ids: Annotated[
        tuple[Annotated[str, StringConstraints(max_length=40)], ...],
        Field(max_length=MAX_CONTRADICTING),
    ] = ()
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=800)]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.decision == "diagnosis":
            if self.root_cause is None or self.abstention_reason is not None:
                raise ValueError("a diagnosis needs root_cause and no abstention_reason")
        elif self.root_cause is not None or self.abstention_reason is None:
            raise ValueError("an abstention needs abstention_reason and no root_cause")
        return self


class DiagnosisOutput(_FinalAnswer):
    """S9 (``graph-v1``): claims restated in full by the model."""

    claims: Annotated[tuple[EvidenceClaim, ...], Field(max_length=MAX_CLAIMS)] = ()


class GroundedDiagnosisOutput(_FinalAnswer):
    """S9.1 (``graph-v1.1``): claims are proposals; facts come from the records."""

    claims: Annotated[tuple[ClaimProposal, ...], Field(max_length=MAX_PROPOSALS)] = ()


class EvidenceRequest(BaseModel):
    """A tool call the model asks for; validated by the same allowlist as S9's actions."""

    model_config = _CONFIG

    tool: Annotated[str, StringConstraints(max_length=100)]
    arguments: dict[str, Any]


_IdList = Annotated[
    tuple[Annotated[str, StringConstraints(max_length=40)], ...], Field(max_length=20)
]


class ReviewOutput(BaseModel):
    """S9.2: one review of the candidate hypotheses."""

    model_config = _CONFIG

    # Field order is decoding order (Ollama follows the schema): the analysis comes
    # before the decision, so the model writes its reasoning before committing.
    candidate_id: Annotated[str, StringConstraints(min_length=1, max_length=8)]
    reasoning: Annotated[str, StringConstraints(min_length=1, max_length=800)]
    relevant_evidence_ids: _IdList = ()
    contradicting_evidence_ids: _IdList = ()
    missing_signal_groups: Annotated[tuple[SignalGroup, ...], Field(max_length=5)] = ()
    competing_assessment: Annotated[str, StringConstraints(max_length=400)] = ""
    verdict: ReviewVerdict
    recommendation: Literal["diagnosis", "abstention"]
    abstention_reason: AbstentionReason | None = None
    next_step: Literal["request_evidence", "conclude"]
    evidence_request: EvidenceRequest | None = None
    claims: Annotated[tuple[ClaimProposal, ...], Field(max_length=MAX_PROPOSALS)] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.next_step == "request_evidence":
            # Only the request is acted on; verdict, recommendation and claims are
            # provisional and ignored (the next review must conclude consistently).
            if self.evidence_request is None:
                raise ValueError("request_evidence needs an evidence_request")
            return self
        if self.evidence_request is not None:
            raise ValueError("conclude takes no evidence_request")
        return self

    @property
    def diagnoses(self) -> bool:
        """A conclusion is a diagnosis only when verdict and recommendation both say so."""

        return (
            self.next_step == "conclude"
            and self.verdict is ReviewVerdict.AGREE
            and self.recommendation == "diagnosis"
        )

    @property
    def consistent(self) -> bool:
        return (self.verdict is ReviewVerdict.AGREE) == (self.recommendation == "diagnosis")

    def abstention(self) -> AbstentionReason:
        """The deterministic reason for a conclusion that is not a diagnosis.

        ``insufficient`` always abstains with insufficient_evidence; otherwise the
        model's reason, else contradictory_evidence for ``disagree`` and
        insufficient_evidence for anything inconsistent.
        """

        if self.verdict is ReviewVerdict.INSUFFICIENT:
            return AbstentionReason.INSUFFICIENT_EVIDENCE
        if self.abstention_reason is not None:
            return self.abstention_reason
        if self.verdict is ReviewVerdict.DISAGREE:
            return AbstentionReason.CONTRADICTORY_EVIDENCE
        return AbstentionReason.INSUFFICIENT_EVIDENCE


def _all_required(schema: dict[str, Any]) -> dict[str, Any]:
    schema = copy.deepcopy(schema)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return schema


AGENT_ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "hypothesis": {"type": "string", "minLength": 1, "maxLength": 400},
        "next_step": {"type": "string", "enum": ["call_tool", "conclude"]},
        "tool": {"type": "string", "enum": [*TOOL_NAMES, NO_TOOL]},
        "arguments": {"type": "object"},
    },
    "required": ["hypothesis", "next_step", "tool", "arguments"],
}

DIAGNOSIS_SCHEMA: dict[str, Any] = _all_required(DiagnosisOutput.model_json_schema())
GROUNDED_DIAGNOSIS_SCHEMA: dict[str, Any] = _all_required(
    GroundedDiagnosisOutput.model_json_schema()
)
REVIEW_SCHEMA: dict[str, Any] = _all_required(ReviewOutput.model_json_schema())


def _conclude_only(schema: dict[str, Any]) -> dict[str, Any]:
    schema = copy.deepcopy(schema)
    schema["properties"]["next_step"] = {"enum": ["conclude"], "type": "string"}
    schema["properties"]["evidence_request"] = {"type": "null"}
    return schema


# Used once the evidence-request budget is spent: the decoder can only conclude.
REVIEW_CONCLUDE_SCHEMA: dict[str, Any] = _conclude_only(REVIEW_SCHEMA)
