"""Deterministic rules-based investigator ``rules-v1`` (DOMAIN_MODEL.md §2: "Rules engine").

The baseline the LLM investigator is compared with: same tools, same
validator, same result and trace contracts (ADR-012). It is not an AI
investigator. Until S11 it assessed ``redis_outage`` only; since S11
(ADR-019) it also assesses the other three categories, **only when no cache
anchors**, so every redis record is unchanged (steps 2-7 below). Otherwise:

8. ``fault_evaluation.evaluate_fault_candidates``: rules R7-R12
   (``database_connection_exhaustion``), R13-R17 (``payment_service_failure``)
   and R18-R22 (``application_latency_regression``) on every eligible component.
9. ``fault_evaluation.arbitrate``: exactly one candidate the rules propose is
   validated and concluded like a redis proposal; several →
   ``abstained / contradictory_evidence``; none → ``abstained`` (contradictory
   if an anchored candidate was contradicted, else insufficient).

**Flow** (every tool call is a real call, recorded as a ``TraceStep``):

1. ``get_incident_details``.
2. For each cache service in the topology (sorted by ID):
   ``get_service_health`` on the cache → R1. If R1 does not support, the
   candidate stops here.
3. ``inspect_dependencies`` on the cache → its callers (direct dependents).
4. Per caller: ``get_service_health`` → R2; ``analyse_error_patterns`` and,
   for each error type attributed to the cache, ``query_service_logs`` → R3;
   ``get_service_metrics`` (hit ratio, fallback) → R4, R5.
5. Per database a caller depends on: ``get_service_metrics`` → R6.
6. ``rules.decide`` on the group assessments. Several anchored caches →
   ``abstained / contradictory_evidence``; none → ``insufficient_evidence``.
7. A proposal (root cause + the supporting rules' claims) goes to
   ``validate_diagnosis``. Accepted → ``diagnosed`` with
   ``rules.confidence``; rejected → ``failed / validation_rejected`` (R2).

A ``DiagnosticError`` from a tool ends the run as ``failed / tool_error``
(AI_INVESTIGATOR.md §3.3). Inputs are type-checked first (T8); the incident
must be the store's.
"""

import hashlib
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from sentinelops.diagnostics import rules
from sentinelops.diagnostics.context import require_store, require_store_and_topology
from sentinelops.diagnostics.dependencies import DependencyInspectionRequest, inspect_dependencies
from sentinelops.diagnostics.error_patterns import ErrorPatternRequest, analyse_error_patterns
from sentinelops.diagnostics.errors import DiagnosticError
from sentinelops.diagnostics.fault_evaluation import (
    FaultCandidate,
    arbitrate,
    evaluate_fault_candidates,
)
from sentinelops.diagnostics.health import (
    MAX_OBSERVATIONS_LIMIT,
    ServiceHealthRequest,
    get_service_health,
)
from sentinelops.diagnostics.incident import IncidentDetailsRequest, get_incident_details
from sentinelops.diagnostics.logs import MAX_PAGE_SIZE, LogQueryRequest, query_service_logs
from sentinelops.diagnostics.metrics import (
    MAX_POINTS_LIMIT,
    ServiceMetricsRequest,
    get_service_metrics,
)
from sentinelops.diagnostics.models import DiagnosticRequest
from sentinelops.diagnostics.validator import validate_diagnosis
from sentinelops.domain.claims import ProposedDiagnosis
from sentinelops.domain.enums import DependencyKind, LogLevel, ServiceKind
from sentinelops.domain.investigation import (
    AbstentionReason,
    ConfidenceBasis,
    FailureReason,
    InvestigationOutcome,
    InvestigationRecord,
    InvestigationResult,
    InvestigationTrace,
    RuleEvaluation,
    TraceStep,
    ValidationReport,
    ValidationVerdict,
)
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

INVESTIGATOR = "rules-v1"


class RulesInvestigationRequest(DiagnosticRequest):
    """Only the incident: the investigator chooses its own tool calls."""


def investigation_id(incident_id: str) -> str:
    """Deterministic: one ID per incident and investigator version."""

    digest = hashlib.sha256(f"{incident_id}:{INVESTIGATOR}".encode()).hexdigest()
    return f"INV-{digest[:12].upper()}"


def investigate_incident(
    request: RulesInvestigationRequest,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> InvestigationRecord:
    """Investigate the store's incident with ``rules-v1``; see the module docstring.

    Raises ``TypeError`` for a non-allow-listed argument type,
    ``IncidentMismatchError`` for another incident and
    ``TopologyMismatchError`` if the topology does not cover the store.
    Everything else ends in an ``InvestigationRecord``.
    """

    require_store(request, RulesInvestigationRequest, store)
    require_store_and_topology(store, topology)
    return _Run(store, topology).investigate()


class _ToolFailed(Exception):
    pass


class _Run:
    def __init__(self, store: SealedEvidenceStore, topology: ServiceTopology) -> None:
        self.store = store
        self.topology = topology
        self.incident_id = store.incident.id
        self.id = investigation_id(self.incident_id)
        self.steps: list[TraceStep] = []
        self.evaluations: list[RuleEvaluation] = []

    # --- tool calls ---------------------------------------------------------------------

    def call(self, name: str, tool: Callable[..., BaseModel], request: BaseModel) -> Any:
        kwargs: dict[str, object] = {"store": self.store}
        if tool is not get_incident_details:
            kwargs["topology"] = self.topology
        index = len(self.steps)
        input_json = request.model_dump_json()

        try:
            report = tool(request, **kwargs)
        except DiagnosticError as error:
            self.steps.append(
                TraceStep(
                    index=index,
                    tool_name=name,
                    input_json=input_json,
                    output_summary="no output: the tool raised",
                    evidence_ids=(),
                    error=f"{type(error).__name__}: {error}"[:500],
                )
            )
            raise _ToolFailed from error

        ids = tuple(sorted(set(_evidence_ids(report.model_dump()))))
        self.steps.append(
            TraceStep(
                index=index,
                tool_name=name,
                input_json=input_json,
                output_summary=f"{type(report).__name__} citing {len(ids)} evidence items",
                evidence_ids=ids,
            )
        )
        return report

    def ids(self, **fields: object) -> dict[str, object]:
        return {"incident_id": self.incident_id, **fields}

    # --- the investigation ----------------------------------------------------------------

    def investigate(self) -> InvestigationRecord:
        try:
            return self._investigate()
        except _ToolFailed:
            return self._record(
                outcome=InvestigationOutcome.FAILED,
                failure_reason=FailureReason.TOOL_ERROR,
                explanation=f"{INVESTIGATOR} stopped: a diagnostic tool raised an error "
                f"(step {len(self.steps) - 1}).",
            )

    def _investigate(self) -> InvestigationRecord:
        self.call(
            "get_incident_details",
            get_incident_details,
            IncidentDetailsRequest(incident_id=self.incident_id),
        )

        caches = sorted(s.id for s in self.topology.services if s.kind is ServiceKind.CACHE)
        anchored: list[tuple[str, list[rules.RuleFinding], dict]] = []

        for cache in caches:
            findings = self._evaluate_cache(cache)
            for finding in findings:
                self.evaluations.append(finding.evaluation(cache))
            if findings[0].assessment is rules.S.SUPPORTS:
                anchored.append((cache, findings, rules.group_assessments(findings)))

        if not anchored:
            return self._assess_other_categories(len(caches))

        if len(anchored) > 1:
            names = [cache for cache, _, _ in anchored]
            return self._abstain(
                AbstentionReason.CONTRADICTORY_EVIDENCE,
                f"{INVESTIGATOR} abstained: several caches were observed unhealthy {names}; "
                "the evidence does not single out one component.",
                self._supporting_ids(None),
                self._contradicting_ids(None),
            )

        cache, findings, groups = anchored[0]
        decision = rules.decide(groups)
        summary = _group_summary(groups)

        if not decision.propose:
            return self._abstain(
                decision.abstention_reason,
                f"{INVESTIGATOR} abstained on {cache}: {decision.detail}. {summary}",
                self._supporting_ids(cache),
                self._contradicting_ids(cache),
            )

        proposal = ProposedDiagnosis(
            root_cause=RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id=cache),
            claims=tuple(
                claim
                for f in findings
                if f.assessment is rules.S.SUPPORTS and groups[f.signal_group] is rules.S.SUPPORTS
                for claim in f.claims
            ),
        )
        return self._conclude(proposal, decision, summary)

    def _evaluate_cache(self, cache: str) -> list[rules.RuleFinding]:
        return evaluate_cache(cache, self.incident_id, self.topology, self.call)

    def _assess_other_categories(self, cache_count: int) -> InvestigationRecord:
        """Steps 8-9 of the module docstring (S11)."""

        candidates = evaluate_fault_candidates(self.incident_id, self.topology, self.call)
        for candidate in candidates:
            for finding in candidate.findings:
                self.evaluations.append(finding.evaluation(candidate.root_cause.component_id))
        chosen, why = arbitrate(candidates)
        anchored = [c for c in candidates if c.anchored]

        if chosen is None:
            if not anchored:
                return self._abstain(
                    AbstentionReason.INSUFFICIENT_EVIDENCE,
                    f"{INVESTIGATOR} abstained: no cache service was repeatedly observed "
                    f"unhealthy ({cache_count} checked), and none of the {len(candidates)} "
                    "database, payment and latency candidates was anchored by its own "
                    "signal.",
                    (),
                    self._contradicting_ids(None),
                )
            decisions = [c.decision() for c in anchored]
            contradictory = sum(d.propose for d in decisions) > 1 or any(
                d.abstention_reason is AbstentionReason.CONTRADICTORY_EVIDENCE for d in decisions
            )
            details = "; ".join(
                f"{_label(c)}: {d.detail}" for c, d in zip(anchored, decisions, strict=True)
            )
            return self._abstain(
                AbstentionReason.CONTRADICTORY_EVIDENCE
                if contradictory
                else AbstentionReason.INSUFFICIENT_EVIDENCE,
                f"{INVESTIGATOR} abstained: {why} ({len(anchored)} anchored). {details}",
                self._supporting_ids(None),
                self._contradicting_ids(None),
            )

        groups = chosen.assessments()
        proposal = ProposedDiagnosis(
            root_cause=chosen.root_cause,
            claims=tuple(
                claim
                for f in chosen.findings
                if f.assessment is rules.S.SUPPORTS and groups[f.signal_group] is rules.S.SUPPORTS
                for claim in f.claims
            ),
        )
        return self._conclude(
            proposal,
            chosen.decision(),
            _group_summary(groups),
            groups_total=len(chosen.groups),
            rule_ids=frozenset(f.rule_id for f in chosen.findings),
        )

    # --- conclusions ---------------------------------------------------------------------

    def _conclude(
        self,
        proposal: ProposedDiagnosis,
        decision: rules.Decision,
        summary: str,
        *,
        groups_total: int = len(rules.SIGNAL_GROUPS),
        rule_ids: frozenset[str] | None = None,
    ) -> InvestigationRecord:
        report = validate_diagnosis(proposal, store=self.store, topology=self.topology)
        cache = proposal.root_cause.component_id
        category = proposal.root_cause.category.value
        contradicting = tuple(
            sorted(set(self._contradicting_ids(cache, rule_ids)) | _report_contradictions(report))
        )

        if report.verdict is ValidationVerdict.REJECTED:
            codes = sorted({r.code.value for r in report.rejections})
            return self._record(
                outcome=InvestigationOutcome.FAILED,
                failure_reason=FailureReason.VALIDATION_REJECTED,
                contradicting=contradicting,
                explanation=f"{INVESTIGATOR} proposed {category} on {cache}, and the evidence "
                f"validator rejected it ({len(report.rejections)} rejections: {codes}).",
                proposal=proposal,
                validation=report,
            )

        basis = ConfidenceBasis(
            signal_groups_total=groups_total,
            supported_groups=decision.supported,
            contradicting_groups=decision.contradicting,
            unique_claims=report.coverage.unique_claims,
            valid_claims=report.coverage.valid_claims,
        )
        score = rules.confidence(basis)
        return self._record(
            outcome=InvestigationOutcome.DIAGNOSED,
            root_cause=proposal.root_cause,
            supporting=report.valid_evidence_ids,
            contradicting=contradicting,
            confidence=score,
            basis=basis,
            explanation=(
                f"{INVESTIGATOR} diagnosed {category} on {cache} with confidence {score}. "
                f"{summary}. {report.coverage.valid_claims} claims over "
                f"{len(report.valid_evidence_ids)} evidence items passed validation. "
                "Each observation shows a symptom; the hypothesis rests on the independent "
                "signal groups agreeing, not on any single observation, and it is a "
                "correlation-based conclusion, not a proof."
            ),
            proposal=proposal,
            validation=report,
        )

    def _abstain(
        self,
        reason: AbstentionReason | None,
        explanation: str,
        supporting: tuple[str, ...],
        contradicting: tuple[str, ...],
    ) -> InvestigationRecord:
        return self._record(
            outcome=InvestigationOutcome.ABSTAINED,
            abstention_reason=reason,
            supporting=supporting,
            contradicting=contradicting,
            explanation=explanation,
        )

    def _supporting_ids(self, cache: str | None) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    i
                    for e in self.evaluations
                    if cache in (None, e.component_id) and e.matched
                    for i in e.supporting_evidence_ids
                }
            )
        )

    def _contradicting_ids(
        self, cache: str | None, rule_ids: frozenset[str] | None = None
    ) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    i
                    for e in self.evaluations
                    if cache in (None, e.component_id)
                    and (rule_ids is None or e.rule_id in rule_ids)
                    for i in e.contradicting_evidence_ids
                }
            )
        )

    def _record(
        self,
        *,
        outcome: InvestigationOutcome,
        explanation: str,
        root_cause: RootCause | None = None,
        abstention_reason: AbstentionReason | None = None,
        failure_reason: FailureReason | None = None,
        supporting: tuple[str, ...] = (),
        contradicting: tuple[str, ...] = (),
        confidence: float | None = None,
        basis: ConfidenceBasis | None = None,
        proposal: ProposedDiagnosis | None = None,
        validation: ValidationReport | None = None,
    ) -> InvestigationRecord:
        common = {
            "investigation_id": self.id,
            "incident_id": self.incident_id,
            "investigator": INVESTIGATOR,
        }
        return InvestigationRecord(
            result=InvestigationResult(
                **common,
                outcome=outcome,
                root_cause=root_cause,
                abstention_reason=abstention_reason,
                failure_reason=failure_reason,
                supporting_evidence_ids=supporting,
                contradicting_evidence_ids=contradicting,
                confidence=confidence,
                confidence_basis=basis,
                explanation=explanation[:2000],
            ),
            trace=InvestigationTrace(
                **common,
                steps=tuple(self.steps),
                rule_evaluations=tuple(self.evaluations),
                proposed_diagnosis=proposal,
                validation=validation,
                final_outcome=outcome,
            ),
        )


ToolCall = Callable[[str, Callable[..., BaseModel], BaseModel], Any]


def evaluate_cache(
    cache: str, incident_id: str, topology: ServiceTopology, call: ToolCall
) -> list[rules.RuleFinding]:
    """Run R1-R6 for one cache through ``call(name, tool, request)``.

    Shared by ``rules-v1`` and the rules-guided AI investigator (S9.2), so both
    make the same tool calls in the same order. ``call`` executes and records
    the tool call; a ``DiagnosticError`` propagates through it. Returns
    ``[R1]`` when R1 does not support, else all six findings.
    """

    def ids(**fields: object) -> dict[str, object]:
        return {"incident_id": incident_id, **fields}

    health = call(
        "get_service_health",
        get_service_health,
        ServiceHealthRequest(**ids(service_id=cache, max_observations=MAX_OBSERVATIONS_LIMIT)),
    )
    r1, period = rules.cache_reported_unhealthy(health)
    if period is None:
        return [r1]

    edges = call(
        "inspect_dependencies",
        inspect_dependencies,
        DependencyInspectionRequest(**ids(service_id=cache)),
    )
    callers = [edge.source_service_id for edge in edges.dependents]

    caller_health, patterns, pages, caller_metrics = [], [], [], []
    for caller in callers:
        caller_health.append(
            call(
                "get_service_health",
                get_service_health,
                ServiceHealthRequest(
                    **ids(service_id=caller, max_observations=MAX_OBSERVATIONS_LIMIT)
                ),
            )
        )
        report = call(
            "analyse_error_patterns",
            analyse_error_patterns,
            ErrorPatternRequest(**ids(service_id=caller)),
        )
        patterns.append(report)
        for error_type in rules.attributed_error_types(cache, report):
            pages.append(
                call(
                    "query_service_logs",
                    query_service_logs,
                    LogQueryRequest(
                        **ids(
                            service_id=caller,
                            levels=(LogLevel.WARNING, LogLevel.ERROR, LogLevel.CRITICAL),
                            search_text=error_type,
                            limit=MAX_PAGE_SIZE,
                        )
                    ),
                )
            )
        caller_metrics.append(
            call(
                "get_service_metrics",
                get_service_metrics,
                ServiceMetricsRequest(
                    **ids(
                        service_id=caller,
                        metric_names=(
                            MetricName.CACHE_HIT_RATIO,
                            MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
                        ),
                        max_points=MAX_POINTS_LIMIT,
                    )
                ),
            )
        )

    databases = sorted(
        {
            edge.target_id
            for caller in callers
            for edge in topology.dependencies_of(caller)
            if edge.kind is DependencyKind.DATABASE
        }
    )
    database_metrics = [
        call(
            "get_service_metrics",
            get_service_metrics,
            ServiceMetricsRequest(
                **ids(
                    service_id=database,
                    metric_names=(MetricName.DB_QUERIES_PER_S,),
                    max_points=MAX_POINTS_LIMIT,
                )
            ),
        )
        for database in databases
    ]

    return [
        r1,
        rules.caller_dependency_unhealthy(cache, period, caller_health),
        rules.caller_cache_error_logs(cache, patterns, pages),
        rules.cache_hit_ratio_drop(caller_metrics, period),
        rules.cache_fallback_increase(caller_metrics, period),
        rules.database_load_increase(database_metrics, period),
    ]


def _evidence_ids(node: object) -> list[str]:
    """Values of fields named ``*evidence_id`` / ``*evidence_ids`` (never free text)."""

    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith("evidence_id") and isinstance(value, str):
                found.append(value)
            elif key.endswith("evidence_ids") and isinstance(value, list | tuple):
                found.extend(v for v in value if isinstance(v, str))
            else:
                found.extend(_evidence_ids(value))
    elif isinstance(node, list | tuple):
        for value in node:
            found.extend(_evidence_ids(value))
    return found


def _report_contradictions(report: ValidationReport) -> set[str]:
    return {i for c in report.contradictions for i in c.contradicting_evidence_ids}


def _label(candidate: FaultCandidate) -> str:
    return f"{candidate.root_cause.category.value} on {candidate.root_cause.component_id}"


def _group_summary(groups: dict[str, rules.SignalAssessment]) -> str:
    return "Signal groups: " + ", ".join(f"{name}={a.value}" for name, a in groups.items())
