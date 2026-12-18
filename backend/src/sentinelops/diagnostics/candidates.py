"""Candidate hypotheses and evidence bundles for the rules-guided AI investigator (S9.2).

Two deterministic steps, no model and no ground truth:

1. ``analyse(incident_id, topology, call)`` runs the ``rules-v1`` evaluation
   (``investigator.evaluate_cache``: the same tool calls, R1-R6) for every
   cache in the topology, through the caller's recording ``call``. Since S11
   (ADR-019), when no cache anchors, it also runs
   ``fault_evaluation.evaluate_fault_candidates`` (R7-R22) and adds every
   **anchored** database, payment or latency candidate; with an anchored
   cache the result is exactly as before.
2. ``build_bundles(analyses, store=..., topology=...)`` turns each cache's
   findings into a ``CandidateBundle``: the candidate root cause, the rules'
   own decision, one assessment per signal group, a summary per rule, and
   **facts**: each a copy of one stored record (two for a metric change),
   looked up in the store by the ID a rule cited. Nothing factual comes from
   a rule's text or from a model.

Bounds (explicit, never silent): at most ``PER_GROUP_SUPPORTING`` supporting
facts per signal group and ``MAX_SUPPORTING_FACTS`` in all; at most
``MAX_CONTRADICTING_FACTS`` contradicting facts. Whatever is left out is
counted in an ``OmittedFacts`` note per group and stance, and the bundle says
so in its limitations. Facts are kept in rule order (R1 first), which is
deterministic. Contradictions are never dropped without a note.

``observed_facts(ids, ...)`` builds the same kind of fact for records a
later tool call showed, so an evidence request updates what the model sees
in the same compact, record-derived form.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence

from sentinelops.diagnostics import rules
from sentinelops.diagnostics.fault_evaluation import FaultCandidate, evaluate_fault_candidates
from sentinelops.diagnostics.investigator import ToolCall, evaluate_cache
from sentinelops.domain.claims import (
    HealthObservationClaim,
    LogObservationClaim,
    MetricChangeClaim,
    MetricObservationClaim,
)
from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.investigation import (
    MAX_CONTRADICTING_FACTS,
    MAX_SUPPORTING_FACTS,
    AbstentionReason,
    CandidateBundle,
    EvidenceFact,
    GroupAssessment,
    OmittedFacts,
    RuleSummary,
    SignalAssessment,
)
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

PER_GROUP_SUPPORTING = 6
MAX_OBSERVED_FACTS = 24
# The metric a metric rule compares; its contradicting IDs come in (before, inside) pairs.
_RULE_METRIC = {
    "R4": MetricName.CACHE_HIT_RATIO,
    "R5": MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
    "R6": MetricName.DB_QUERIES_PER_S,
    # S11: metric rules of the R7-R22 families
    "R8": MetricName.DB_CONNECTION_UTILISATION,
    "R9": MetricName.DB_CONNECTION_WAIT_MS,
    "R12": MetricName.ERROR_RATE,
    "R13": MetricName.ERROR_RATE,
    "R18": MetricName.LATENCY_P99_MS,
    "R22": MetricName.ERROR_RATE,
}
SCOPE_NOTE = (
    "candidates cover redis_outage only (the rules' scope); other categories are not assessed"
)

FAULT_SCOPE_NOTE = (
    "no cache was anchored, so the rules also assessed database, payment and latency "
    "candidates; only anchored ones are listed"
)

Analysis = tuple[str, list[rules.RuleFinding]] | FaultCandidate


def analyse(incident_id: str, topology: ServiceTopology, call: ToolCall) -> list[Analysis]:
    """``evaluate_cache`` for each cache service, sorted by ID; then, only if no
    cache anchored, the anchored S11 candidates in evaluation order."""

    caches = sorted(s.id for s in topology.services if s.kind is ServiceKind.CACHE)
    analyses: list[Analysis] = [
        (cache, evaluate_cache(cache, incident_id, topology, call)) for cache in caches
    ]
    if any(findings[0].assessment is SignalAssessment.SUPPORTS for _, findings in analyses):
        return analyses
    faults = evaluate_fault_candidates(incident_id, topology, call)
    return [*analyses, *(c for c in faults if c.anchored)]


def build_bundles(
    analyses: Sequence[Analysis], *, store: SealedEvidenceStore, topology: ServiceTopology
) -> tuple[CandidateBundle, ...]:
    if type(store) is not SealedEvidenceStore or type(topology) is not ServiceTopology:
        raise TypeError("build_bundles needs a SealedEvidenceStore and a ServiceTopology")
    services = frozenset(s.id for s in topology.services)
    caches = [a for a in analyses if not isinstance(a, FaultCandidate)]
    faults = [a for a in analyses if isinstance(a, FaultCandidate)]
    anchored = sum(findings[0].assessment is SignalAssessment.SUPPORTS for _, findings in caches)
    # S11: among non-cache candidates a tie is several the rules *propose* (an
    # anchor alone is weak there); for caches it stays several anchored ones.
    competing = anchored > 1 or sum(c.decision().propose for c in faults) > 1
    return tuple(
        _fault_bundle(f"C{n}", item, store, services, competing=competing)
        if isinstance(item, FaultCandidate)
        else _bundle(f"C{n}", item[0], item[1], store, services, competing=competing)
        for n, item in enumerate(analyses, start=1)
    )


def observed_facts(
    ids: Iterable[str], *, store: SealedEvidenceStore, topology: ServiceTopology
) -> tuple[tuple[EvidenceFact, ...], int]:
    """Facts for newly observed records (sorted by ID), and how many were left out."""

    services = frozenset(s.id for s in topology.services)
    ordered = sorted(set(ids))
    shown = ordered[:MAX_OBSERVED_FACTS]
    facts = []
    for evidence_id in shown:
        record = store.get(evidence_id)
        if type(record) is MetricSnapshot:
            facts += [_metric_fact(record, name, "observed", None) for name in record.values][
                :1
            ]  # one representative metric; the tool result lists the rest
        else:
            facts.append(_fact(record, "observed", None, services))
    return tuple(facts), len(ordered) - len(shown)


# --- one bundle -------------------------------------------------------------------------------


def _bundle(candidate_id, cache, findings, store, services, *, competing) -> CandidateBundle:
    groups = rules.group_assessments(findings)
    r1 = findings[0]
    is_anchored = r1.assessment is SignalAssessment.SUPPORTS
    if not is_anchored:
        decision = rules.Decision(
            False, AbstentionReason.INSUFFICIENT_EVIDENCE, 0, 0, r1.detail or "R1 did not support"
        )
    else:
        decision = rules.decide(groups)

    supporting, contradicting = _collect(findings, store, services)
    shown_supporting, shown_contradicting, omitted = _bound(supporting, contradicting)
    limitations = [SCOPE_NOTE]
    if not is_anchored:
        limitations.append(
            "the component's own checks were not repeatedly unhealthy, so its callers, logs "
            "and metrics were not examined"
        )
    else:
        missing = [g for g, a in groups.items() if a is SignalAssessment.NOT_OBSERVED]
        if missing:
            limitations.append(f"signal groups without observations: {', '.join(missing)}")
        limitations.append(
            "metric rules compare with the last value before the fault period; normal bounds "
            "are not defined"
        )
    if omitted:
        limitations.append("some facts were left out to bound the bundle; see omitted")
    if competing:
        limitations.append(
            "more than one candidate's own checks were repeatedly unhealthy; the evidence does "
            "not single out one component"
        )

    return CandidateBundle(
        candidate_id=candidate_id,
        root_cause=RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id=cache),
        anchored=is_anchored,
        rules_decision="diagnosis" if decision.propose else "abstention",
        rules_abstention_reason=decision.abstention_reason,
        rules_detail=decision.detail[:500],
        group_assessments=tuple(
            GroupAssessment(signal_group=g, assessment=a) for g, a in groups.items()
        ),
        rules=tuple(_summary(f) for f in findings),
        supporting=shown_supporting,
        contradicting=shown_contradicting,
        omitted=omitted,
        limitations=tuple(limitations),
    )


def _fault_bundle(candidate_id, candidate: FaultCandidate, store, services, *, competing):
    """The S11 counterpart of ``_bundle`` for an anchored R7-R22 candidate."""

    groups = candidate.assessments()
    decision = candidate.decision()
    supporting, contradicting = _collect(candidate.findings, store, services)
    shown_supporting, shown_contradicting, omitted = _bound(
        supporting, contradicting, candidate.groups
    )
    limitations = [FAULT_SCOPE_NOTE]
    missing = [g for g, a in groups.items() if a is SignalAssessment.NOT_OBSERVED]
    if missing:
        limitations.append(f"signal groups without observations: {', '.join(missing)}")
    limitations.append(
        "the anchor compares with the first value in the window, other metric rules with the "
        "last value before the fault period; normal bounds are not defined"
    )
    if omitted:
        limitations.append("some facts were left out to bound the bundle; see omitted")
    if competing:
        limitations.append(
            "the rules corroborate more than one candidate; the evidence does not single out "
            "one component"
        )
    return CandidateBundle(
        candidate_id=candidate_id,
        root_cause=candidate.root_cause,
        anchored=candidate.anchored,
        rules_decision="diagnosis" if decision.propose else "abstention",
        rules_abstention_reason=decision.abstention_reason,
        rules_detail=decision.detail[:500],
        group_assessments=tuple(
            GroupAssessment(signal_group=g, assessment=a) for g, a in groups.items()
        ),
        rules=tuple(_summary(f) for f in candidate.findings),
        supporting=shown_supporting,
        contradicting=shown_contradicting,
        omitted=omitted,
        limitations=tuple(limitations),
    )


def _collect(findings, store, services):
    """Supporting and contradicting facts per signal group, in rule order."""

    supporting: dict[str, list[EvidenceFact]] = defaultdict(list)
    contradicting: dict[str, list[EvidenceFact]] = defaultdict(list)
    seen: set[tuple] = set()

    def add(target, group, fact):
        key = (fact.baseline_evidence_id, fact.evidence_id, fact.metric_name)
        if key not in seen:
            seen.add(key)
            target[group].append(fact)

    # Contradictions have their own bound, so supporting facts can never displace them.
    for finding in findings:
        group = finding.signal_group
        metric = _RULE_METRIC.get(finding.rule_id)
        ids = list(finding.contradicting_ids)
        if metric is not None:
            for baseline_id, later_id in zip(ids[0::2], ids[1::2], strict=True):
                add(
                    contradicting,
                    group,
                    _change_fact(
                        store.get(baseline_id), store.get(later_id), metric, "contradicts", group
                    ),
                )
        else:
            for evidence_id in ids:
                add(
                    contradicting,
                    group,
                    _fact(store.get(evidence_id), "contradicts", group, services),
                )
    for finding in findings:
        if finding.assessment not in (SignalAssessment.SUPPORTS, SignalAssessment.MIXED):
            continue
        for claim in finding.claims:
            add(
                supporting,
                finding.signal_group,
                _claim_fact(claim, store, finding.signal_group, services),
            )
    return supporting, contradicting


def _bound(supporting, contradicting, groups=rules.SIGNAL_GROUPS):
    omitted: list[OmittedFacts] = []
    shown_supporting: list[EvidenceFact] = []
    for group in groups:
        facts = supporting.get(group, [])
        room = max(0, min(PER_GROUP_SUPPORTING, MAX_SUPPORTING_FACTS - len(shown_supporting)))
        shown_supporting += facts[:room]
        if len(facts) > room:
            omitted.append(
                OmittedFacts(signal_group=group, stance="supports", shown=room, total=len(facts))
            )
    shown_contradicting: list[EvidenceFact] = []
    for group in groups:
        facts = contradicting.get(group, [])
        room = max(0, MAX_CONTRADICTING_FACTS - len(shown_contradicting))
        shown_contradicting += facts[:room]
        if len(facts) > room:
            omitted.append(
                OmittedFacts(signal_group=group, stance="contradicts", shown=room, total=len(facts))
            )
    return tuple(shown_supporting), tuple(shown_contradicting), tuple(omitted)


def _summary(finding: rules.RuleFinding) -> RuleSummary:
    return RuleSummary(
        rule_id=finding.rule_id,
        rule_name=finding.rule_name,
        signal_group=finding.signal_group,
        assessment=finding.assessment,
        supporting_records=len({i for c in finding.claims for i in c.evidence_ids()}),
        contradicting_records=len(set(finding.contradicting_ids)),
        detail=(finding.detail or "no detail")[:500],
    )


# --- facts from records -----------------------------------------------------------------------


def _claim_fact(claim, store, group, services) -> EvidenceFact:
    if type(claim) is MetricChangeClaim:
        return _change_fact(
            store.get(claim.baseline_evidence_id),
            store.get(claim.evidence_id),
            claim.metric_name,
            "supports",
            group,
        )
    record = store.get(claim.evidence_id)
    if type(claim) is MetricObservationClaim:
        return _metric_fact(record, claim.metric_name, "supports", group)
    if type(claim) not in (HealthObservationClaim, LogObservationClaim):
        raise TypeError(f"unexpected claim type {type(claim).__name__}")
    return _fact(record, "supports", group, services)


def _fact(record, stance, group, services) -> EvidenceFact:
    common = {
        "evidence_id": record.id,
        "service_id": record.service_id,
        "timestamp": record.timestamp,
        "stance": stance,
        "signal_group": group,
    }
    if type(record) is HealthCheckResult:
        return EvidenceFact(
            record_type="health_check",
            check_type=record.check_type,
            target_service_id=record.target_service_id,
            status=record.status,
            **common,
        )
    if type(record) is LogEvent:
        dependency = record.attributes.get(rules.DEPENDENCY_ATTRIBUTE)
        return EvidenceFact(
            record_type="log_event",
            level=record.level,
            error_type=record.error_type,
            dependency=dependency
            if isinstance(dependency, str) and dependency in services
            else None,
            **common,
        )
    raise TypeError(f"a {type(record).__name__} needs a metric to become a fact")


def _metric_fact(record: MetricSnapshot, name: MetricName, stance, group) -> EvidenceFact:
    return EvidenceFact(
        evidence_id=record.id,
        record_type="metric_snapshot",
        service_id=record.service_id,
        timestamp=record.timestamp,
        stance=stance,
        signal_group=group,
        metric_name=name,
        value=record.values[name],
    )


def _change_fact(
    baseline: MetricSnapshot, later: MetricSnapshot, name, stance, group
) -> EvidenceFact:
    if type(baseline) is not MetricSnapshot or type(later) is not MetricSnapshot:
        raise TypeError("a metric change needs two metric snapshots")
    return EvidenceFact(
        evidence_id=later.id,
        record_type="metric_snapshot",
        service_id=later.service_id,
        timestamp=later.timestamp,
        stance=stance,
        signal_group=group,
        metric_name=name,
        value=later.values[name],
        baseline_evidence_id=baseline.id,
        baseline_timestamp=baseline.timestamp,
        baseline_value=baseline.values[name],
    )
