"""Request and response contracts of the HTTP API (``/api/v1``).

These are the API's own models. Domain objects are mapped onto them in
``views``; none is returned directly. Every model forbids extra fields, and
none has a field for a scenario, seed, ground truth, expected outcome,
evidence role, store fingerprint, URL or file path.

Diagnosis safety: ``InvestigationView.diagnosis`` is filled only from
``InvestigationResult.root_cause``, which the domain allows only for the
outcome ``diagnosed``, i.e. a proposal the deterministic validator accepted.
A model's unvalidated hypothesis appears only in the trace, labelled as such.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

INCIDENT_ID_PATTERN = r"^INC-[0-9A-F]{6}$"
RUN_ID_PATTERN = r"^RUN-[0-9A-F]{16}$"

Strategy = Literal["rules", "ai"]
RunStatus = Literal["running", "completed", "error"]
Outcome = Literal["diagnosed", "abstained", "failed"]
# What the dashboard shows: the outcome, with "model unavailable" and run
# errors told apart from an investigation that ran and failed.
Verdict = Literal["running", "diagnosed", "abstained", "failed", "model_unavailable", "error"]


class ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- errors ---------------------------------------------------------------------------------


class FieldProblem(ApiModel):
    location: str
    message: str


class ErrorBody(ApiModel):
    code: str
    message: str
    fields: list[FieldProblem] = []


class ErrorResponse(ApiModel):
    error: ErrorBody


# --- health ---------------------------------------------------------------------------------


class ModelHealth(ApiModel):
    runtime: Literal["ollama", "test_double"]
    name: str
    available: bool
    detail: str


class HealthResponse(ApiModel):
    status: Literal["ok", "degraded"]
    version: str
    incidents_loaded: int
    database: Literal["ok", "unavailable"]
    model: ModelHealth


# --- incidents ------------------------------------------------------------------------------


class StrategyInfo(ApiModel):
    id: Strategy
    investigator: str
    label: str
    description: str
    requires_model: bool


class RunBrief(ApiModel):
    run_id: str
    strategy: Strategy
    status: RunStatus
    verdict: Verdict
    started_at: datetime
    completed_at: datetime | None


class IncidentSummary(ApiModel):
    incident_id: str
    title: str
    severity: Literal["sev1", "sev2", "sev3", "sev4"]
    status: str
    reported_service_id: str
    detected_at: datetime
    window_start: datetime
    window_end: datetime
    available_strategies: list[Strategy]
    latest_run: RunBrief | None


class IncidentList(ApiModel):
    incidents: list[IncidentSummary]
    strategies: list[StrategyInfo]


class EvidenceCounts(ApiModel):
    metric_snapshots: int
    log_events: int
    health_checks: int
    total: int


class ServiceEvidence(ApiModel):
    service_id: str
    display_name: str
    kind: str
    metric_snapshots: int
    log_events: int
    health_checks: int


class LogLevelCount(ApiModel):
    level: str
    count: int


class EvidenceSummary(ApiModel):
    counts: EvidenceCounts
    by_service: list[ServiceEvidence]
    log_levels: list[LogLevelCount]
    first_observed_at: datetime | None
    last_observed_at: datetime | None


class TopologyService(ApiModel):
    service_id: str
    display_name: str
    kind: str


class TopologyEdge(ApiModel):
    source_id: str
    target_id: str
    kind: str
    criticality: str


class Topology(ApiModel):
    services: list[TopologyService]
    dependencies: list[TopologyEdge]


class IncidentDetail(ApiModel):
    incident: IncidentSummary
    evidence: EvidenceSummary
    topology: Topology
    recent_runs: list[RunBrief]
    strategies: list[StrategyInfo]


# --- investigations -------------------------------------------------------------------------


class InvestigationRequest(ApiModel):
    incident_id: Annotated[str, StringConstraints(pattern=INCIDENT_ID_PATTERN)]
    strategy: Strategy


class Diagnosis(ApiModel):
    """A root cause the deterministic evidence validator accepted."""

    category: str
    component_id: str


class ConfidenceBasisView(ApiModel):
    signal_groups_total: int
    supported_groups: int
    contradicting_groups: int
    unique_claims: int
    valid_claims: int


class Confidence(ApiModel):
    score: Annotated[float, Field(ge=0.0, le=1.0)]
    interpretation: str
    basis: ConfidenceBasisView


class RunError(ApiModel):
    code: str
    message: str


class ModelInfo(ApiModel):
    runtime: str
    name: str


class InvestigationView(ApiModel):
    run_id: str
    incident_id: str
    strategy: Strategy
    investigator: str | None
    investigation_id: str | None
    status: RunStatus
    verdict: Verdict
    started_at: datetime
    completed_at: datetime | None
    duration_ms: float | None
    outcome: Outcome | None
    diagnosis: Diagnosis | None
    confidence: Confidence | None
    explanation: str | None
    supporting_evidence_ids: list[str]
    contradicting_evidence_ids: list[str]
    abstention_reason: str | None
    failure_reason: str | None
    error: RunError | None
    model: ModelInfo | None
    trace_available: bool


class RunListItem(RunBrief):
    incident_id: str
    investigator: str | None
    outcome: Outcome | None


class RunList(ApiModel):
    runs: list[RunListItem]


# --- trace ----------------------------------------------------------------------------------

EventKind = Literal[
    "tool_call",
    "model_turn",
    "candidate_analysis",
    "rule_evaluation",
    "claim_construction",
    "proposed_diagnosis",
    "validation",
    "final_decision",
]


class TraceDetail(ApiModel):
    label: str
    value: str


class TraceEvent(ApiModel):
    sequence: int
    kind: EventKind
    actor: Literal["deterministic", "model"]
    title: str
    summary: str
    status: Literal["ok", "error", "accepted", "rejected", "info"]
    evidence_ids: list[str]
    evidence_count: int
    details: list[TraceDetail]


class GroupAssessmentView(ApiModel):
    signal_group: str
    assessment: str


class CandidateView(ApiModel):
    candidate_id: str
    category: str
    component_id: str
    anchored: bool
    rules_decision: str
    rules_abstention_reason: str | None
    rules_detail: str
    group_assessments: list[GroupAssessmentView]
    supporting_facts: int
    contradicting_facts: int


class ReviewView(ApiModel):
    """A parsed model review: the model's opinion, not a validated finding."""

    candidate_id: str
    verdict: str
    next_step: str
    recommendation: str
    requested_tool: str | None
    relevant_evidence_count: int
    contradicting_evidence_ids: list[str]
    missing_signal_groups: list[str]
    claim_count: int
    reasoning: str
    accepted_by_harness: bool
    problems: list[str]


class ModelSettingsView(ApiModel):
    runtime: str
    name: str
    temperature: float
    max_iterations: int
    max_tool_calls: int
    max_evidence_requests: int | None
    max_wall_clock_s: float


class TraceView(ApiModel):
    run_id: str
    investigation_id: str
    incident_id: str
    investigator: str
    final_outcome: Outcome
    ordering: str
    events: list[TraceEvent]
    candidates: list[CandidateView]
    reviews: list[ReviewView]
    model_settings: ModelSettingsView | None
    counts: dict[str, int]
