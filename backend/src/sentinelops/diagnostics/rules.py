"""Rules of the deterministic baseline investigator (``rules-v1``), cache outage only.

Each rule is a pure function from diagnostic-tool reports to a ``RuleFinding``:
an assessment (supports / contradicts / mixed / neutral / not observed), the
claims behind a "supports", and the evidence IDs behind a "contradicts". Rules
know service kinds, check types, metric names and the ``dependency`` log
attribute; they know no evidence ID, fixture position, scenario or label.

- **R1** ``cache_reported_unhealthy`` (group ``component_health``): the
  cache's own liveness/readiness checks are ``unhealthy`` at least
  ``MIN_REPEATED`` times.
- **R2** ``caller_dependency_unhealthy`` (``caller_dependency_checks``): a
  caller's dependency checks on the cache are ``unhealthy`` at least
  ``MIN_REPEATED`` times in the fault period.
- **R3** ``caller_cache_error_logs`` (``caller_error_logs``): a caller logs a
  warning-or-worse error type at least ``MIN_REPEATED`` times with
  ``dependency=<cache>``.
- **R4** ``cache_hit_ratio_drop`` (``caller_cache_metrics``): a caller's
  ``cache_hit_ratio`` in the fault period falls below
  ``HIT_RATIO_DROP_FACTOR`` × its last value before it.
- **R5** ``cache_fallback_increase`` (``caller_cache_metrics``): a caller's
  ``cache_fallback_requests_per_s`` in the fault period rises above its last
  value before it (and above zero).
- **R6** ``database_load_increase`` (``downstream_load``): a database a caller
  depends on serves more than ``LOAD_INCREASE_FACTOR`` × its last
  ``db_queries_per_s`` before the fault period.

The **fault period** runs from the cache's first to its last ``unhealthy``
check (R1); "before it" is the last snapshot strictly earlier than its start.
Metric rules need a value on both sides, otherwise they are "not observed".

Contradictions: R1 contradicts when the cache was checked and never
unhealthy; R2 when callers' checks on the cache were healthy during the fault
period; R4/R5 when the metrics are observed on both sides and did not move.
R3 and R6 never contradict: absent errors or unchanged load are weak evidence
against an outage (a protected fallback can hide both).

``decide`` turns the group assessments into a proposal or an abstention, and
``confidence`` computes the score; both are documented where defined.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from sentinelops.diagnostics.error_patterns import ErrorPatternReport
from sentinelops.diagnostics.health import HealthObservation, ServiceHealthReport
from sentinelops.diagnostics.logs import LogQueryResult
from sentinelops.diagnostics.metrics import MetricPoint, ServiceMetricsReport
from sentinelops.domain.claims import (
    AttributeMatch,
    ChangeDirection,
    EvidenceClaim,
    HealthObservationClaim,
    LogObservationClaim,
    MetricChangeClaim,
)
from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.investigation import (
    AbstentionReason,
    ConfidenceBasis,
    RuleEvaluation,
    SignalAssessment,
)
from sentinelops.domain.metric_name import MetricName

MIN_REPEATED = 2
MAX_CLAIMS_PER_SOURCE = 3
HIT_RATIO_DROP_FACTOR = 0.5
LOAD_INCREASE_FACTOR = 1.1
DEPENDENCY_ATTRIBUTE = "dependency"
PROBLEM_LEVELS = (LogLevel.WARNING, LogLevel.ERROR, LogLevel.CRITICAL)

SIGNAL_GROUPS = (
    "component_health",
    "caller_dependency_checks",
    "caller_error_logs",
    "caller_cache_metrics",
    "downstream_load",
)

S = SignalAssessment


@dataclass(frozen=True)
class FaultPeriod:
    start: datetime
    end: datetime


@dataclass(frozen=True)
class RuleFinding:
    rule_id: str
    rule_name: str
    signal_group: str
    assessment: SignalAssessment
    claims: tuple[EvidenceClaim, ...]
    contradicting_ids: tuple[str, ...]
    detail: str

    def evaluation(self, component_id: str) -> RuleEvaluation:
        return RuleEvaluation(
            rule_id=self.rule_id,
            rule_name=self.rule_name,
            signal_group=self.signal_group,
            component_id=component_id,
            assessment=self.assessment,
            supporting_evidence_ids=tuple(
                sorted({i for claim in self.claims for i in claim.evidence_ids()})
            ),
            contradicting_evidence_ids=tuple(sorted(set(self.contradicting_ids))),
            detail=self.detail,
        )


def _health_claim(service_id: str, check_type, target, observation: HealthObservation):
    return HealthObservationClaim(
        evidence_id=observation.evidence_id,
        service_id=service_id,
        check_type=check_type,
        target_service_id=target,
        status=observation.status,
    )


# --- R1 ------------------------------------------------------------------------------------


def cache_reported_unhealthy(
    report: ServiceHealthReport,
) -> tuple[RuleFinding, FaultPeriod | None]:
    """R1, plus the fault period it establishes (``None`` unless it supports)."""

    signals = (report.liveness, report.readiness)
    observed = sum(s.summary.observation_count for s in signals)
    unhealthy = sum(s.summary.status_counts.unhealthy for s in signals)
    bad = [
        (signal, o)
        for signal in signals
        for o in signal.observations
        if o.status is HealthStatus.UNHEALTHY
    ]

    def finding(assessment, claims=(), contradicting=(), detail=""):
        return RuleFinding(
            "R1",
            "cache_reported_unhealthy",
            "component_health",
            assessment,
            tuple(claims),
            tuple(contradicting),
            detail,
        )

    if observed == 0:
        return finding(S.NOT_OBSERVED, detail="no liveness or readiness check observed"), None

    if unhealthy == 0:
        healthy = [o.evidence_id for s in signals for o in s.observations][:MAX_CLAIMS_PER_SOURCE]
        return (
            finding(
                S.CONTRADICTS, contradicting=healthy, detail=f"{observed} checks, none unhealthy"
            ),
            None,
        )

    if unhealthy < MIN_REPEATED:
        return finding(S.NEUTRAL, detail=f"{unhealthy} unhealthy check of {observed}"), None

    claims = []
    for signal in signals:
        first = [o for s, o in bad if s is signal][:MAX_CLAIMS_PER_SOURCE]
        claims += [
            _health_claim(report.service_id, signal.summary.check_type, None, o) for o in first
        ]
    times = [o.timestamp for _, o in bad]
    period = FaultPeriod(start=min(times), end=max(times))
    return (
        finding(
            S.SUPPORTS,
            claims=claims,
            detail=(
                f"{unhealthy} of {observed} liveness/readiness checks unhealthy, "
                f"{period.start.isoformat()} to {period.end.isoformat()}"
            ),
        ),
        period,
    )


# --- R2 ------------------------------------------------------------------------------------


def caller_dependency_unhealthy(
    component_id: str, period: FaultPeriod, callers: Sequence[ServiceHealthReport]
) -> RuleFinding:
    claims: list[EvidenceClaim] = []
    healthy_ids: list[str] = []
    observed = 0
    supporting_callers = []

    for report in callers:
        signal = next(
            (s for s in report.dependency_checks if s.summary.target_service_id == component_id),
            None,
        )
        if signal is None:
            continue
        inside = [o for o in signal.observations if period.start <= o.timestamp <= period.end]
        observed += len(inside)
        unhealthy = [o for o in inside if o.status is HealthStatus.UNHEALTHY]
        healthy_ids += [o.evidence_id for o in inside if o.status is HealthStatus.HEALTHY]
        if len(unhealthy) >= MIN_REPEATED:
            supporting_callers.append(report.service_id)
            claims += [
                _health_claim(report.service_id, HealthCheckType.DEPENDENCY, component_id, o)
                for o in unhealthy[:MAX_CLAIMS_PER_SOURCE]
            ]

    if observed == 0:
        assessment = S.NOT_OBSERVED
    elif claims and healthy_ids:
        assessment = S.MIXED
    elif claims:
        assessment = S.SUPPORTS
    elif healthy_ids:
        assessment = S.CONTRADICTS
    else:
        assessment = S.NEUTRAL

    return RuleFinding(
        "R2",
        "caller_dependency_unhealthy",
        "caller_dependency_checks",
        assessment,
        tuple(claims) if assessment in (S.SUPPORTS, S.MIXED) else (),
        tuple(healthy_ids),
        f"{observed} caller checks on {component_id} in the fault period; repeated unhealthy "
        f"from {supporting_callers or 'no caller'}; {len(healthy_ids)} healthy",
    )


# --- R3 ------------------------------------------------------------------------------------


def attributed_error_types(component_id: str, report: ErrorPatternReport) -> tuple[str, ...]:
    """Error types the service logged repeatedly with ``dependency=<component>``."""

    return tuple(
        group.error_type
        for group in report.error_types
        if group.error_type is not None
        and any(
            v.key == DEPENDENCY_ATTRIBUTE and v.value == component_id and v.count >= MIN_REPEATED
            for v in group.repeated_attribute_values
        )
    )


def caller_cache_error_logs(
    component_id: str,
    patterns: Sequence[ErrorPatternReport],
    pages: Sequence[LogQueryResult],
) -> RuleFinding:
    """R3. ``pages`` are the log queries run for the attributed error types."""

    claims: list[EvidenceClaim] = []
    for page in pages:
        wanted = {
            t
            for report in patterns
            if report.service_id == page.service_id
            for t in attributed_error_types(component_id, report)
        }
        matching = [
            e
            for e in page.events
            if e.error_type in wanted
            and e.level in PROBLEM_LEVELS
            and e.attributes.get(DEPENDENCY_ATTRIBUTE) == component_id
        ]
        claims += [
            LogObservationClaim(
                evidence_id=e.evidence_id,
                service_id=page.service_id,
                level=e.level,
                error_type=e.error_type,
                attributes=(AttributeMatch(key=DEPENDENCY_ATTRIBUTE, value=component_id),),
            )
            for e in matching[:MAX_CLAIMS_PER_SOURCE]
        ]

    total = sum(report.total_events for report in patterns)
    if total == 0:
        assessment = S.NOT_OBSERVED
    elif claims:
        assessment = S.SUPPORTS
    else:
        assessment = S.NEUTRAL

    types = sorted({t for r in patterns for t in attributed_error_types(component_id, r)})
    return RuleFinding(
        "R3",
        "caller_cache_error_logs",
        "caller_error_logs",
        assessment,
        tuple(claims),
        (),
        f"{total} caller log events; repeated error types attributed to {component_id}: {types}",
    )


# --- R4, R5, R6 ----------------------------------------------------------------------------


def _around(
    report: ServiceMetricsReport, name: MetricName, period: FaultPeriod
) -> tuple[MetricPoint, list[MetricPoint]] | None:
    """The last point before the period and the points inside it, if both exist."""

    series = next((s for s in report.series if s.metric_name is name), None)
    if series is None:
        return None
    before = [p for p in series.observed if p.timestamp < period.start]
    inside = [p for p in series.observed if period.start <= p.timestamp <= period.end]
    if not before or not inside:
        return None
    return before[-1], inside


def _metric_rule(
    rule_id: str,
    rule_name: str,
    signal_group: str,
    name: MetricName,
    reports: Iterable[ServiceMetricsReport],
    period: FaultPeriod,
    moved,  # (baseline value, inside points) -> the extreme point that moved, or None
    direction: ChangeDirection,
    can_contradict: bool,
) -> RuleFinding:
    claims: list[EvidenceClaim] = []
    unchanged: list[str] = []
    compared = 0

    for report in reports:
        pair = _around(report, name, period)
        if pair is None:
            continue
        compared += 1
        baseline, inside = pair
        extreme = moved(baseline.value, inside)
        if extreme is None:
            unchanged += [baseline.evidence_id, inside[0].evidence_id]
            continue
        claims.append(
            MetricChangeClaim(
                baseline_evidence_id=baseline.evidence_id,
                evidence_id=extreme.evidence_id,
                service_id=report.service_id,
                metric_name=name,
                direction=direction,
            )
        )

    if compared == 0:
        assessment = S.NOT_OBSERVED
    elif claims:
        assessment = S.SUPPORTS
    else:
        assessment = S.CONTRADICTS if can_contradict else S.NEUTRAL

    return RuleFinding(
        rule_id,
        rule_name,
        signal_group,
        assessment,
        tuple(claims),
        tuple(unchanged) if assessment is S.CONTRADICTS else (),
        f"{name.value}: {compared} services compared across the fault start, "
        f"{len(claims)} {direction.value}",
    )


def _lowest_below(factor: float):
    def moved(baseline: float, inside: list[MetricPoint]) -> MetricPoint | None:
        low = min(inside, key=lambda p: (p.value, p.timestamp))
        return low if low.value < baseline * factor else None

    return moved


def _highest_above(factor: float):
    def moved(baseline: float, inside: list[MetricPoint]) -> MetricPoint | None:
        high = max(inside, key=lambda p: (p.value, -p.timestamp.timestamp()))
        return high if high.value > baseline * factor and high.value > 0 else None

    return moved


def cache_hit_ratio_drop(
    callers: Sequence[ServiceMetricsReport], period: FaultPeriod
) -> RuleFinding:
    return _metric_rule(
        "R4",
        "cache_hit_ratio_drop",
        "caller_cache_metrics",
        MetricName.CACHE_HIT_RATIO,
        callers,
        period,
        _lowest_below(HIT_RATIO_DROP_FACTOR),
        ChangeDirection.DECREASED,
        can_contradict=True,
    )


def cache_fallback_increase(
    callers: Sequence[ServiceMetricsReport], period: FaultPeriod
) -> RuleFinding:
    return _metric_rule(
        "R5",
        "cache_fallback_increase",
        "caller_cache_metrics",
        MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
        callers,
        period,
        _highest_above(1.0),
        ChangeDirection.INCREASED,
        can_contradict=True,
    )


def database_load_increase(
    databases: Sequence[ServiceMetricsReport], period: FaultPeriod
) -> RuleFinding:
    return _metric_rule(
        "R6",
        "database_load_increase",
        "downstream_load",
        MetricName.DB_QUERIES_PER_S,
        databases,
        period,
        _highest_above(LOAD_INCREASE_FACTOR),
        ChangeDirection.INCREASED,
        can_contradict=False,
    )


# --- Groups, decision, confidence ------------------------------------------------------------


def group_assessments(findings: Sequence[RuleFinding]) -> dict[str, SignalAssessment]:
    """Combine the rules of each signal group (every group is present).

    Supporting and contradicting rules in one group give ``mixed``; otherwise
    the strongest of supports, mixed, contradicts, neutral, not observed.
    """

    result = {}
    for group in SIGNAL_GROUPS:
        found = {f.assessment for f in findings if f.signal_group == group}
        if S.SUPPORTS in found and found & {S.CONTRADICTS, S.MIXED}:
            result[group] = S.MIXED
        else:
            result[group] = next(
                (a for a in (S.SUPPORTS, S.MIXED, S.CONTRADICTS, S.NEUTRAL) if a in found),
                S.NOT_OBSERVED,
            )
    return result


@dataclass(frozen=True)
class Decision:
    propose: bool
    abstention_reason: AbstentionReason | None
    supported: int
    contradicting: int
    detail: str


def decide(groups: dict[str, SignalAssessment]) -> Decision:
    """Propose only when the cache itself was seen unhealthy and something independent agrees.

    - R1's group (``component_health``) must support: the anchor.
    - ``corroborating`` = supporting groups other than the anchor;
      ``contradicting`` = groups that contradict or are mixed.
    - contradicting > 0 and contradicting >= corroborating → abstain,
      ``contradictory_evidence``.
    - corroborating == 0 → abstain, ``insufficient_evidence``.
    - otherwise propose.
    """

    supported = sum(a is S.SUPPORTS for a in groups.values())
    contradicting = sum(a in (S.CONTRADICTS, S.MIXED) for a in groups.values())

    if groups["component_health"] is not S.SUPPORTS:
        return Decision(
            False,
            AbstentionReason.INSUFFICIENT_EVIDENCE,
            supported,
            contradicting,
            "the cache was not repeatedly observed unhealthy",
        )

    corroborating = supported - 1
    if contradicting and contradicting >= corroborating:
        return Decision(
            False,
            AbstentionReason.CONTRADICTORY_EVIDENCE,
            supported,
            contradicting,
            f"{contradicting} signal groups contradict, {corroborating} corroborate",
        )
    if corroborating == 0:
        return Decision(
            False,
            AbstentionReason.INSUFFICIENT_EVIDENCE,
            supported,
            contradicting,
            "no independent signal corroborates the unhealthy cache checks",
        )
    return Decision(
        True,
        None,
        supported,
        contradicting,
        f"{supported} of {len(groups)} signal groups support, {contradicting} contradict",
    )


def confidence(basis: ConfidenceBasis) -> float:
    """``supported / (total + 1) × valid / unique × supported / (supported + contradicting)``.

    - Coverage: the share of signal groups that support, smoothed by one so
      that even full agreement of a heuristic rule set stays below 1.
    - Validation: the share of distinct claims the validator accepted.
    - Contradiction: supporting groups as a share of all opinionated groups.

    Matching more rules within one group never raises the score; only
    independent groups do. Rounded to four decimals.
    """

    if basis.unique_claims == 0 or basis.supported_groups == 0:
        return 0.0
    coverage = basis.supported_groups / (basis.signal_groups_total + 1)
    validated = basis.valid_claims / basis.unique_claims
    agreement = basis.supported_groups / (basis.supported_groups + basis.contradicting_groups)
    return round(coverage * validated * agreement, 4)
