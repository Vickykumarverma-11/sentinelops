"""Rule families D, P and L of ``rules-v1`` (S11, ADR-019; MULTI_FAULT_SIMULATION §6.2).

Pure functions from diagnostic-tool reports to ``rules.RuleFinding``s, like
R1-R6, for the categories beyond ``redis_outage``. They know service kinds,
check types, metric names and two structured log attribute keys
(``dependency``, and ``change`` for a change marker); never an evidence ID,
fixture position, scenario, label or message text. The R1-R6 functions are
not reused for non-cache components; R3's attribution logic (error types a
caller logs with ``dependency=<component>``) is reused under its own rule IDs
because it is not cache-specific.

**Anchors and fault periods.** A family's first rule is its anchor; the other
rules are evaluated only when it supports.

- R7: the database's readiness is ``unhealthy`` at least ``MIN_REPEATED``
  times; the fault period spans those checks.
- R13 / R18: the component's ``error_rate`` / ``latency_p99_ms`` reaches
  ``ERROR_INCREASE_FACTOR`` / ``LATENCY_INCREASE_FACTOR`` × its first value in
  the incident window at least ``MIN_REPEATED`` times; the fault period spans
  those points. The window is assumed to begin before the onset (it does for
  every scenario; a fault present from the first sample is not anchored).

The three families share the R1-R6 conventions: "before" is the last point
strictly before the fault period; a metric rule needs a point on both sides;
claims are capped at ``rules.MAX_CLAIMS_PER_SOURCE`` per source.

``group_assessments_for`` and ``decide_for`` are the per-family versions of
``rules.group_assessments`` and ``rules.decide``, with identical logic.
"""

from collections.abc import Sequence
from dataclasses import replace

from sentinelops.diagnostics import rules
from sentinelops.diagnostics.error_patterns import ErrorPatternReport
from sentinelops.diagnostics.health import ServiceHealthReport
from sentinelops.diagnostics.logs import LogQueryResult
from sentinelops.diagnostics.metrics import MetricPoint, ServiceMetricsReport
from sentinelops.diagnostics.rules import (
    MAX_CLAIMS_PER_SOURCE,
    MIN_REPEATED,
    FaultPeriod,
    RuleFinding,
    S,
)
from sentinelops.domain.claims import (
    AttributeMatch,
    ChangeDirection,
    EvidenceClaim,
    HealthObservationClaim,
    LogObservationClaim,
    MetricChangeClaim,
)
from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.investigation import AbstentionReason, SignalAssessment
from sentinelops.domain.metric_name import MetricName

ERROR_INCREASE_FACTOR = 2.0
LATENCY_INCREASE_FACTOR = 2.0  # DOMAIN_MODEL §3.4: "X p99 ≥ 2× baseline"
CHANGE_ATTRIBUTE = "change"
FAILURE_LEVELS = (LogLevel.ERROR, LogLevel.CRITICAL)

DATABASE_GROUPS = (
    "component_health",
    "component_metrics",
    "caller_dependency_checks",
    "caller_error_logs",
    "caller_symptoms",
)
PAYMENT_GROUPS = (
    "component_errors",
    "component_error_logs",
    "dependency_health",
    "caller_dependency_checks",
    "caller_error_logs",
)
LATENCY_GROUPS = (
    "component_latency",
    "dependency_health",
    "change_events",
    "caller_dependency_checks",
    "component_errors",
)


def _finding(rule_id, name, group, assessment, claims=(), contradicting=(), detail=""):
    return RuleFinding(
        rule_id, name, group, assessment, tuple(claims), tuple(contradicting), detail
    )


def _health_claim(service_id, check_type, target, observation) -> HealthObservationClaim:
    return HealthObservationClaim(
        evidence_id=observation.evidence_id,
        service_id=service_id,
        check_type=check_type,
        target_service_id=target,
        status=observation.status,
    )


def _series(report: ServiceMetricsReport, name: MetricName) -> tuple[MetricPoint, ...]:
    series = next((s for s in report.series if s.metric_name is name), None)
    return () if series is None else series.observed


def _change(report, name, before: MetricPoint, after: MetricPoint, direction) -> MetricChangeClaim:
    return MetricChangeClaim(
        baseline_evidence_id=before.evidence_id,
        evidence_id=after.evidence_id,
        service_id=report.service_id,
        metric_name=name,
        direction=direction,
    )


# --- R7: database readiness ------------------------------------------------------------------


def database_readiness_unhealthy(
    report: ServiceHealthReport,
) -> tuple[RuleFinding, FaultPeriod | None]:
    """R7 (anchor). Mixed when the liveness is also repeatedly unhealthy in the period:
    a database that is down is not an exhausted pool (§3.4: liveness stays healthy)."""

    rule = ("R7", "database_readiness_unhealthy", "component_health")
    readiness = report.readiness
    if readiness.summary.observation_count == 0:
        return _finding(*rule, S.NOT_OBSERVED, detail="no readiness check observed"), None
    bad = [o for o in readiness.observations if o.status is HealthStatus.UNHEALTHY]
    if not bad:
        healthy = [o.evidence_id for o in readiness.observations][:MAX_CLAIMS_PER_SOURCE]
        detail = f"{readiness.summary.observation_count} readiness checks, none unhealthy"
        return _finding(*rule, S.CONTRADICTS, contradicting=healthy, detail=detail), None
    if len(bad) < MIN_REPEATED:
        return _finding(*rule, S.NEUTRAL, detail=f"{len(bad)} unhealthy readiness check"), None

    period = FaultPeriod(start=min(o.timestamp for o in bad), end=max(o.timestamp for o in bad))
    claims = [
        _health_claim(report.service_id, HealthCheckType.READINESS, None, o)
        for o in bad[:MAX_CLAIMS_PER_SOURCE]
    ]
    down = [
        o
        for o in report.liveness.observations
        if o.status is HealthStatus.UNHEALTHY and period.start <= o.timestamp <= period.end
    ]
    if len(down) >= MIN_REPEATED:
        return (
            _finding(
                *rule,
                S.MIXED,
                claims,
                [o.evidence_id for o in down][:MAX_CLAIMS_PER_SOURCE],
                f"readiness unhealthy {len(bad)} times, but liveness also unhealthy "
                f"{len(down)} times: the database looks down, not exhausted",
            ),
            None,
        )
    return (
        _finding(
            *rule,
            S.SUPPORTS,
            claims,
            detail=f"readiness unhealthy {len(bad)} of {readiness.summary.observation_count} "
            f"times, {period.start.isoformat()} to {period.end.isoformat()}; liveness not "
            "repeatedly unhealthy",
        ),
        period,
    )


# --- R13 / R18: metric anchors -------------------------------------------------------------------


def _metric_anchor(rule, report, name, factor) -> tuple[RuleFinding, FaultPeriod | None]:
    points = _series(report, name)
    if len(points) < 2:
        return _finding(*rule, S.NOT_OBSERVED, detail=f"{name.value}: too few points"), None
    first = points[0]
    raised = [p for p in points if p.value > first.value and p.value >= factor * first.value]
    if not raised:
        detail = f"{name.value} never reached {factor}x its first value {first.value}"
        return _finding(
            *rule, S.CONTRADICTS, (), (first.evidence_id, points[-1].evidence_id), detail
        ), None
    if len(raised) < MIN_REPEATED:
        return _finding(*rule, S.NEUTRAL, detail=f"{name.value} raised once"), None
    period = FaultPeriod(
        start=min(p.timestamp for p in raised), end=max(p.timestamp for p in raised)
    )
    before = [p for p in points if p.timestamp < period.start]
    if not before:
        detail = f"{name.value} raised from the first sample; no earlier value to compare"
        return _finding(*rule, S.NEUTRAL, detail=detail), None
    peak = max(raised, key=lambda p: (p.value, -p.timestamp.timestamp()))
    claims = [_change(report, name, before[-1], peak, ChangeDirection.INCREASED)]
    detail = (
        f"{name.value} {before[-1].value} -> {peak.value} (>= {factor}x the first value "
        f"{first.value}) at {len(raised)} points, {period.start.isoformat()} to "
        f"{period.end.isoformat()}"
    )
    return _finding(*rule, S.SUPPORTS, claims, detail=detail), period


def service_error_rate_increase(report: ServiceMetricsReport):
    """R13 (anchor of payment_service_failure)."""

    rule = ("R13", "service_error_rate_increase", "component_errors")
    return _metric_anchor(rule, report, MetricName.ERROR_RATE, ERROR_INCREASE_FACTOR)


def service_latency_increase(report: ServiceMetricsReport):
    """R18 (anchor of application_latency_regression). p50 joins the claims when it rose too."""

    rule = ("R18", "service_latency_increase", "component_latency")
    finding, period = _metric_anchor(
        rule, report, MetricName.LATENCY_P99_MS, LATENCY_INCREASE_FACTOR
    )
    if period is None:
        return finding, None
    p50 = _series(report, MetricName.LATENCY_P50_MS)
    before = [p for p in p50 if p.timestamp < period.start]
    inside = [p for p in p50 if period.start <= p.timestamp <= period.end]
    if before and inside:
        peak = max(inside, key=lambda p: (p.value, -p.timestamp.timestamp()))
        if peak.value > before[-1].value:
            claim = _change(
                report, MetricName.LATENCY_P50_MS, before[-1], peak, ChangeDirection.INCREASED
            )
            finding = replace(finding, claims=(*finding.claims, claim))
    return finding, period


# --- metric comparisons across the period ---------------------------------------------------


def _compare(rule, reports, name, period, moved, can_contradict) -> RuleFinding:
    claims: list[EvidenceClaim] = []
    unchanged: list[str] = []
    compared = 0
    for report in reports:
        points = _series(report, name)
        before = [p for p in points if p.timestamp < period.start]
        inside = [p for p in points if period.start <= p.timestamp <= period.end]
        if not before or not inside:
            continue
        compared += 1
        extreme = moved(before[-1].value, inside)
        if extreme is None:
            unchanged += [before[-1].evidence_id, inside[0].evidence_id]
        else:
            claims.append(_change(report, name, before[-1], extreme, ChangeDirection.INCREASED))
    if compared == 0:
        assessment = S.NOT_OBSERVED
    elif claims:
        assessment = S.SUPPORTS
    else:
        assessment = S.CONTRADICTS if can_contradict else S.NEUTRAL
    return _finding(
        *rule,
        assessment,
        claims,
        unchanged if assessment is S.CONTRADICTS else (),
        f"{name.value}: {compared} services compared across the fault start, "
        f"{len(claims)} increased",
    )


def _highest(predicate):
    def moved(before: float, inside: list[MetricPoint]) -> MetricPoint | None:
        high = max(inside, key=lambda p: (p.value, -p.timestamp.timestamp()))
        return high if high.value > before and predicate(before, high.value) else None

    return moved


def pool_at_capacity(report: ServiceMetricsReport, period: FaultPeriod) -> RuleFinding:
    """R8: utilisation reaches 1.0 (all connections in use) during the period."""

    return _compare(
        ("R8", "pool_at_capacity", "component_metrics"),
        [report],
        MetricName.DB_CONNECTION_UTILISATION,
        period,
        _highest(lambda before, value: value >= 1.0),
        can_contradict=True,
    )


def connection_wait_increase(report: ServiceMetricsReport, period: FaultPeriod) -> RuleFinding:
    """R9: connection wait rises above ``rules.LOAD_INCREASE_FACTOR`` × before."""

    return _compare(
        ("R9", "connection_wait_increase", "component_metrics"),
        [report],
        MetricName.DB_CONNECTION_WAIT_MS,
        period,
        _highest(lambda before, value: value > rules.LOAD_INCREASE_FACTOR * before),
        can_contradict=False,
    )


def caller_error_rate_increase(
    callers: Sequence[ServiceMetricsReport], period: FaultPeriod
) -> RuleFinding:
    """R12: callers' error rates rise above ``ERROR_INCREASE_FACTOR`` × before."""

    return _compare(
        ("R12", "caller_error_rate_increase", "caller_symptoms"),
        callers,
        MetricName.ERROR_RATE,
        period,
        _highest(lambda before, value: value >= ERROR_INCREASE_FACTOR * before),
        can_contradict=False,
    )


def service_error_rate_unchanged(report: ServiceMetricsReport, period: FaultPeriod) -> RuleFinding:
    """R22: a component whose error rate also rose is failing, not just slow (contradicts)."""

    raised = _compare(
        ("R22", "service_error_rate_unchanged", "component_errors"),
        [report],
        MetricName.ERROR_RATE,
        period,
        _highest(lambda before, value: value >= ERROR_INCREASE_FACTOR * before),
        can_contradict=False,
    )
    if raised.assessment is S.SUPPORTS:
        ids = [i for claim in raised.claims for i in claim.evidence_ids()]
        return replace(
            raised,
            assessment=S.CONTRADICTS,
            claims=(),
            contradicting_ids=tuple(ids),
            detail=f"error_rate rose as well ({raised.detail})",
        )
    if raised.assessment is S.NOT_OBSERVED:
        return raised
    return replace(raised, assessment=S.NEUTRAL, detail="error_rate did not rise")


# --- health of what the component depends on, and of its callers' view ----------------------


def own_dependencies_healthy(
    rule_id: str, report: ServiceHealthReport, period: FaultPeriod
) -> RuleFinding:
    """R15 / R19: every dependency check from the component is healthy in the period.

    Supports with one healthy check per dependency (the §5.4.1 evidence);
    contradicts when a check on any dependency is not healthy at least
    ``MIN_REPEATED`` times (the fault then looks like the dependency's).
    """

    rule = (rule_id, "own_dependencies_healthy", "dependency_health")
    claims, bad, targets = [], [], []
    for signal in report.dependency_checks:
        target = signal.summary.target_service_id
        inside = [o for o in signal.observations if period.start <= o.timestamp <= period.end]
        if not inside:
            continue
        targets.append(target)
        not_healthy = [o for o in inside if o.status is not HealthStatus.HEALTHY]
        if len(not_healthy) >= MIN_REPEATED:
            bad += [o.evidence_id for o in not_healthy[:MAX_CLAIMS_PER_SOURCE]]
            continue
        healthy = next((o for o in inside if o.status is HealthStatus.HEALTHY), None)
        if healthy is not None:
            claims.append(
                _health_claim(report.service_id, HealthCheckType.DEPENDENCY, target, healthy)
            )
    if not targets:
        return _finding(*rule, S.NOT_OBSERVED, detail="no dependency check in the fault period")
    if bad:
        return _finding(
            *rule,
            S.CONTRADICTS,
            (),
            bad,
            f"{report.service_id}'s checks on a dependency were repeatedly not healthy",
        )
    if len(claims) < len(targets):
        return _finding(*rule, S.NEUTRAL, detail="not every dependency had a healthy check")
    return _finding(
        *rule,
        S.SUPPORTS,
        claims,
        detail=f"{report.service_id}'s checks on {sorted(targets)} healthy in the fault period",
    )


def callers_see_component_unwell(
    rule_id: str, component: str, period: FaultPeriod, callers: Sequence[ServiceHealthReport]
) -> RuleFinding:
    """R10 / R16 / R21: callers' dependency checks on the component are not healthy.

    ``degraded`` counts as well as ``unhealthy`` (§3.3: a slow callee degrades
    the caller's check). Healthy checks in the period contradict.
    """

    rule = (rule_id, "callers_see_component_unwell", "caller_dependency_checks")
    claims, healthy_ids, observed, supporting = [], [], 0, []
    for report in callers:
        signal = next(
            (s for s in report.dependency_checks if s.summary.target_service_id == component),
            None,
        )
        if signal is None:
            continue
        inside = [o for o in signal.observations if period.start <= o.timestamp <= period.end]
        observed += len(inside)
        unwell = [o for o in inside if o.status in (HealthStatus.DEGRADED, HealthStatus.UNHEALTHY)]
        healthy_ids += [o.evidence_id for o in inside if o.status is HealthStatus.HEALTHY]
        if len(unwell) >= MIN_REPEATED:
            supporting.append(report.service_id)
            claims += [
                _health_claim(report.service_id, HealthCheckType.DEPENDENCY, component, o)
                for o in unwell[:MAX_CLAIMS_PER_SOURCE]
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
    return _finding(
        *rule,
        assessment,
        claims if assessment in (S.SUPPORTS, S.MIXED) else (),
        healthy_ids[: MAX_CLAIMS_PER_SOURCE * 3],
        f"{observed} caller checks on {component} in the fault period; repeatedly not healthy "
        f"from {supporting or 'no caller'}; {len(healthy_ids)} healthy",
    )


# --- logs ------------------------------------------------------------------------------------


def caller_attributed_error_logs(rule_id: str, component: str, patterns, pages) -> RuleFinding:
    """R11 / R17: R3's attribution logic (not cache-specific) under the family's rule ID."""

    finding = rules.caller_cache_error_logs(component, patterns, pages)
    return replace(finding, rule_id=rule_id, rule_name="caller_attributed_error_logs")


def own_error_types(report: ErrorPatternReport) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(error types logged repeatedly at error+ with no ``dependency`` attribute,
    error types logged with a repeated ``dependency`` attribute)."""

    own, attributed = [], []
    for group in report.error_types:
        if group.error_type is None:
            continue
        if any(v.key == rules.DEPENDENCY_ATTRIBUTE for v in group.repeated_attribute_values):
            attributed.append(group.error_type)
        elif group.levels.error + group.levels.critical >= MIN_REPEATED:
            own.append(group.error_type)
    return tuple(own), tuple(attributed)


def own_error_logs(report: ErrorPatternReport, pages: Sequence[LogQueryResult]) -> RuleFinding:
    """R14: the component logs its own error type (no ``dependency`` attribute).

    Supports with up to ``MAX_CLAIMS_PER_SOURCE`` such events per type
    (``mixed`` when it also logs errors attributed to a dependency). Contradicts
    when its only repeated errors are attributed to a dependency.
    """

    rule = ("R14", "own_error_logs", "component_error_logs")
    own, attributed = own_error_types(report)
    claims: list[EvidenceClaim] = []
    for page in pages:
        events = [
            e
            for e in page.events
            if e.error_type in own
            and e.level in FAILURE_LEVELS
            and rules.DEPENDENCY_ATTRIBUTE not in e.attributes
        ]
        claims += [
            LogObservationClaim(
                evidence_id=e.evidence_id,
                service_id=page.service_id,
                level=e.level,
                error_type=e.error_type,
            )
            for e in events[:MAX_CLAIMS_PER_SOURCE]
        ]
    attributed_ids = [
        i
        for group in report.error_types
        if group.error_type in attributed
        for i in group.occurrence.example_evidence_ids[:MAX_CLAIMS_PER_SOURCE]
    ]
    if report.total_events == 0:
        assessment = S.NOT_OBSERVED
    elif claims and attributed:
        assessment = S.MIXED
    elif claims:
        assessment = S.SUPPORTS
    elif attributed:
        assessment = S.CONTRADICTS
    else:
        assessment = S.NEUTRAL
    return _finding(
        *rule,
        assessment,
        claims if assessment in (S.SUPPORTS, S.MIXED) else (),
        attributed_ids if assessment in (S.CONTRADICTS, S.MIXED) else (),
        f"own error types {list(own)}; error types attributed to a dependency {list(attributed)}",
    )


def change_before_onset(page: LogQueryResult, period: FaultPeriod) -> RuleFinding:
    """R20: the component logged a structured change marker (``change`` attribute)
    at or before the onset. Absence is neutral: not every regression follows a change."""

    rule = ("R20", "change_before_onset", "change_events")
    markers = [
        e
        for e in page.events
        if isinstance(e.attributes.get(CHANGE_ATTRIBUTE), str) and e.timestamp <= period.start
    ]
    if not markers:
        more = " (more INFO events exist than one page shows)" if page.page.has_more else ""
        return _finding(*rule, S.NEUTRAL, detail=f"no change marker before the onset{more}")
    latest = markers[-1]
    claim = LogObservationClaim(
        evidence_id=latest.evidence_id,
        service_id=page.service_id,
        level=latest.level,
        error_type=latest.error_type,
        attributes=(
            AttributeMatch(key=CHANGE_ATTRIBUTE, value=latest.attributes[CHANGE_ATTRIBUTE]),
        ),
    )
    return _finding(
        *rule,
        S.SUPPORTS,
        (claim,),
        detail=f"change marker at {latest.timestamp.isoformat()}, onset {period.start.isoformat()}",
    )


# --- groups and decision ------------------------------------------------------------------------


def group_assessments_for(
    findings: Sequence[RuleFinding], groups: tuple[str, ...]
) -> dict[str, SignalAssessment]:
    """``rules.group_assessments`` over a family's own groups."""

    result = {}
    for group in groups:
        found = {f.assessment for f in findings if f.signal_group == group}
        if S.SUPPORTS in found and found & {S.CONTRADICTS, S.MIXED}:
            result[group] = S.MIXED
        else:
            result[group] = next(
                (a for a in (S.SUPPORTS, S.MIXED, S.CONTRADICTS, S.NEUTRAL) if a in found),
                S.NOT_OBSERVED,
            )
    return result


def decide_for(groups: dict[str, SignalAssessment], anchor: str, what: str) -> rules.Decision:
    """``rules.decide`` with the family's anchor group (same thresholds and reasons)."""

    supported = sum(a is S.SUPPORTS for a in groups.values())
    contradicting = sum(a in (S.CONTRADICTS, S.MIXED) for a in groups.values())
    if groups[anchor] is not S.SUPPORTS:
        return rules.Decision(
            False,
            AbstentionReason.INSUFFICIENT_EVIDENCE,
            supported,
            contradicting,
            f"{what} was not observed",
        )
    corroborating = supported - 1
    if contradicting and contradicting >= corroborating:
        return rules.Decision(
            False,
            AbstentionReason.CONTRADICTORY_EVIDENCE,
            supported,
            contradicting,
            f"{contradicting} signal groups contradict, {corroborating} corroborate",
        )
    if corroborating == 0:
        return rules.Decision(
            False,
            AbstentionReason.INSUFFICIENT_EVIDENCE,
            supported,
            contradicting,
            f"no independent signal corroborates that {what}",
        )
    return rules.Decision(
        True,
        None,
        supported,
        contradicting,
        f"{supported} of {len(groups)} signal groups support, {contradicting} contradict",
    )
