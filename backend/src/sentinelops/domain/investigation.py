"""Investigation result, validation report and trace (DOMAIN_MODEL.md §5.8, §5.9; ADR-011).

**InvestigationResult** keeps the approved §5.8 invariants unchanged:

- ``outcome`` is ``diagnosed`` | ``abstained`` | ``failed``;
- ``root_cause`` is present iff ``diagnosed``;
- ``abstention_reason`` (``insufficient_evidence`` | ``contradictory_evidence``)
  is present iff ``abstained``;
- ``failure_reason`` is present iff ``failed``; R2: a diagnosis the validator
  rejects is ``failed / validation_rejected``, never ``abstained``.

It adds the fields §5.8 deferred to the evidence-validation milestone
(supporting and contradicting evidence IDs, confidence) plus an identifier,
the investigator name and an explanation. ``confidence`` and its basis are
present iff ``diagnosed``.

**InvestigationTrace** has the §5.9 fields. ``TraceStep.duration_ms`` is
optional: a deterministic investigator leaves it ``None`` so that identical
runs give identical traces. ``rule_evaluations`` is an additive field for
rule-based investigators; ``model_turns`` and ``settings`` (S9) are additive
fields for model-based investigators: every model call, its unvalidated
hypothesis and its parsed action, and the non-sensitive model configuration.
``claim_construction`` (S9.1, additive) keeps a model's grounded claim
proposals and the deterministic constructor's verdict on them; a rejected
construction is the second auditable form of ``validation_rejected`` (R2).

**InvestigationRecord** pairs a result with its trace and enforces the
cross-object invariants (same IDs, ``final_outcome`` equals ``outcome``, the
R2 audit rule, and a diagnosis that is exactly the accepted proposal).

Nothing here can carry ground truth: there is no scenario, seed, expected
outcome or role field. ``root_cause`` is the investigator's own claim.
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    StringConstraints,
    model_validator,
)

from sentinelops.domain.claims import MAX_PROPOSALS, ClaimProposal, ProposedDiagnosis
from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId
from sentinelops.domain.log_event import ERROR_TYPE_MAX_LENGTH, ERROR_TYPE_PATTERN
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.root_cause import RootCause, RootCauseCategory

_CONFIG = ConfigDict(frozen=True, extra="forbid", strict=True)

InvestigationId = Annotated[str, StringConstraints(pattern=r"^INV-[0-9A-F]{12}$")]
InvestigatorName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9:._-]{1,63}$")]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=500)]
EvidenceIds = tuple[EvidenceId, ...]

MAX_EXPLANATION_LENGTH = 2000
MAX_TRACE_INPUT_LENGTH = 2000


class _Model(BaseModel):
    model_config = _CONFIG


def _sorted_unique(name: str, values: tuple[str, ...]) -> None:
    if list(values) != sorted(set(values)):
        raise ValueError(f"{name} must be sorted and without repeats")


class InvestigationOutcome(StrEnum):
    DIAGNOSED = "diagnosed"
    ABSTAINED = "abstained"
    FAILED = "failed"


class AbstentionReason(StrEnum):
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONTRADICTORY_EVIDENCE = "contradictory_evidence"


class FailureReason(StrEnum):
    STEP_LIMIT_EXCEEDED = "step_limit_exceeded"
    TOOL_ERROR = "tool_error"
    INVALID_MODEL_OUTPUT = "invalid_model_output"
    VALIDATION_REJECTED = "validation_rejected"
    TIMEOUT = "timeout"
    MODEL_UNAVAILABLE = "model_unavailable"  # S9.2: the model runtime went away mid-run


# --- Validation report -------------------------------------------------------------------


class ValidationVerdict(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class RejectionCode(StrEnum):
    """Why the validator rejected a claim or the diagnosis (§5.9 names the first four)."""

    UNKNOWN_EVIDENCE_ID = "unknown_evidence_id"
    FOREIGN_INCIDENT_EVIDENCE = "foreign_incident_evidence"
    INCOMPATIBLE_COMPONENT = "incompatible_component"
    MISSING_DEPENDENCY_HEALTH_EVIDENCE = "missing_dependency_health_evidence"
    UNKNOWN_COMPONENT = "unknown_component"
    EVIDENCE_OUTSIDE_WINDOW = "evidence_outside_window"
    EVIDENCE_TYPE_MISMATCH = "evidence_type_mismatch"
    CLAIM_NOT_SUPPORTED = "claim_not_supported"
    UNRELATED_TO_COMPONENT = "unrelated_to_component"
    CONTRADICTED_CLAIM = "contradicted_claim"
    CLAIM_CONTRADICTS_DIAGNOSIS = "claim_contradicts_diagnosis"
    MISSING_CATEGORY_SIGNAL = "missing_category_signal"
    NO_SUPPORTING_EVIDENCE = "no_supporting_evidence"
    EVIDENCE_NOT_OBSERVED = "evidence_not_observed"  # S9: cited, exists, never shown


class ValidationRejection(_Model):
    code: RejectionCode
    message: ShortText
    evidence_ids: EvidenceIds
    claim_index: NonNegativeInt | None  # position in ProposedDiagnosis.claims; None: diagnosis


class Contradiction(_Model):
    """Store evidence that disagrees with a claim (same signal, same time, other content)."""

    claim_index: NonNegativeInt
    claimed_evidence_ids: EvidenceIds
    contradicting_evidence_ids: EvidenceIds
    message: ShortText


class EvidenceCoverage(_Model):
    cited_claims: NonNegativeInt
    unique_claims: NonNegativeInt
    duplicate_claims: NonNegativeInt
    valid_claims: NonNegativeInt
    rejected_claims: NonNegativeInt
    evidence_types: tuple[str, ...]  # of the valid claims: "HC", "LOG", "MET", sorted
    service_ids: tuple[ServiceId, ...]  # of the valid claims, sorted


class ValidationReport(_Model):
    verdict: ValidationVerdict
    rejections: tuple[ValidationRejection, ...]
    contradictions: tuple[Contradiction, ...]
    valid_evidence_ids: EvidenceIds
    rejected_evidence_ids: EvidenceIds
    coverage: EvidenceCoverage

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.verdict is ValidationVerdict.REJECTED) != bool(self.rejections):
            raise ValueError("verdict is rejected iff there is at least one rejection")
        _sorted_unique("valid_evidence_ids", self.valid_evidence_ids)
        _sorted_unique("rejected_evidence_ids", self.rejected_evidence_ids)
        return self


# --- Claim construction (S9.1) ---------------------------------------------------------------


class ConstructionCode(StrEnum):
    """Why the claim constructor refused a model's claim proposal."""

    UNKNOWN_EVIDENCE_ID = "unknown_evidence_id"  # no such record in this incident
    EVIDENCE_NOT_OBSERVED = "evidence_not_observed"  # exists, never shown to the investigator
    PROPERTY_NOT_APPLICABLE = "property_not_applicable"  # wrong record type / metric / series
    INTERPRETATION_NOT_SUPPORTED = "interpretation_not_supported"  # the record reads otherwise
    DUPLICATE_PROPOSAL = "duplicate_proposal"  # same observation of the same record again
    CONFLICTING_PROPOSALS = "conflicting_proposals"  # same observation, a different reading


class ConstructionRejection(_Model):
    code: ConstructionCode
    message: ShortText
    evidence_ids: EvidenceIds
    proposal_index: NonNegativeInt
    related_index: NonNegativeInt | None = None  # the earlier proposal a repeat refers to


class ClaimConstructionReport(_Model):
    """A model's grounded proposal and what the deterministic constructor made of it.

    No rejection: every proposal became exactly one claim of the proposed
    diagnosis, in order, which the validator then checks. Any rejection: no
    claim is built and nothing is validated (nothing invalid is dropped to
    let the rest through).
    """

    root_cause: RootCause
    proposals: Annotated[tuple[ClaimProposal, ...], Field(max_length=MAX_PROPOSALS)]
    rejections: tuple[ConstructionRejection, ...]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if any(r.proposal_index >= len(self.proposals) for r in self.rejections):
            raise ValueError("a rejection must refer to a proposal")
        if any(
            r.related_index is not None and r.related_index >= r.proposal_index
            for r in self.rejections
        ):
            raise ValueError("a repeat can only refer to an earlier proposal")
        return self

    @property
    def accepted(self) -> bool:
        return not self.rejections


# --- Trace -----------------------------------------------------------------------------------


class TraceStep(_Model):
    """One diagnostic tool call as executed."""

    index: NonNegativeInt
    tool_name: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,63}$")]
    input_json: Annotated[str, StringConstraints(min_length=2, max_length=MAX_TRACE_INPUT_LENGTH)]
    output_summary: ShortText
    evidence_ids: EvidenceIds  # every evidence ID in the tool output, sorted
    error: ShortText | None = None
    duration_ms: NonNegativeFloat | None = None  # None for deterministic investigators

    @model_validator(mode="after")
    def _sorted(self) -> Self:
        _sorted_unique("evidence_ids", self.evidence_ids)
        return self


class SignalAssessment(StrEnum):
    """What one rule found in the observable evidence."""

    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    MIXED = "mixed"  # both supporting and contradicting observations
    NEUTRAL = "neutral"  # observed, but neither supports nor contradicts
    NOT_OBSERVED = "not_observed"  # no evidence to judge


class RuleEvaluation(_Model):
    rule_id: Annotated[str, StringConstraints(pattern=r"^R[0-9]{1,2}$")]
    rule_name: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,63}$")]
    signal_group: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,63}$")]
    component_id: ServiceId
    assessment: SignalAssessment
    supporting_evidence_ids: EvidenceIds
    contradicting_evidence_ids: EvidenceIds
    detail: ShortText

    @property
    def matched(self) -> bool:
        return self.assessment is SignalAssessment.SUPPORTS

    @model_validator(mode="after")
    def _sorted(self) -> Self:
        _sorted_unique("supporting_evidence_ids", self.supporting_evidence_ids)
        _sorted_unique("contradicting_evidence_ids", self.contradicting_evidence_ids)
        return self


# --- Candidate analysis (S9.2) ----------------------------------------------------------------
#
# What the rules-guided AI investigator shows its model: candidate root causes
# from the deterministic rules, each with a compact bundle of evidence facts.
# Every fact is copied from one stored record (two for a metric change); no
# field holds free text from the monitored system except a log's error type,
# which is pattern-constrained, and a rule's detail, which the harness writes.
# Nothing here can hold a label: no scenario, role, expected outcome or
# fingerprint field.

CandidateId = Annotated[str, StringConstraints(pattern=r"^C[1-9][0-9]?$")]
SignalGroup = Literal[
    # redis_outage (R1-R6)
    "component_health",
    "caller_dependency_checks",
    "caller_error_logs",
    "caller_cache_metrics",
    "downstream_load",
    # S11 (ADR-019): families R7-R12, R13-R17, R18-R22 add these
    "component_metrics",
    "caller_symptoms",
    "component_errors",
    "component_error_logs",
    "dependency_health",
    "component_latency",
    "change_events",
]
FactStance = Literal["supports", "contradicts", "observed"]
MAX_SUPPORTING_FACTS = 24
MAX_CONTRADICTING_FACTS = 12
MAX_CANDIDATES = 8


class EvidenceFact(_Model):
    """One stored record, or a pair for a metric change, as the model sees it."""

    evidence_id: EvidenceId
    record_type: Literal["health_check", "log_event", "metric_snapshot"]
    service_id: ServiceId
    timestamp: UtcDatetime
    stance: FactStance
    signal_group: SignalGroup | None = None  # None: observed later, not from a rule
    check_type: HealthCheckType | None = None
    target_service_id: ServiceId | None = None
    status: HealthStatus | None = None
    level: LogLevel | None = None
    error_type: (
        Annotated[
            str, StringConstraints(max_length=ERROR_TYPE_MAX_LENGTH, pattern=ERROR_TYPE_PATTERN)
        ]
        | None
    ) = None
    dependency: ServiceId | None = None  # a log's dependency attribute, only if a known service
    metric_name: MetricName | None = None
    value: Annotated[float, Field(allow_inf_nan=False)] | None = None
    baseline_evidence_id: EvidenceId | None = None  # metric change: the earlier snapshot
    baseline_timestamp: UtcDatetime | None = None
    baseline_value: Annotated[float, Field(allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        health = self.record_type == "health_check"
        log = self.record_type == "log_event"
        metric = self.record_type == "metric_snapshot"
        if health != (self.check_type is not None and self.status is not None):
            raise ValueError("a health-check fact has exactly a check type and a status")
        if log != (self.level is not None):
            raise ValueError("a log fact has exactly a level")
        if metric != (self.metric_name is not None and self.value is not None):
            raise ValueError("a metric fact has exactly a metric name and a value")
        if not log and (self.error_type is not None or self.dependency is not None):
            raise ValueError("only a log fact has an error type or dependency")
        if not health and (self.check_type, self.status, self.target_service_id) != (
            None,
            None,
            None,
        ):
            raise ValueError("only a health-check fact has a check type, status or target")
        if not metric and (self.metric_name is not None or self.value is not None):
            raise ValueError("only a metric fact has a metric name or value")
        pair = (self.baseline_evidence_id, self.baseline_timestamp, self.baseline_value)
        if any(v is not None for v in pair) and (not metric or any(v is None for v in pair)):
            raise ValueError("a baseline is a complete earlier snapshot of a metric fact")
        if self.baseline_timestamp is not None and not self.baseline_timestamp < self.timestamp:
            raise ValueError("the baseline must be earlier")
        if (self.stance == "observed") != (self.signal_group is None):
            raise ValueError("rule facts have a signal group; later observations do not")
        return self

    def evidence_ids(self) -> tuple[str, ...]:
        return tuple(i for i in (self.baseline_evidence_id, self.evidence_id) if i is not None)


class RuleSummary(_Model):
    rule_id: Annotated[str, StringConstraints(pattern=r"^R[0-9]{1,2}$")]
    rule_name: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,63}$")]
    signal_group: SignalGroup
    assessment: SignalAssessment
    supporting_records: NonNegativeInt
    contradicting_records: NonNegativeInt
    detail: ShortText


class GroupAssessment(_Model):
    signal_group: SignalGroup
    assessment: SignalAssessment


class OmittedFacts(_Model):
    """Facts of one group and stance left out to bound the bundle; never silent."""

    signal_group: SignalGroup
    stance: Literal["supports", "contradicts"]
    shown: NonNegativeInt
    total: NonNegativeInt

    @model_validator(mode="after")
    def _really_omitted(self) -> Self:
        if self.total <= self.shown:
            raise ValueError("an omission note needs more records than were shown")
        return self


class CandidateBundle(_Model):
    """One candidate root cause and the evidence the rules found for and against it."""

    candidate_id: CandidateId
    root_cause: RootCause
    anchored: bool  # the family's anchor rule supports (R1; since S11 also R7, R13, R18)
    rules_decision: Literal["diagnosis", "abstention"]
    rules_abstention_reason: AbstentionReason | None
    rules_detail: ShortText
    group_assessments: tuple[GroupAssessment, ...]
    rules: tuple[RuleSummary, ...]
    supporting: Annotated[tuple[EvidenceFact, ...], Field(max_length=MAX_SUPPORTING_FACTS)]
    contradicting: Annotated[tuple[EvidenceFact, ...], Field(max_length=MAX_CONTRADICTING_FACTS)]
    omitted: tuple[OmittedFacts, ...]
    limitations: Annotated[tuple[ShortText, ...], Field(max_length=8)]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.rules_decision == "abstention") != (self.rules_abstention_reason is not None):
            raise ValueError("the rules abstain exactly when they give a reason")
        if any(f.stance != "supports" for f in self.supporting):
            raise ValueError("supporting facts must support")
        if any(f.stance != "contradicts" for f in self.contradicting):
            raise ValueError("contradicting facts must contradict")
        keys = [(f.baseline_evidence_id, f.evidence_id, f.metric_name) for f in self.facts()]
        if len(set(keys)) != len(keys):
            raise ValueError("a fact appears once per bundle")
        groups = [g.signal_group for g in self.group_assessments]
        if len(set(groups)) != len(groups):
            raise ValueError("one assessment per signal group")
        return self

    def facts(self) -> tuple[EvidenceFact, ...]:
        return (*self.supporting, *self.contradicting)

    def evidence_ids(self) -> tuple[str, ...]:
        return tuple(sorted({i for f in self.facts() for i in f.evidence_ids()}))


def competing_candidates(candidates: Sequence[CandidateBundle]) -> bool:
    """Whether the rules fail to single out one candidate.

    redis_outage (S9.2): more than one cache is anchored (its own checks
    repeatedly unhealthy). Other categories (S11, ADR-019): more than one
    candidate the rules *propose*; their anchors (a readiness, error-rate or
    latency rise) also fire on components that only suffer a fault, so an
    anchor alone is no tie, and the rules' arbitration decides.
    """

    redis = sum(
        c.anchored for c in candidates if c.root_cause.category is RootCauseCategory.REDIS_OUTAGE
    )
    others = sum(
        c.rules_decision == "diagnosis"
        for c in candidates
        if c.root_cause.category is not RootCauseCategory.REDIS_OUTAGE
    )
    return redis > 1 or others > 1


class CandidateAnalysis(_Model):
    """The deterministic stage of a rules-guided run: candidates and what it cost."""

    candidates: Annotated[tuple[CandidateBundle, ...], Field(max_length=MAX_CANDIDATES)]
    competing: bool  # the rules cannot single one out (``competing_candidates``)
    records_examined: NonNegativeInt  # distinct evidence IDs the analysis tools returned
    records_presented: NonNegativeInt  # distinct evidence IDs in the bundles
    analysis_ms: NonNegativeFloat | None = None
    bundle_ms: NonNegativeFloat | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [c.candidate_id for c in self.candidates]
        if ids != [f"C{i}" for i in range(1, len(ids) + 1)]:
            raise ValueError("candidates are numbered C1, C2, ... in order")
        if self.competing != competing_candidates(self.candidates):
            raise ValueError(
                "competing means more than one anchored redis_outage candidate, or more than "
                "one other candidate the rules propose"
            )
        if self.records_presented > self.records_examined:
            raise ValueError("only examined records can be presented")
        return self


class ReviewVerdict(StrEnum):
    AGREE = "agree"
    DISAGREE = "disagree"
    INSUFFICIENT = "insufficient"


class CandidateReview(_Model):
    """One parsed model review: the model's opinion, not a validated finding."""

    candidate_id: Annotated[str, StringConstraints(min_length=1, max_length=8)]
    verdict: ReviewVerdict
    next_step: Literal["request_evidence", "conclude"]
    recommendation: Literal["diagnosis", "abstention"]
    relevant_evidence_ids: EvidenceIds
    contradicting_evidence_ids: EvidenceIds
    missing_signal_groups: tuple[SignalGroup, ...]
    requested_tool: Annotated[str, StringConstraints(max_length=100)] | None = None
    claim_count: NonNegativeInt
    reasoning: ShortText  # model-generated, not verified
    problems: tuple[ShortText, ...]  # why the harness refused it; empty: accepted

    @property
    def accepted(self) -> bool:
        return not self.problems


class ModelTurnPhase(StrEnum):
    """Which model call a turn was (AI_INVESTIGATOR.md §3.1)."""

    AGENT_STEP = "agent_step"  # choose the next tool call, or conclude
    DIAGNOSIS = "diagnosis"  # the structured final answer
    FORMAT_RETRY = "format_retry"  # §3.3: re-emit an unparseable final answer
    REVIEW = "review"  # S9.2: review the candidates, request evidence, or conclude


class ModelTurn(_Model):
    """One call to the model and what the harness made of its output.

    ``hypothesis`` and ``action`` are the model's own words, unvalidated.
    """

    index: NonNegativeInt
    phase: ModelTurnPhase
    parsed: bool
    hypothesis: ShortText | None = None
    action: ShortText
    trace_step_index: NonNegativeInt | None = None  # the tool step this turn requested
    output_excerpt: Annotated[str, StringConstraints(max_length=1000)]
    error: ShortText | None = None
    prompt_tokens: NonNegativeInt | None = None
    completion_tokens: NonNegativeInt | None = None
    duration_ms: NonNegativeFloat | None = None


ModelName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9:._/-]{0,127}$")]


class InvestigatorSettings(_Model):
    """Non-sensitive configuration of a model-based run: no URLs, keys or paths."""

    model_runtime: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,31}$")]
    model_name: ModelName
    model_digest: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12,64}$")] | None
    temperature: NonNegativeFloat
    sampling_seed: int | None
    context_tokens: Annotated[int, Field(ge=512)]
    max_output_tokens: Annotated[int, Field(ge=16)]
    request_timeout_s: Annotated[float, Field(gt=0)]
    max_iterations: Annotated[int, Field(ge=1)]
    max_tool_calls: Annotated[int, Field(ge=1)]
    max_format_retries: NonNegativeInt
    max_wall_clock_s: Annotated[float, Field(gt=0)]
    max_observation_chars: Annotated[int, Field(ge=500)]
    max_evidence_requests: NonNegativeInt | None = None  # S9.2, rules-guided runs


class InvestigationTrace(_Model):
    investigation_id: InvestigationId
    incident_id: IncidentId
    investigator: InvestigatorName
    steps: tuple[TraceStep, ...]
    rule_evaluations: tuple[RuleEvaluation, ...]
    proposed_diagnosis: ProposedDiagnosis | None
    validation: ValidationReport | None
    final_outcome: InvestigationOutcome
    model_turns: tuple[ModelTurn, ...] = ()
    settings: InvestigatorSettings | None = None
    claim_construction: ClaimConstructionReport | None = None  # S9.1
    # S9.2 (rules-guided AI only). Left out of the serialised trace when unused, so
    # records of the other investigators keep their exact bytes.
    candidate_analysis: CandidateAnalysis | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    reviews: tuple[CandidateReview, ...] = Field(default=(), exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if [step.index for step in self.steps] != list(range(len(self.steps))):
            raise ValueError("trace steps must be numbered 0, 1, 2, ... in order")
        if [turn.index for turn in self.model_turns] != list(range(len(self.model_turns))):
            raise ValueError("model turns must be numbered 0, 1, 2, ... in order")
        if self.model_turns and self.settings is None:
            raise ValueError("model turns need the settings of the model that produced them")
        if any(
            t.trace_step_index is not None and t.trace_step_index >= len(self.steps)
            for t in self.model_turns
        ):
            raise ValueError("a model turn can only refer to a recorded trace step")
        if (self.proposed_diagnosis is None) != (self.validation is None):
            raise ValueError("a proposed diagnosis is validated exactly once")
        construction = self.claim_construction
        if construction is not None:
            if not construction.accepted and self.proposed_diagnosis is not None:
                raise ValueError("claims are built only when every proposal was accepted")
            if construction.accepted and (
                self.proposed_diagnosis is None
                or self.proposed_diagnosis.root_cause != construction.root_cause
                or len(self.proposed_diagnosis.claims) != len(construction.proposals)
            ):
                raise ValueError(
                    "an accepted construction is the proposed diagnosis, claim by claim"
                )
        return self


# --- Result ----------------------------------------------------------------------------------


class ConfidenceBasis(_Model):
    """The observable quantities a confidence score is computed from.

    ``score = supported / (groups_total + 1)
              * valid_claims / unique_claims
              * supported / (supported + contradicting)``
    """

    signal_groups_total: Annotated[int, Field(ge=1)]
    supported_groups: NonNegativeInt
    contradicting_groups: NonNegativeInt
    unique_claims: NonNegativeInt
    valid_claims: NonNegativeInt


class InvestigationResult(_Model):
    investigation_id: InvestigationId
    incident_id: IncidentId
    investigator: InvestigatorName
    outcome: InvestigationOutcome
    root_cause: RootCause | None
    abstention_reason: AbstentionReason | None
    failure_reason: FailureReason | None
    supporting_evidence_ids: EvidenceIds
    contradicting_evidence_ids: EvidenceIds
    confidence: Annotated[float, Field(ge=0.0, le=1.0)] | None
    confidence_basis: ConfidenceBasis | None
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=MAX_EXPLANATION_LENGTH)]

    @model_validator(mode="after")
    def _outcome_invariants(self) -> Self:
        diagnosed = self.outcome is InvestigationOutcome.DIAGNOSED
        abstained = self.outcome is InvestigationOutcome.ABSTAINED
        failed = self.outcome is InvestigationOutcome.FAILED

        if diagnosed != (self.root_cause is not None):
            raise ValueError("root_cause is present iff the outcome is diagnosed")
        if abstained != (self.abstention_reason is not None):
            raise ValueError("abstention_reason is present iff the outcome is abstained")
        if failed != (self.failure_reason is not None):
            raise ValueError("failure_reason is present iff the outcome is failed")
        if diagnosed != (self.confidence is not None) or diagnosed != (
            self.confidence_basis is not None
        ):
            raise ValueError("confidence and its basis are present iff the outcome is diagnosed")
        _sorted_unique("supporting_evidence_ids", self.supporting_evidence_ids)
        _sorted_unique("contradicting_evidence_ids", self.contradicting_evidence_ids)
        return self


class InvestigationRecord(_Model):
    """A result and the trace of the run that produced it."""

    result: InvestigationResult
    trace: InvestigationTrace

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        result, trace = self.result, self.trace

        if (result.investigation_id, result.incident_id, result.investigator) != (
            trace.investigation_id,
            trace.incident_id,
            trace.investigator,
        ):
            raise ValueError("result and trace must describe the same investigation")
        if trace.final_outcome is not result.outcome:
            raise ValueError("trace.final_outcome must equal result.outcome")

        if result.failure_reason is FailureReason.VALIDATION_REJECTED:
            # §5.9 / R2: every rejected diagnosis stays auditable: either the
            # validator rejected the proposal, or (S9.1) the claim constructor
            # rejected the model's grounded proposal before any claim existed.
            validator_rejected = (
                trace.proposed_diagnosis is not None
                and trace.validation is not None
                and trace.validation.verdict is ValidationVerdict.REJECTED
            )
            construction_rejected = (
                trace.claim_construction is not None and not trace.claim_construction.accepted
            )
            if not (validator_rejected or construction_rejected):
                raise ValueError(
                    "validation_rejected requires the proposal and a rejected validation, "
                    "or a rejected claim construction"
                )

        if result.outcome is InvestigationOutcome.DIAGNOSED:
            if (
                trace.proposed_diagnosis is None
                or trace.validation is None
                or trace.validation.verdict is not ValidationVerdict.ACCEPTED
                or trace.proposed_diagnosis.root_cause != result.root_cause
            ):
                raise ValueError("a diagnosis must be the accepted proposal")
            if not set(result.supporting_evidence_ids) <= set(trace.validation.valid_evidence_ids):
                raise ValueError("supporting evidence must have passed validation")

        return self
