"""Tool-calling evaluation of the D, P and L rule families (S11, ADR-019).

``evaluate_fault_candidates(incident_id, topology, call)`` runs, through the
caller's recording ``call(name, tool, request)``:

1. for every ``database`` service (sorted): ``get_service_health`` → R7; if it
   anchors, ``get_service_metrics`` → R8, R9; ``inspect_dependencies``; per
   caller ``get_service_health`` → R10, ``analyse_error_patterns`` and
   ``query_service_logs`` for error types attributed to the database → R11,
   ``get_service_metrics`` (error rate) → R12;
2. for every ``application`` service (sorted): one ``get_service_metrics``
   (error rate, p50, p99) →
   - R13 when the topology permits ``payment_service_failure`` on it (§5.4);
     if it anchors: own ``analyse_error_patterns`` and ``query_service_logs``
     → R14, own ``get_service_health`` → R15, callers' health → R16 and
     attributed logs → R17;
   - R18; if it anchors: own health → R19, own INFO logs → R20, callers' health
     → R21, R22 from the metrics already fetched.

A repeated request (same tool, same arguments) is answered from the first
call's report within one evaluation and recorded once. Every candidate is
returned, anchored or not; ``FaultCandidate.decision`` applies
``fault_rules.decide_for``. Shared by ``rules-v1`` and the rules-guided AI
investigator, so both make the same calls in the same order.
"""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from sentinelops.diagnostics import fault_rules, rules
from sentinelops.diagnostics.dependencies import DependencyInspectionRequest, inspect_dependencies
from sentinelops.diagnostics.error_patterns import ErrorPatternRequest, analyse_error_patterns
from sentinelops.diagnostics.health import (
    MAX_OBSERVATIONS_LIMIT,
    ServiceHealthRequest,
    get_service_health,
)
from sentinelops.diagnostics.logs import MAX_PAGE_SIZE, LogQueryRequest, query_service_logs
from sentinelops.diagnostics.metrics import (
    MAX_POINTS_LIMIT,
    ServiceMetricsRequest,
    get_service_metrics,
)
from sentinelops.diagnostics.rules import RuleFinding, S
from sentinelops.domain.enums import LogLevel, ServiceKind
from sentinelops.domain.errors import RootCauseTopologyError
from sentinelops.domain.investigation import AbstentionReason, SignalAssessment
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.root_cause import (
    RootCause,
    RootCauseCategory,
    validate_root_cause_component,
)
from sentinelops.domain.topology import ServiceTopology

ToolCall = Callable[[str, Callable[..., BaseModel], BaseModel], object]
_PROBLEM_LEVELS = (LogLevel.WARNING, LogLevel.ERROR, LogLevel.CRITICAL)

FAMILY_GROUPS = {
    RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION: fault_rules.DATABASE_GROUPS,
    RootCauseCategory.PAYMENT_SERVICE_FAILURE: fault_rules.PAYMENT_GROUPS,
    RootCauseCategory.APPLICATION_LATENCY_REGRESSION: fault_rules.LATENCY_GROUPS,
}
_ANCHOR_TEXT = {
    RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION: "the database's readiness was "
    "repeatedly unhealthy",
    RootCauseCategory.PAYMENT_SERVICE_FAILURE: "the service's own error rate rose",
    RootCauseCategory.APPLICATION_LATENCY_REGRESSION: "the service's own p99 latency rose",
}


@dataclass(frozen=True)
class FaultCandidate:
    """One candidate root cause and every finding of its rule family."""

    root_cause: RootCause
    findings: tuple[RuleFinding, ...]

    @property
    def groups(self) -> tuple[str, ...]:
        return FAMILY_GROUPS[self.root_cause.category]

    @property
    def anchored(self) -> bool:
        return self.findings[0].assessment is S.SUPPORTS

    def assessments(self) -> dict[str, SignalAssessment]:
        return fault_rules.group_assessments_for(self.findings, self.groups)

    def decision(self) -> rules.Decision:
        if not self.anchored:
            return rules.Decision(
                False,
                AbstentionReason.INSUFFICIENT_EVIDENCE,
                0,
                0,
                self.findings[0].detail or "the anchor rule did not support",
            )
        return fault_rules.decide_for(
            self.assessments(), self.groups[0], _ANCHOR_TEXT[self.root_cause.category]
        )


class _Calls:
    def __init__(self, incident_id: str, call: ToolCall) -> None:
        self.incident_id = incident_id
        self._call = call
        self._seen: dict[tuple[str, str], object] = {}

    def run(self, name: str, tool, request: BaseModel):
        key = (name, request.model_dump_json())
        if key not in self._seen:
            self._seen[key] = self._call(name, tool, request)
        return self._seen[key]

    def _ids(self, **fields: object) -> dict[str, object]:
        return {"incident_id": self.incident_id, **fields}

    def health(self, service: str):
        return self.run(
            "get_service_health",
            get_service_health,
            ServiceHealthRequest(
                **self._ids(service_id=service, max_observations=MAX_OBSERVATIONS_LIMIT)
            ),
        )

    def metrics(self, service: str, names: tuple[MetricName, ...]):
        return self.run(
            "get_service_metrics",
            get_service_metrics,
            ServiceMetricsRequest(
                **self._ids(service_id=service, metric_names=names, max_points=MAX_POINTS_LIMIT)
            ),
        )

    def callers(self, service: str) -> list[str]:
        report = self.run(
            "inspect_dependencies",
            inspect_dependencies,
            DependencyInspectionRequest(**self._ids(service_id=service)),
        )
        return [edge.source_service_id for edge in report.dependents]

    def patterns(self, service: str):
        return self.run(
            "analyse_error_patterns",
            analyse_error_patterns,
            ErrorPatternRequest(**self._ids(service_id=service)),
        )

    def logs(self, service: str, levels: tuple[LogLevel, ...], search_text: str | None = None):
        return self.run(
            "query_service_logs",
            query_service_logs,
            LogQueryRequest(
                **self._ids(
                    service_id=service,
                    levels=levels,
                    search_text=search_text,
                    limit=MAX_PAGE_SIZE,
                )
            ),
        )

    def attributed_logs(self, component: str, callers: list[str]):
        patterns, pages = [], []
        for caller in callers:
            report = self.patterns(caller)
            patterns.append(report)
            for error_type in rules.attributed_error_types(component, report):
                pages.append(self.logs(caller, _PROBLEM_LEVELS, error_type))
        return patterns, pages


def _database(db: str, calls: _Calls) -> FaultCandidate:
    d1, period = fault_rules.database_readiness_unhealthy(calls.health(db))
    root = RootCause(category=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION, component_id=db)
    if period is None:
        return FaultCandidate(root, (d1,))
    pool = calls.metrics(
        db, (MetricName.DB_CONNECTION_WAIT_MS, MetricName.DB_CONNECTION_UTILISATION)
    )
    callers = calls.callers(db)
    caller_health = [calls.health(caller) for caller in callers]
    patterns, pages = calls.attributed_logs(db, callers)
    caller_metrics = [calls.metrics(caller, (MetricName.ERROR_RATE,)) for caller in callers]
    return FaultCandidate(
        root,
        (
            d1,
            fault_rules.pool_at_capacity(pool, period),
            fault_rules.connection_wait_increase(pool, period),
            fault_rules.callers_see_component_unwell("R10", db, period, caller_health),
            fault_rules.caller_attributed_error_logs("R11", db, patterns, pages),
            fault_rules.caller_error_rate_increase(caller_metrics, period),
        ),
    )


def _payment(service: str, metrics, calls: _Calls) -> FaultCandidate:
    p1, period = fault_rules.service_error_rate_increase(metrics)
    root = RootCause(category=RootCauseCategory.PAYMENT_SERVICE_FAILURE, component_id=service)
    if period is None:
        return FaultCandidate(root, (p1,))
    patterns = calls.patterns(service)
    own, _ = fault_rules.own_error_types(patterns)
    pages = [calls.logs(service, fault_rules.FAILURE_LEVELS, error_type) for error_type in own]
    health = calls.health(service)
    callers = calls.callers(service)
    caller_health = [calls.health(caller) for caller in callers]
    caller_patterns, caller_pages = calls.attributed_logs(service, callers)
    return FaultCandidate(
        root,
        (
            p1,
            fault_rules.own_error_logs(patterns, pages),
            fault_rules.own_dependencies_healthy("R15", health, period),
            fault_rules.callers_see_component_unwell("R16", service, period, caller_health),
            fault_rules.caller_attributed_error_logs("R17", service, caller_patterns, caller_pages),
        ),
    )


def _latency(service: str, metrics, calls: _Calls) -> FaultCandidate:
    l1, period = fault_rules.service_latency_increase(metrics)
    root = RootCause(
        category=RootCauseCategory.APPLICATION_LATENCY_REGRESSION, component_id=service
    )
    if period is None:
        return FaultCandidate(root, (l1,))
    health = calls.health(service)
    info = calls.logs(service, (LogLevel.INFO,))
    callers = calls.callers(service)
    caller_health = [calls.health(caller) for caller in callers]
    return FaultCandidate(
        root,
        (
            l1,
            fault_rules.own_dependencies_healthy("R19", health, period),
            fault_rules.change_before_onset(info, period),
            fault_rules.callers_see_component_unwell("R21", service, period, caller_health),
            fault_rules.service_error_rate_unchanged(metrics, period),
        ),
    )


def _permits(category: RootCauseCategory, service: str, topology: ServiceTopology) -> bool:
    try:
        validate_root_cause_component(RootCause(category=category, component_id=service), topology)
    except RootCauseTopologyError:
        return False
    return True


def evaluate_fault_candidates(
    incident_id: str, topology: ServiceTopology, call: ToolCall
) -> list[FaultCandidate]:
    """Every D, P and L candidate in a fixed order; see the module docstring."""

    calls = _Calls(incident_id, call)
    candidates: list[FaultCandidate] = []
    for db in sorted(s.id for s in topology.services if s.kind is ServiceKind.DATABASE):
        candidates.append(_database(db, calls))
    for service in sorted(s.id for s in topology.services if s.kind is ServiceKind.APPLICATION):
        metrics = calls.metrics(
            service,
            (MetricName.ERROR_RATE, MetricName.LATENCY_P50_MS, MetricName.LATENCY_P99_MS),
        )
        if _permits(RootCauseCategory.PAYMENT_SERVICE_FAILURE, service, topology):
            candidates.append(_payment(service, metrics, calls))
        candidates.append(_latency(service, metrics, calls))
    return candidates


def arbitrate(candidates: list[FaultCandidate]) -> tuple[FaultCandidate | None, str]:
    """The single candidate the rules propose, or ``None`` with the reason.

    Exactly one proposing candidate is chosen; several are a tie the rules do
    not break (``contradictory``); none proposes → ``None``.
    """

    proposing = [c for c in candidates if c.decision().propose]
    if len(proposing) == 1:
        return proposing[0], "one candidate is corroborated"
    if proposing:
        return None, "several candidates are each corroborated"
    return None, "no candidate is corroborated"
