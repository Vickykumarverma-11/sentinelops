"""Mapping from catalog stores and stored runs to the API contracts in ``schemas``.

**Trace ordering.** A domain trace keeps tool steps and model turns in two
numbered lists; a model turn that requested a tool call names the step it
caused (``trace_step_index``). The graph runs every *unrequested* step (the
incident lookup, the rules analysis) before its first model call, so the
events are rebuilt in execution order like this, using only recorded links:

1. unrequested tool steps, before the next model turn;
2. each model turn, followed by the step it requested;
3. the rules-guided candidate analysis, right after the steps that built it;
4. rule evaluations (``rules-v1``), after the tool steps they were computed from;
5. claim construction, the proposed diagnosis, validation, the final decision.

No event is invented: each one is one recorded object. Model text
(hypotheses, review reasoning) is shown as the model's unverified words,
never as a finding. Raw model output excerpts are not exposed.

**Partial traces (S10.1).** A running run, or one that ended in an error,
may have a ``PartialTrace``: the steps, model turns, candidate analysis and
reviews recorded so far. It is shown with the same ordering, marked
``complete: false``, with no result events; an error run ends with one
``run_error`` event made from its recorded error code and message.
"""

from collections import Counter
from datetime import UTC, datetime

from sentinelops.api import schemas as s
from sentinelops.api.repository import PartialTrace, RunSummary, StoredRun
from sentinelops.domain.enums import LogLevel
from sentinelops.domain.investigation import (
    InvestigationOutcome,
    InvestigationTrace,
    ModelTurn,
    TraceStep,
    ValidationVerdict,
)
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

API_VERSION = "0.2.0"  # S10.1: asynchronous runs, polling, partial traces
POLL_AFTER_MS = {"rules": 500, "ai": 2000}
MAX_EVENT_EVIDENCE_IDS = 60

CONFIDENCE_INTERPRETATION = (
    "Evidence-coverage score from the validated claims: the share of independent "
    "signal groups that support the diagnosis, discounted for invalid claims and "
    "contradicting groups. It is not a calibrated probability that the diagnosis is correct."
)
ORDERING_NOTE = (
    "Execution order rebuilt from the recorded step and model-turn indexes: "
    "deterministic steps run before the first model call; each model-requested "
    "tool call follows the turn that requested it. Rule evaluations follow the "
    "tool calls they were computed from."
)


def strategies(model_name: str) -> list[s.StrategyInfo]:
    return [
        s.StrategyInfo(
            id="rules",
            investigator="rules-v1",
            label="Rules investigator",
            description="Deterministic rules over the six diagnostic tools, checked by the "
            "evidence validator. Assesses all four fault categories: a redis outage first, "
            "otherwise database, payment and latency candidates.",
            requires_model=False,
        ),
        s.StrategyInfo(
            id="ai",
            investigator="graph-v2",
            label="AI investigator",
            description=f"Local model ({model_name}) reviews rules-derived candidates; its "
            "claims are built from stored records and checked by the same validator.",
            requires_model=True,
        ),
    ]


# --- runs -----------------------------------------------------------------------------------


def verdict(summary: RunSummary) -> s.Verdict:
    if summary.status in ("queued", "running"):
        return summary.status  # type: ignore[return-value]
    if summary.status == "error":
        return "model_unavailable" if summary.error_code == "model_unavailable" else "error"
    if summary.outcome == "failed" and summary.outcome_reason == "model_unavailable":
        return "model_unavailable"  # lost mid-run: the same verdict as the detail view
    return summary.outcome  # type: ignore[return-value]


def run_brief(summary: RunSummary) -> s.RunBrief:
    return s.RunBrief(
        run_id=summary.run_id,
        strategy=summary.strategy,  # type: ignore[arg-type]
        status=summary.status,  # type: ignore[arg-type]
        verdict=verdict(summary),
        created_at=summary.created_at,
        started_at=summary.started_at,
        completed_at=summary.completed_at,
    )


def run_list_item(summary: RunSummary) -> s.RunListItem:
    return s.RunListItem(
        **run_brief(summary).model_dump(),
        incident_id=summary.incident_id,
        investigator=summary.investigator,
        outcome=summary.outcome,  # type: ignore[arg-type]
    )


def _ms(start: datetime, end: datetime) -> float:
    return round(max((end - start).total_seconds(), 0.0) * 1000, 1)


def investigation_view(stored: StoredRun, now: datetime | None = None) -> s.InvestigationView:
    summary, record = stored.summary, stored.record
    duration = (
        _ms(summary.started_at, summary.completed_at)
        if summary.completed_at and summary.started_at
        else None
    )
    if summary.terminal:
        elapsed = duration
    elif summary.started_at is not None:
        elapsed = _ms(summary.started_at, now or datetime.now(UTC))
    else:
        elapsed = None
    view: dict = {
        "run_id": summary.run_id,
        "incident_id": summary.incident_id,
        "strategy": summary.strategy,
        "investigator": summary.investigator,
        "investigation_id": summary.investigation_id,
        "status": summary.status,
        "verdict": verdict(summary),
        "terminal": summary.terminal,
        "created_at": summary.created_at,
        "started_at": summary.started_at,
        "completed_at": summary.completed_at,
        "updated_at": summary.updated_at,
        "duration_ms": duration,
        "elapsed_ms": elapsed,
        "poll_after_ms": None if summary.terminal else POLL_AFTER_MS[summary.strategy],
        "progress": s.RunProgress(
            tool_calls=summary.progress_tool_calls, model_turns=summary.progress_model_turns
        ),
        "outcome": None,
        "diagnosis": None,
        "confidence": None,
        "explanation": None,
        "supporting_evidence_ids": [],
        "contradicting_evidence_ids": [],
        "abstention_reason": None,
        "failure_reason": None,
        "error": s.RunError(code=summary.error_code, message=summary.error_message or "")
        if summary.error_code
        else None,
        "model": None,
        "trace_available": has_trace(stored),
        "trace_complete": record is not None,
    }
    if record is not None:
        result = record.result
        diagnosed = result.outcome is InvestigationOutcome.DIAGNOSED
        view |= {
            "outcome": result.outcome.value,
            # Only a validator-accepted root cause exists on a diagnosed result.
            "diagnosis": s.Diagnosis(
                category=result.root_cause.category.value,
                component_id=result.root_cause.component_id,
            )
            if diagnosed and result.root_cause is not None
            else None,
            "confidence": s.Confidence(
                score=result.confidence,
                interpretation=CONFIDENCE_INTERPRETATION,
                basis=s.ConfidenceBasisView(**result.confidence_basis.model_dump()),
            )
            if diagnosed and result.confidence is not None and result.confidence_basis
            else None,
            "explanation": result.explanation,
            "supporting_evidence_ids": list(result.supporting_evidence_ids),
            "contradicting_evidence_ids": list(result.contradicting_evidence_ids),
            "abstention_reason": result.abstention_reason.value
            if result.abstention_reason
            else None,
            "failure_reason": result.failure_reason.value if result.failure_reason else None,
            "model": s.ModelInfo(
                runtime=record.trace.settings.model_runtime, name=record.trace.settings.model_name
            )
            if record.trace.settings
            else None,
        }
    return s.InvestigationView(**view)


# --- incidents ------------------------------------------------------------------------------


def incident_summary(store: SealedEvidenceStore, latest: RunSummary | None) -> s.IncidentSummary:
    incident = store.incident
    return s.IncidentSummary(
        incident_id=incident.id,
        title=incident.title,
        severity=incident.severity.value,
        status=incident.status.value,
        reported_service_id=incident.reported_service_id,
        detected_at=incident.detected_at,
        window_start=incident.window_start,
        window_end=incident.window_end,
        available_strategies=["rules", "ai"],
        latest_run=run_brief(latest) if latest else None,
    )


def incident_detail(
    store: SealedEvidenceStore,
    topology: ServiceTopology,
    runs: list[RunSummary],
    model_name: str,
) -> s.IncidentDetail:
    per_service: dict[str, Counter] = {svc.id: Counter() for svc in topology.services}
    timestamps = []
    for kind, items in (
        ("metric_snapshots", store.metric_snapshots),
        ("log_events", store.log_events),
        ("health_checks", store.health_checks),
    ):
        for item in items:
            per_service.setdefault(item.service_id, Counter())[kind] += 1
            timestamps.append(item.timestamp)
    levels = Counter(event.level for event in store.log_events)
    counts = s.EvidenceCounts(
        metric_snapshots=len(store.metric_snapshots),
        log_events=len(store.log_events),
        health_checks=len(store.health_checks),
        total=len(store.evidence_ids),
    )
    services = {svc.id: svc for svc in topology.services}
    return s.IncidentDetail(
        incident=incident_summary(store, runs[0] if runs else None),
        evidence=s.EvidenceSummary(
            counts=counts,
            by_service=[
                s.ServiceEvidence(
                    service_id=service_id,
                    display_name=services[service_id].display_name,
                    kind=services[service_id].kind.value,
                    metric_snapshots=counter["metric_snapshots"],
                    log_events=counter["log_events"],
                    health_checks=counter["health_checks"],
                )
                for service_id, counter in sorted(per_service.items())
                if service_id in services
            ],
            log_levels=[s.LogLevelCount(level=lv.value, count=levels[lv]) for lv in LogLevel],
            first_observed_at=min(timestamps) if timestamps else None,
            last_observed_at=max(timestamps) if timestamps else None,
        ),
        topology=s.Topology(
            services=[
                s.TopologyService(
                    service_id=svc.id, display_name=svc.display_name, kind=svc.kind.value
                )
                for svc in sorted(topology.services, key=lambda x: x.id)
            ],
            dependencies=[
                s.TopologyEdge(
                    source_id=d.source_id,
                    target_id=d.target_id,
                    kind=d.kind.value,
                    criticality=d.criticality.value,
                )
                for d in topology.dependencies
            ],
        ),
        recent_runs=[run_brief(run) for run in runs],
        strategies=strategies(model_name),
    )


# --- trace ----------------------------------------------------------------------------------


class _Events:
    def __init__(self) -> None:
        self.items: list[s.TraceEvent] = []

    def add(self, kind, actor, title, summary, status, evidence_ids=(), details=()) -> None:
        ids = list(evidence_ids)
        self.items.append(
            s.TraceEvent(
                sequence=len(self.items) + 1,
                kind=kind,
                actor=actor,
                title=title,
                summary=summary,
                status=status,
                evidence_ids=ids[:MAX_EVENT_EVIDENCE_IDS],
                evidence_count=len(ids),
                details=[s.TraceDetail(label=k, value=str(v)) for k, v in details if v is not None],
            )
        )


def _tool_event(events: _Events, step: TraceStep, requested_by: int | None) -> None:
    events.add(
        "tool_call",
        "deterministic",
        f"Tool call: {step.tool_name}",
        step.output_summary,
        "error" if step.error else "ok",
        step.evidence_ids,
        [
            ("Step", step.index),
            ("Requested by", f"model turn {requested_by}" if requested_by is not None else None),
            ("Input", step.input_json[:400]),
            ("Error", step.error),
            ("Duration (ms)", step.duration_ms),
        ],
    )


def _turn_event(events: _Events, turn: ModelTurn) -> None:
    events.add(
        "model_turn",
        "model",
        f"Model {turn.phase.value.replace('_', ' ')}",
        turn.action,
        "ok" if turn.parsed and not turn.error else "error",
        (),
        [
            ("Turn", turn.index),
            ("Parsed by harness", "yes" if turn.parsed else "no"),
            ("Model hypothesis (unvalidated)", turn.hypothesis),
            ("Error", turn.error),
            ("Prompt tokens", turn.prompt_tokens),
            ("Completion tokens", turn.completion_tokens),
            ("Duration (ms)", turn.duration_ms),
        ],
    )


def _candidate_event(events: _Events, trace: InvestigationTrace) -> None:
    analysis = trace.candidate_analysis
    if analysis is None:
        return
    events.add(
        "candidate_analysis",
        "deterministic",
        f"Rules analysis: {len(analysis.candidates)} candidate(s)",
        f"{analysis.records_examined} records examined, {analysis.records_presented} "
        "presented to the model as record-derived facts",
        "info",
        sorted({i for c in analysis.candidates for i in c.evidence_ids()}),
        [
            (
                c.candidate_id,
                f"{c.root_cause.category.value} on {c.root_cause.component_id}; "
                f"rules decision: {c.rules_decision}",
            )
            for c in analysis.candidates
        ]
        + [("Competing anchored candidates", "yes" if analysis.competing else "no")],
    )


def _ordered_steps_and_turns(events: _Events, trace: InvestigationTrace) -> None:
    requested = {
        t.trace_step_index: t.index for t in trace.model_turns if t.trace_step_index is not None
    }
    steps = list(trace.steps)
    position = 0
    analysis_shown = False

    def flush_unrequested() -> None:
        nonlocal position
        while position < len(steps) and steps[position].index not in requested:
            _tool_event(events, steps[position], None)
            position += 1

    for turn in trace.model_turns:
        flush_unrequested()
        if not analysis_shown:
            _candidate_event(events, trace)
            analysis_shown = True
        _turn_event(events, turn)
        if turn.trace_step_index is not None:
            while position <= turn.trace_step_index and position < len(steps):
                _tool_event(events, steps[position], requested.get(steps[position].index))
                position += 1
    while position < len(steps):
        _tool_event(events, steps[position], requested.get(steps[position].index))
        position += 1
    if not analysis_shown:
        _candidate_event(events, trace)


def _candidate_views(analysis) -> list[s.CandidateView]:
    return [
        s.CandidateView(
            candidate_id=c.candidate_id,
            category=c.root_cause.category.value,
            component_id=c.root_cause.component_id,
            anchored=c.anchored,
            rules_decision=c.rules_decision,
            rules_abstention_reason=c.rules_abstention_reason.value
            if c.rules_abstention_reason
            else None,
            rules_detail=c.rules_detail,
            group_assessments=[
                s.GroupAssessmentView(signal_group=g.signal_group, assessment=g.assessment)
                for g in c.group_assessments
            ],
            supporting_facts=len(c.supporting),
            contradicting_facts=len(c.contradicting),
        )
        for c in (analysis.candidates if analysis else ())
    ]


def _review_views(reviews) -> list[s.ReviewView]:
    return [
        s.ReviewView(
            candidate_id=r.candidate_id,
            verdict=r.verdict.value,
            next_step=r.next_step,
            recommendation=r.recommendation,
            requested_tool=r.requested_tool,
            relevant_evidence_count=len(r.relevant_evidence_ids),
            contradicting_evidence_ids=list(r.contradicting_evidence_ids),
            missing_signal_groups=list(r.missing_signal_groups),
            claim_count=r.claim_count,
            reasoning=r.reasoning,
            accepted_by_harness=r.accepted,
            problems=list(r.problems),
        )
        for r in reviews
    ]


def _settings_view(settings) -> s.ModelSettingsView | None:
    if settings is None:
        return None
    return s.ModelSettingsView(
        runtime=settings.model_runtime,
        name=settings.model_name,
        temperature=settings.temperature,
        max_iterations=settings.max_iterations,
        max_tool_calls=settings.max_tool_calls,
        max_evidence_requests=settings.max_evidence_requests,
        max_wall_clock_s=settings.max_wall_clock_s,
    )


def has_trace(stored: StoredRun) -> bool:
    """A full trace, a partial one, or (unfinished runs) an empty one so far."""

    return stored.record is not None or stored.partial is not None or not stored.summary.terminal


def trace_view(stored: StoredRun) -> s.TraceView:
    if stored.record is None:
        return _partial_trace_view(stored)
    record = stored.record
    trace, result = record.trace, record.result
    events = _Events()
    _ordered_steps_and_turns(events, trace)

    for rule in trace.rule_evaluations:
        events.add(
            "rule_evaluation",
            "deterministic",
            f"Rule {rule.rule_id}: {rule.rule_name}",
            rule.detail,
            "info",
            sorted({*rule.supporting_evidence_ids, *rule.contradicting_evidence_ids}),
            [
                ("Component", rule.component_id),
                ("Signal group", rule.signal_group),
                ("Assessment", rule.assessment.value),
                ("Supporting records", len(rule.supporting_evidence_ids)),
                ("Contradicting records", len(rule.contradicting_evidence_ids)),
            ],
        )

    construction = trace.claim_construction
    if construction is not None:
        events.add(
            "claim_construction",
            "deterministic",
            "Claim construction from stored records",
            f"{len(construction.proposals)} claim proposal(s) for "
            f"{construction.root_cause.category.value} on {construction.root_cause.component_id}"
            + (": all built" if construction.accepted else ": refused"),
            "accepted" if construction.accepted else "rejected",
            sorted({i for p in construction.proposals for i in p.evidence_ids()}),
            [
                (f"Refused #{r.proposal_index} ({r.code.value})", r.message)
                for r in construction.rejections
            ],
        )

    proposal = trace.proposed_diagnosis
    if proposal is not None:
        events.add(
            "proposed_diagnosis",
            "model" if trace.settings is not None else "deterministic",
            "Proposed diagnosis (unvalidated)",
            f"{proposal.root_cause.category.value} on {proposal.root_cause.component_id} "
            f"with {len(proposal.claims)} claim(s); only the validator can accept it",
            "info",
            sorted(set(proposal.cited_evidence_ids())),
        )

    validation = trace.validation
    if validation is not None:
        accepted = validation.verdict is ValidationVerdict.ACCEPTED
        events.add(
            "validation",
            "deterministic",
            "Evidence validation",
            ("Accepted" if accepted else "Rejected")
            + f": {validation.coverage.valid_claims} valid, "
            f"{validation.coverage.rejected_claims} rejected claim(s), "
            f"{len(validation.contradictions)} contradiction(s)",
            "accepted" if accepted else "rejected",
            validation.valid_evidence_ids,
            [(f"Rejection: {r.code.value}", r.message) for r in validation.rejections[:20]]
            + [("Contradiction", c.message) for c in validation.contradictions[:10]]
            + [("Evidence types", ", ".join(validation.coverage.evidence_types) or "none")],
        )

    reason = result.abstention_reason or result.failure_reason
    events.add(
        "final_decision",
        "deterministic",
        f"Final outcome: {result.outcome.value}",
        result.explanation[:500],
        "accepted"
        if result.outcome is InvestigationOutcome.DIAGNOSED
        else "info"
        if result.outcome is InvestigationOutcome.ABSTAINED
        else "error",
        result.supporting_evidence_ids,
        [
            ("Reason", reason.value if reason else None),
            (
                "Diagnosis",
                f"{result.root_cause.category.value} on {result.root_cause.component_id}"
                if result.root_cause
                else None,
            ),
            ("Confidence", result.confidence),
        ],
    )

    return s.TraceView(
        run_id=stored.summary.run_id,
        run_status=stored.summary.status,  # type: ignore[arg-type]
        complete=True,
        investigation_id=trace.investigation_id,
        incident_id=trace.incident_id,
        investigator=trace.investigator,
        final_outcome=trace.final_outcome.value,
        ordering=ORDERING_NOTE,
        events=events.items,
        candidates=_candidate_views(trace.candidate_analysis),
        reviews=_review_views(trace.reviews),
        model_settings=_settings_view(trace.settings),
        counts={
            "tool_calls": len(trace.steps),
            "tool_errors": sum(1 for x in trace.steps if x.error),
            "model_turns": len(trace.model_turns),
            "rule_evaluations": len(trace.rule_evaluations),
            "reviews": len(trace.reviews),
        },
    )


def _partial_trace_view(stored: StoredRun) -> s.TraceView:
    summary = stored.summary
    partial = stored.partial or PartialTrace(
        investigation_id=summary.investigation_id or "INV-000000000000",
        steps=(),
        model_turns=(),
        candidate_analysis=None,
        reviews=(),
        settings=None,
    )
    if summary.terminal and stored.partial is None:
        raise ValueError("this run ended without recording a trace")
    events = _Events()
    _ordered_steps_and_turns(events, partial)
    if summary.status == "error":
        events.add(
            "run_error",
            "deterministic",
            f"Run stopped: {(summary.error_code or 'error').replace('_', ' ')}",
            summary.error_message or "",
            "error",
            (),
            [("Recorded at", summary.completed_at.isoformat() if summary.completed_at else None)],
        )
    return s.TraceView(
        run_id=summary.run_id,
        run_status=summary.status,  # type: ignore[arg-type]
        complete=False,
        investigation_id=stored.partial.investigation_id if stored.partial else None,
        incident_id=summary.incident_id,
        investigator=summary.investigator,
        final_outcome=None,
        ordering=ORDERING_NOTE,
        events=events.items,
        candidates=_candidate_views(partial.candidate_analysis),
        reviews=_review_views(partial.reviews),
        model_settings=_settings_view(partial.settings),
        counts={
            "tool_calls": len(partial.steps),
            "tool_errors": sum(1 for x in partial.steps if x.error),
            "model_turns": len(partial.model_turns),
            "rule_evaluations": 0,
            "reviews": len(partial.reviews),
        },
    )
