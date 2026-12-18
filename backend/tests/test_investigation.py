"""S8: evidence validator, rules and the rules-v1 investigator.

The investigator never receives the GroundTruth: it gets the sealed store, the
topology and an incident ID. Tests read the GroundTruth only *after* the
investigation returns, to check the answer. Expected values are literals read
off the redis fixture or plain filters over the store's raw tuples; claims for
validator tests are built here by hand, never by the investigator.
"""

import json
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import get_type_hints

import pytest
from conftest import approved_dependencies, approved_services, approved_topology
from pydantic import ValidationError
from test_diagnostics import (
    BACKEND_DIR,
    GROUND_TRUTH_FINGERPRINT,
    SCENARIO_ID,
    SCENARIOS_DIR,
    STORE_FINGERPRINT,
    SYN,
    _syn_at,
    check,
    log,
    seal,
)
from test_schema_label_leakage import (
    COMPONENT_ROLE_VALUES,
    EVIDENCE_ROLE_VALUES,
    EXPECTED_OUTCOME_VALUES,
    FORBIDDEN_PROPERTY_NAMES,
)

from sentinelops.diagnostics import (
    DiagnosticError,
    IncidentMismatchError,
    RulesInvestigationRequest,
    TopologyMismatchError,
    investigate_incident,
    rules,
    validate_diagnosis,
)
from sentinelops.diagnostics import investigator as investigator_module
from sentinelops.diagnostics.rules import RuleFinding
from sentinelops.domain.claims import (
    AttributeMatch,
    ChangeDirection,
    HealthObservationClaim,
    LogObservationClaim,
    MetricChangeClaim,
    MetricObservationClaim,
    ProposedDiagnosis,
)
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import (
    Criticality,
    DependencyKind,
    HealthCheckType,
    HealthStatus,
    LogLevel,
    ServiceKind,
)
from sentinelops.domain.investigation import (
    AbstentionReason,
    ConfidenceBasis,
    FailureReason,
    InvestigationOutcome,
    InvestigationRecord,
    InvestigationResult,
    SignalAssessment,
)
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.simulation.run import simulate_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

INCIDENT = "INC-AB4B24"
LIVENESS, READINESS, DEPENDENCY = (
    HealthCheckType.LIVENESS,
    HealthCheckType.READINESS,
    HealthCheckType.DEPENDENCY,
)
HEALTHY, UNHEALTHY = HealthStatus.HEALTHY, HealthStatus.UNHEALTHY
REDIS = RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id="redis-cache")
S = SignalAssessment


# --- Fixtures ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def redis_output():
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    return simulate_cache_outage(scenario=scenario, topology=approved_topology())


@pytest.fixture(scope="module")
def store(redis_output) -> SealedEvidenceStore:
    return redis_output.store


@pytest.fixture(scope="module")
def topo() -> ServiceTopology:
    return approved_topology()


@pytest.fixture(scope="module")
def record(store, topo) -> InvestigationRecord:
    # Only the store, topology and incident ID go in.
    return investigate_incident(
        RulesInvestigationRequest(incident_id=INCIDENT), store=store, topology=topo
    )


def run(store, topology=None) -> InvestigationRecord:
    return investigate_incident(
        RulesInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=topology or approved_topology(),
    )


def raw_checks(store, service, check_type, target=None, status=None):
    return sorted(
        (
            c
            for c in store.health_checks
            if c.service_id == service
            and c.check_type is check_type
            and c.target_service_id == target
            and (status is None or c.status is status)
        ),
        key=lambda c: (c.timestamp, c.id),
    )


def hc_claim(item) -> HealthObservationClaim:
    """A claim restating a raw check exactly (built here, not by the investigator)."""

    return HealthObservationClaim(
        evidence_id=item.id,
        service_id=item.service_id,
        check_type=item.check_type,
        target_service_id=item.target_service_id,
        status=item.status,
    )


def validate(store, topo, *claims, root_cause=REDIS):
    return validate_diagnosis(
        ProposedDiagnosis(root_cause=root_cause, claims=claims), store=store, topology=topo
    )


def codes(report) -> list[str]:
    return [r.code.value for r in report.rejections]


# =========================================================================================
# Evidence validator
# =========================================================================================


def test_true_observations_are_accepted(store, topo):
    redis_down = raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[:2]
    caller_down = raw_checks(store, "order-service", DEPENDENCY, "redis-cache", UNHEALTHY)[:1]
    report = validate(store, topo, *map(hc_claim, redis_down + caller_down))

    assert report.verdict.value == "accepted"
    assert report.rejections == report.contradictions == ()
    assert report.valid_evidence_ids == tuple(sorted(c.id for c in redis_down + caller_down))
    assert report.coverage.model_dump() == {
        "cited_claims": 3,
        "unique_claims": 3,
        "duplicate_claims": 0,
        "valid_claims": 3,
        "rejected_claims": 0,
        "evidence_types": ("HC",),
        "service_ids": ("order-service", "redis-cache"),
    }


def test_a_valid_id_with_the_wrong_status_is_not_support(store, topo):
    healthy_before = raw_checks(store, "redis-cache", LIVENESS, status=HEALTHY)[0]
    down = raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0]
    claim = hc_claim(healthy_before).model_copy(update={"status": UNHEALTHY})
    report = validate(store, topo, hc_claim(down), claim)

    assert report.verdict.value == "rejected"
    (rejection,) = report.rejections
    assert (rejection.code.value, rejection.claim_index) == ("claim_not_supported", 1)
    assert "status" in rejection.message
    assert report.rejected_evidence_ids == (healthy_before.id,)
    assert report.valid_evidence_ids == (down.id,)


@pytest.mark.parametrize(
    "evidence_id,code",
    [
        ("INC-AB4B24-HC-9999", "unknown_evidence_id"),
        ("INC-AB4B24-LOG-0999", "unknown_evidence_id"),
        ("INC-000000-HC-0118", "foreign_incident_evidence"),
        ("INC-FFFFFF-MET-0001", "foreign_incident_evidence"),
    ],
)
def test_unknown_and_foreign_references_are_rejected_not_ignored(store, topo, evidence_id, code):
    down = raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0]
    forged = HealthObservationClaim(
        evidence_id=evidence_id, service_id="redis-cache", check_type=LIVENESS, status=UNHEALTHY
    )
    report = validate(store, topo, hc_claim(down), forged)

    assert report.verdict.value == "rejected"
    assert codes(report) == [code]
    assert report.rejections[0].evidence_ids == (evidence_id,)
    assert report.coverage.valid_claims == 1


def test_claim_type_must_match_the_evidence_type(store, topo):
    a_log = next(e for e in store.log_events if e.service_id == "order-service")
    claim = HealthObservationClaim(
        evidence_id=a_log.id, service_id="order-service", check_type=LIVENESS, status=UNHEALTHY
    )

    assert codes(validate(store, topo, claim)) == [
        "evidence_type_mismatch",
        "no_supporting_evidence",
    ]


def test_log_claims_check_level_error_type_and_attributes(store, topo):
    warning = next(
        e
        for e in sorted(store.log_events, key=lambda e: e.id)
        if e.service_id == "order-service" and e.error_type is not None
    )
    down = raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0]

    def claim(**changes):
        fields = {
            "evidence_id": warning.id,
            "service_id": "order-service",
            "level": LogLevel.WARNING,
            "error_type": "CacheUnavailableError",
            "attributes": (AttributeMatch(key="dependency", value="redis-cache"),),
        }
        return LogObservationClaim(**{**fields, **changes})

    assert codes(validate(store, topo, hc_claim(down), claim())) == []
    for bad, field in (
        (claim(error_type="DatabaseConnectionError"), "error type"),
        (claim(level=LogLevel.ERROR), "level"),
        (claim(attributes=(AttributeMatch(key="dependency", value="database"),)), "attribute"),
        (claim(attributes=(AttributeMatch(key="absent", value="x"),)), "attribute"),
        (claim(service_id="inventory-service"), "service"),
    ):
        report = validate(store, topo, hc_claim(down), bad)
        assert codes(report) == ["claim_not_supported"], field
        assert field in report.rejections[0].message


def _raw_series(store, service, metric):
    return [
        (s.id, s.values[metric])
        for s in sorted(store.metric_snapshots, key=lambda s: (s.timestamp, s.id))
        if s.service_id == service
    ]


def test_metric_claims_need_the_named_metric_and_exact_value(store, topo):
    down = hc_claim(raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0])
    (first_id, first_value), *_ = _raw_series(store, "order-service", MetricName.CACHE_HIT_RATIO)

    def claim(**changes):
        fields = {
            "evidence_id": first_id,
            "service_id": "order-service",
            "metric_name": MetricName.CACHE_HIT_RATIO,
            "value": first_value,
        }
        return MetricObservationClaim(**{**fields, **changes})

    assert first_value == 0.7
    assert codes(validate(store, topo, down, claim())) == []
    assert codes(validate(store, topo, down, claim(value=0.69))) == ["claim_not_supported"]
    # order-service does not report db_queries_per_s at all.
    report = validate(store, topo, down, claim(metric_name=MetricName.DB_QUERIES_PER_S))
    assert codes(report) == ["claim_not_supported"]
    assert "metric" in report.rejections[0].message


def test_metric_change_claims_check_order_and_direction(store, topo):
    down = hc_claim(raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0])
    series = _raw_series(store, "inventory-service", MetricName.CACHE_HIT_RATIO)
    before = next(i for i, v in series if v == 0.9)
    after = next(i for i, v in series if v == 0.0)

    def claim(baseline, later, direction):
        return MetricChangeClaim(
            baseline_evidence_id=baseline,
            evidence_id=later,
            service_id="inventory-service",
            metric_name=MetricName.CACHE_HIT_RATIO,
            direction=direction,
        )

    assert codes(validate(store, topo, down, claim(before, after, ChangeDirection.DECREASED))) == []
    assert codes(validate(store, topo, down, claim(before, after, ChangeDirection.INCREASED))) == [
        "claim_not_supported"
    ]
    reversed_order = validate(store, topo, down, claim(after, before, ChangeDirection.INCREASED))
    assert codes(reversed_order) == ["claim_not_supported"]
    assert "order" in reversed_order.rejections[0].message
    with pytest.raises(ValidationError):
        claim(before, before, ChangeDirection.DECREASED)


def test_healthy_cache_evidence_contradicts_an_outage_diagnosis(store, topo):
    down = raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0]
    up = raw_checks(store, "redis-cache", READINESS, status=HEALTHY)[0]
    report = validate(store, topo, hc_claim(down), hc_claim(up))

    assert codes(report) == ["claim_contradicts_diagnosis"]
    (contradiction,) = report.contradictions
    assert contradiction.contradicting_evidence_ids == (up.id,)


def test_a_same_time_disagreement_is_a_contradiction():
    same = _syn_at(5)
    store = seal(
        [
            check(1, "redis-cache", same, LIVENESS, UNHEALTHY),
            check(2, "redis-cache", same, LIVENESS, HEALTHY),
            check(3, "redis-cache", _syn_at(10), LIVENESS, UNHEALTHY),
        ]
    )
    claimed = HealthObservationClaim(
        evidence_id=f"{SYN}-HC-0001",
        service_id="redis-cache",
        check_type=LIVENESS,
        status=UNHEALTHY,
    )
    other = claimed.model_copy(update={"evidence_id": f"{SYN}-HC-0003"})
    report = validate(store, approved_topology(), claimed, other)

    assert codes(report) == ["contradicted_claim"]
    (contradiction,) = report.contradictions
    assert contradiction.claimed_evidence_ids == (f"{SYN}-HC-0001",)
    assert contradiction.contradicting_evidence_ids == (f"{SYN}-HC-0002",)
    assert report.valid_evidence_ids == (f"{SYN}-HC-0003",)


def test_conflicting_metric_snapshots_at_one_time_contradict():
    def snap(n, ratio):
        return MetricSnapshot(
            id=f"{SYN}-MET-{n:04d}",
            incident_id=SYN,
            service_id="order-service",
            timestamp=_syn_at(5),
            values={
                "request_rate_rps": 10.0,
                "error_rate": 0.0,
                "latency_p50_ms": 1.0,
                "latency_p99_ms": 2.0,
                "cache_hit_ratio": ratio,
                "cache_connection_errors_per_s": 0.0,
                "cache_fallback_requests_per_s": 0.0,
            },
        )

    store = seal(
        [snap(1, 0.0), snap(2, 0.8), check(1, "redis-cache", _syn_at(5), LIVENESS, UNHEALTHY)]
    )
    claim = MetricObservationClaim(
        evidence_id=f"{SYN}-MET-0001",
        service_id="order-service",
        metric_name=MetricName.CACHE_HIT_RATIO,
        value=0.0,
    )
    down = HealthObservationClaim(
        evidence_id=f"{SYN}-HC-0001",
        service_id="redis-cache",
        check_type=LIVENESS,
        status=UNHEALTHY,
    )
    report = validate(store, approved_topology(), down, claim)

    assert codes(report) == ["contradicted_claim"]
    assert report.contradictions[0].contradicting_evidence_ids == (f"{SYN}-MET-0002",)


def test_duplicates_are_counted_once_and_deterministically(store, topo):
    down = hc_claim(raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0])
    forged = down.model_copy(update={"evidence_id": "INC-AB4B24-HC-9999"})
    report = validate(store, topo, down, forged, down, forged, down)

    assert report.coverage.model_dump() == {
        "cited_claims": 5,
        "unique_claims": 2,
        "duplicate_claims": 3,
        "valid_claims": 1,
        "rejected_claims": 1,
        "evidence_types": ("HC",),
        "service_ids": ("redis-cache",),
    }
    assert [(r.code.value, r.claim_index) for r in report.rejections] == [
        ("unknown_evidence_id", 1)
    ]
    assert report == validate(store, topo, down, forged, down, forged, down)


def test_diagnosis_level_rejections(store, topo):
    down = hc_claim(raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0])
    a_log = next(e for e in store.log_events if e.error_type == "CacheUnavailableError")
    log_claim = LogObservationClaim(
        evidence_id=a_log.id,
        service_id=a_log.service_id,
        level=a_log.level,
        error_type=a_log.error_type,
    )

    assert codes(validate(store, topo)) == ["no_supporting_evidence"]
    # A cache outage needs an unhealthy observation of the cache itself.
    assert codes(validate(store, topo, log_claim)) == ["missing_category_signal"]
    # The component must exist and fit the category (§5.4).
    unknown = RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id="billing-cache")
    assert codes(validate(store, topo, down, root_cause=unknown))[0] == "unknown_component"
    wrong_kind = RootCause(category=RootCauseCategory.REDIS_OUTAGE, component_id="database")
    assert codes(validate(store, topo, down, root_cause=wrong_kind))[0] == "incompatible_component"


def test_evidence_must_concern_the_diagnosed_component(store, topo):
    # order-service has no dependents, so redis checks do not concern it.
    regression = RootCause(
        category=RootCauseCategory.APPLICATION_LATENCY_REGRESSION, component_id="order-service"
    )
    down = hc_claim(raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[0])

    assert codes(validate(store, topo, down, root_cause=regression))[0] == "unrelated_to_component"


def test_latency_regression_needs_healthy_checks_on_every_dependency(store, topo):
    # §5.4.1. At 10:00 every dependency check from order-service was healthy.
    regression = RootCause(
        category=RootCauseCategory.APPLICATION_LATENCY_REGRESSION, component_id="order-service"
    )
    first_round = {
        target: raw_checks(store, "order-service", DEPENDENCY, target)[0]
        for target in ("database", "inventory-service", "payment-service", "redis-cache")
    }
    all_four = [hc_claim(c) for c in first_round.values()]
    three = all_four[:-1]

    # S11 (BUG-014): healthy dependencies alone no longer suffice; a latency
    # regression also needs a valid latency increase, which this redis store
    # (no latency effects) cannot provide. Acceptance with latency evidence is
    # tested on the latency scenario in test_multi_fault_diagnostics.py.
    assert codes(validate(store, topo, *all_four, root_cause=regression)) == [
        "missing_category_signal"
    ]
    report = validate(store, topo, *three, root_cause=regression)
    assert codes(report) == ["missing_category_signal", "missing_dependency_health_evidence"]
    assert "redis-cache" in report.rejections[1].message


def test_validator_rejects_hidden_and_duck_typed_inputs(redis_output, store, topo):
    proposal = ProposedDiagnosis(root_cause=REDIS, claims=())
    for fake in (redis_output.ground_truth, redis_output, SimpleNamespace(**{"incident": 1})):
        with pytest.raises(TypeError, match="SealedEvidenceStore"):
            validate_diagnosis(proposal, store=fake, topology=topo)
    with pytest.raises(TypeError, match="ServiceTopology"):
        validate_diagnosis(proposal, store=store, topology=topo.model_dump())
    with pytest.raises(TypeError, match="ProposedDiagnosis"):
        validate_diagnosis(proposal.model_dump(), store=store, topology=topo)


# =========================================================================================
# Rules (pure functions) and the decision
# =========================================================================================


@pytest.mark.parametrize(
    "groups,propose,reason",
    [
        ({"component_health": S.SUPPORTS, "caller_dependency_checks": S.SUPPORTS}, True, None),
        ({"component_health": S.SUPPORTS}, False, "insufficient_evidence"),
        (
            {"component_health": S.SUPPORTS, "caller_dependency_checks": S.CONTRADICTS},
            False,
            "contradictory_evidence",
        ),
        (
            {"component_health": S.SUPPORTS, "caller_dependency_checks": S.MIXED},
            False,
            "contradictory_evidence",
        ),
        (
            {
                "component_health": S.SUPPORTS,
                "caller_dependency_checks": S.SUPPORTS,
                "caller_error_logs": S.SUPPORTS,
                "caller_cache_metrics": S.CONTRADICTS,
            },
            True,
            None,
        ),
        (
            {
                "component_health": S.SUPPORTS,
                "caller_dependency_checks": S.SUPPORTS,
                "caller_cache_metrics": S.CONTRADICTS,
            },
            False,
            "contradictory_evidence",
        ),
        (
            {"component_health": S.CONTRADICTS, "caller_error_logs": S.SUPPORTS},
            False,
            "insufficient_evidence",
        ),
        ({}, False, "insufficient_evidence"),
    ],
)
def test_decision_table(groups, propose, reason):
    full = {g: groups.get(g, S.NOT_OBSERVED) for g in rules.SIGNAL_GROUPS}
    decision = rules.decide(full)

    assert decision.propose is propose
    assert (decision.abstention_reason.value if decision.abstention_reason else None) == reason


@pytest.mark.parametrize(
    "supported,contradicting,unique,valid,expected",
    [
        (5, 0, 23, 23, 0.8333),  # 5/6
        (2, 0, 4, 4, 0.3333),  # 2/6
        (4, 1, 10, 10, 0.5333),  # 4/6 * 4/5
        (5, 0, 10, 8, 0.6667),  # 5/6 * 8/10
        (0, 0, 0, 0, 0.0),
    ],
)
def test_confidence_formula(supported, contradicting, unique, valid, expected):
    basis = ConfidenceBasis(
        signal_groups_total=5,
        supported_groups=supported,
        contradicting_groups=contradicting,
        unique_claims=unique,
        valid_claims=valid,
    )

    assert rules.confidence(basis) == expected


def test_more_rules_in_one_group_do_not_raise_confidence():
    # R4 and R5 share a group: two supporting metric rules count once.
    one = rules.group_assessments(
        [RuleFinding("R4", "x", "caller_cache_metrics", S.SUPPORTS, (), (), "d")]
    )
    two = rules.group_assessments(
        [
            RuleFinding("R4", "x", "caller_cache_metrics", S.SUPPORTS, (), (), "d"),
            RuleFinding("R5", "y", "caller_cache_metrics", S.SUPPORTS, (), (), "d"),
        ]
    )

    assert one == two
    mixed = rules.group_assessments(
        [
            RuleFinding("R4", "x", "caller_cache_metrics", S.SUPPORTS, (), (), "d"),
            RuleFinding("R5", "y", "caller_cache_metrics", S.CONTRADICTS, (), (), "d"),
        ]
    )
    assert mixed["caller_cache_metrics"] is S.MIXED
    assert set(mixed) == set(rules.SIGNAL_GROUPS)


# =========================================================================================
# The rules-v1 investigator on the real redis simulation
# =========================================================================================


def test_redis_outage_is_diagnosed_from_observable_evidence(redis_output, record):
    result = record.result

    assert result.outcome is InvestigationOutcome.DIAGNOSED
    assert result.root_cause == REDIS
    assert (result.abstention_reason, result.failure_reason) == (None, None)
    # Only now, after the run, is the hidden answer consulted.
    assert result.root_cause == redis_output.ground_truth.root_cause


def test_confidence_is_derived_from_the_evidence(record):
    result = record.result

    assert result.confidence_basis.model_dump() == {
        "signal_groups_total": 5,
        "supported_groups": 5,
        "contradicting_groups": 0,
        "unique_claims": 23,
        "valid_claims": 23,
    }
    assert result.confidence == 0.8333  # 5/6 x 23/23 x 5/5
    assert result.confidence < 1


def test_every_rule_supports_on_the_redis_store(record):
    evaluations = {e.rule_id: e for e in record.trace.rule_evaluations}

    assert list(evaluations) == ["R1", "R2", "R3", "R4", "R5", "R6"]
    assert {e.assessment for e in evaluations.values()} == {S.SUPPORTS}
    assert {e.component_id for e in evaluations.values()} == {"redis-cache"}
    assert all(e.contradicting_evidence_ids == () for e in evaluations.values())


def test_supporting_evidence_is_real_and_says_what_is_claimed(store, record):
    result, proposal = record.result, record.trace.proposed_diagnosis
    items = [store.get(i) for i in result.supporting_evidence_ids]

    assert len(items) == 24
    assert result.supporting_evidence_ids == record.trace.validation.valid_evidence_ids
    assert result.supporting_evidence_ids == proposal.cited_evidence_ids()
    # Independently of the validator: every health claim restates its check.
    for claim in proposal.claims:
        if isinstance(claim, HealthObservationClaim):
            assert claim == hc_claim(store.get(claim.evidence_id))
            assert claim.status is UNHEALTHY
    # The cited cache checks are the first unhealthy ones, from 10:30.
    cache_ids = [i.id for i in items if i.service_id == "redis-cache"]
    first_three = [c.id for c in raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[:3]]
    assert set(first_three) <= set(cache_ids)
    assert {i.service_id for i in items} == {
        "database",
        "inventory-service",
        "order-service",
        "redis-cache",
    }


def test_validation_accepted_every_claim(record):
    validation = record.trace.validation

    assert validation.verdict.value == "accepted"
    assert validation.rejections == validation.contradictions == ()
    assert validation.coverage.evidence_types == ("HC", "LOG", "MET")
    assert record.result.contradicting_evidence_ids == ()


def test_all_six_tools_are_actually_called(store, record):
    steps = record.trace.steps

    assert [s.tool_name for s in steps] == [
        "get_incident_details",
        "get_service_health",
        "inspect_dependencies",
        "get_service_health",
        "analyse_error_patterns",
        "query_service_logs",
        "get_service_metrics",
        "get_service_health",
        "analyse_error_patterns",
        "query_service_logs",
        "get_service_metrics",
        "get_service_metrics",
    ]
    services = [json.loads(s.input_json).get("service_id") for s in steps]
    assert services == [
        None,
        "redis-cache",
        "redis-cache",
        "inventory-service",
        "inventory-service",
        "inventory-service",
        "inventory-service",
        "order-service",
        "order-service",
        "order-service",
        "order-service",
        "database",
    ]
    known = set(store.evidence_ids)
    assert all(set(s.evidence_ids) <= known and s.error is None for s in steps)
    assert all(s.duration_ms is None for s in steps)
    # Every supporting item was returned by some tool call first.
    seen = {i for s in steps for i in s.evidence_ids}
    assert set(record.result.supporting_evidence_ids) <= seen


def test_trace_records_inputs_that_reproduce_the_tool_outputs(store, topo, record):
    # A trace step is a real call: replaying its input gives the same IDs.
    from sentinelops import diagnostics as d

    requests = {
        "get_service_health": d.ServiceHealthRequest,
        "query_service_logs": d.LogQueryRequest,
        "get_service_metrics": d.ServiceMetricsRequest,
        "inspect_dependencies": d.DependencyInspectionRequest,
        "analyse_error_patterns": d.ErrorPatternRequest,
    }
    for step in record.trace.steps[1:]:
        request = requests[step.tool_name].model_validate_json(step.input_json)
        output = getattr(d, step.tool_name)(request, store=store, topology=topo)
        ids = investigator_module._evidence_ids(output.model_dump())
        assert tuple(sorted(set(ids))) == step.evidence_ids


def test_repeated_and_independent_runs_are_identical(store, topo, record):
    again = run(store, topo)
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    fresh = simulate_cache_outage(scenario=scenario, topology=approved_topology()).store

    assert again.model_dump_json() == record.model_dump_json()
    assert run(fresh).model_dump_json() == record.model_dump_json()
    assert record.result.investigation_id == investigator_module.investigation_id(INCIDENT)


def test_the_store_is_not_modified(store, record):
    store.verify()
    assert store.fingerprint == STORE_FINGERPRINT


def _tokens(node: object) -> tuple[set[str], set[str]]:
    """(keys, string values) anywhere in a JSON tree."""

    keys: set[str] = set()
    values: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            keys.add(k)
            sub_keys, sub_values = _tokens(v)
            keys |= sub_keys
            values |= sub_values
    elif isinstance(node, list):
        for v in node:
            sub_keys, sub_values = _tokens(v)
            keys |= sub_keys
            values |= sub_values
    elif isinstance(node, str):
        values.add(node)
    return keys, values


def test_no_hidden_label_reaches_the_record(redis_output, store, record):
    text = record.model_dump_json()
    keys, values = _tokens(json.loads(text))

    for hidden in (SCENARIO_ID, GROUND_TRUTH_FINGERPRINT, store.fingerprint):
        assert hidden not in text
    assert values.isdisjoint(COMPONENT_ROLE_VALUES | EVIDENCE_ROLE_VALUES | EXPECTED_OUTCOME_VALUES)
    assert keys.isdisjoint(FORBIDDEN_PROPERTY_NAMES - {"root_cause"})
    # The hidden evidence roles are not mirrored as an evidence partition either.
    hidden_roles = redis_output.ground_truth.evidence_roles
    assert not {r.value for r in hidden_roles.values()} & values


# =========================================================================================
# Abstention, failure and ambiguity on synthetic stores
# =========================================================================================


def caller_snapshot(n, service, minute, hit, fallback):
    return MetricSnapshot(
        id=f"{SYN}-MET-{n:04d}",
        incident_id=SYN,
        service_id=service,
        timestamp=_syn_at(minute),
        values={
            "request_rate_rps": 100.0,
            "error_rate": 0.0,
            "latency_p50_ms": 10.0,
            "latency_p99_ms": 20.0,
            "cache_hit_ratio": hit,
            "cache_connection_errors_per_s": 0.0,
            "cache_fallback_requests_per_s": fallback,
        },
    )


def test_cache_down_alone_is_insufficient():
    store = seal([check(i, "redis-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in (1, 2, 3)])
    result = run(store).result

    assert result.outcome is InvestigationOutcome.ABSTAINED
    assert result.abstention_reason is AbstentionReason.INSUFFICIENT_EVIDENCE
    assert result.root_cause is None and result.confidence is None
    assert "no independent signal" in result.explanation
    assert result.supporting_evidence_ids == tuple(f"{SYN}-HC-{i:04d}" for i in (1, 2, 3))


def test_another_failure_category_is_not_forced_into_redis():
    # Database trouble, healthy cache. Before S11 rules-v1 abstained here; since S11
    # (ADR-019) it assesses databases when no cache anchors. Redis is still never
    # forced: R1 contradicts, and the diagnosis is the database's, with a confidence
    # that reflects the two of five signal groups actually observed.
    store = seal(
        [
            *[check(i, "database", _syn_at(5 * i), READINESS, UNHEALTHY) for i in (1, 2, 3)],
            *[
                log(
                    i,
                    "order-service",
                    _syn_at(5 * i),
                    LogLevel.ERROR,
                    error_type="DatabaseConnectionError",
                    attributes={"dependency": "database"},
                )
                for i in (1, 2, 3)
            ],
            check(4, "redis-cache", _syn_at(5), LIVENESS, HEALTHY),
        ]
    )
    record = run(store)

    assert record.result.outcome is InvestigationOutcome.DIAGNOSED
    assert record.result.root_cause == RootCause(
        category=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION, component_id="database"
    )
    assert record.result.confidence == 0.3333
    r1 = record.trace.rule_evaluations[0]
    assert (r1.rule_id, r1.assessment) == ("R1", S.CONTRADICTS)
    assert record.trace.proposed_diagnosis.root_cause.category is not (
        RootCauseCategory.REDIS_OUTAGE
    )
    assert record.trace.validation.verdict.value == "accepted"


def test_no_evidence_at_all_abstains():
    record = run(seal([]))

    assert record.result.abstention_reason is AbstentionReason.INSUFFICIENT_EVIDENCE
    assert record.trace.rule_evaluations[0].assessment is S.NOT_OBSERVED


def test_healthy_caller_checks_contradict_the_cache_checks():
    times = (1, 2, 3)
    store = seal(
        [
            *[check(i, "redis-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in times],
            *[
                check(10 + i, "order-service", _syn_at(5 * i), DEPENDENCY, HEALTHY, "redis-cache")
                for i in times
            ],
        ]
    )
    result = run(store).result

    assert result.outcome is InvestigationOutcome.ABSTAINED
    assert result.abstention_reason is AbstentionReason.CONTRADICTORY_EVIDENCE
    assert result.contradicting_evidence_ids == tuple(f"{SYN}-HC-{10 + i:04d}" for i in times)


def test_callers_disagreeing_with_each_other_is_mixed_and_abstains():
    times = (1, 2)
    store = seal(
        [
            *[check(i, "redis-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in times],
            *[
                check(10 + i, "order-service", _syn_at(5 * i), DEPENDENCY, UNHEALTHY, "redis-cache")
                for i in times
            ],
            *[
                check(
                    20 + i, "inventory-service", _syn_at(5 * i), DEPENDENCY, HEALTHY, "redis-cache"
                )
                for i in times
            ],
        ]
    )
    record = run(store)
    r2 = next(e for e in record.trace.rule_evaluations if e.rule_id == "R2")

    assert r2.assessment is S.MIXED
    assert record.result.abstention_reason is AbstentionReason.CONTRADICTORY_EVIDENCE


def test_minimal_corroboration_gives_a_low_confidence_diagnosis():
    times = (1, 2)
    store = seal(
        [
            *[check(i, "redis-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in times],
            *[
                check(10 + i, "order-service", _syn_at(5 * i), DEPENDENCY, UNHEALTHY, "redis-cache")
                for i in times
            ],
        ]
    )
    result = run(store).result

    assert result.outcome is InvestigationOutcome.DIAGNOSED
    assert result.root_cause == REDIS
    assert result.confidence == 0.3333  # 2 of 5 groups, smoothed: 2/6


def test_metrics_that_did_not_move_count_against_the_hypothesis():
    store = seal(
        [
            *[check(i, "redis-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in (2, 3)],
            *[
                check(10 + i, "order-service", _syn_at(5 * i), DEPENDENCY, UNHEALTHY, "redis-cache")
                for i in (2, 3)
            ],
            *[
                log(
                    i,
                    "order-service",
                    _syn_at(5 * i),
                    error_type="CacheUnavailableError",
                    attributes={"dependency": "redis-cache"},
                )
                for i in (2, 3)
            ],
            caller_snapshot(1, "order-service", 5, 0.7, 0.0),  # before
            caller_snapshot(2, "order-service", 10, 0.7, 0.0),  # during, unchanged
        ]
    )
    record = run(store)
    groups = {e.rule_id: e.assessment for e in record.trace.rule_evaluations}

    assert groups["R4"] is S.CONTRADICTS and groups["R5"] is S.CONTRADICTS
    # 3 groups support (health, callers, logs), 1 contradicts: still diagnosed,
    # with the contradiction priced in: 3/6 x 3/4.
    assert record.result.outcome is InvestigationOutcome.DIAGNOSED
    assert record.result.confidence == 0.375
    assert record.result.contradicting_evidence_ids == (f"{SYN}-MET-0001", f"{SYN}-MET-0002")


def test_two_unhealthy_caches_are_ambiguous():
    services = (
        *approved_services(),
        Service(id="session-cache", display_name="Sessions", kind=ServiceKind.CACHE),
    )
    edges = (
        *approved_dependencies(),
        Dependency(
            source_id="order-service",
            target_id="session-cache",
            kind=DependencyKind.CACHE,
            criticality=Criticality.SOFT,
        ),
    )
    topology = ServiceTopology(services=services, dependencies=edges)
    store = seal(
        [
            *[check(i, "redis-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in (1, 2)],
            *[check(10 + i, "session-cache", _syn_at(5 * i), LIVENESS, UNHEALTHY) for i in (1, 2)],
        ],
        topology=topology,
    )
    record = run(store, topology)

    assert record.result.abstention_reason is AbstentionReason.CONTRADICTORY_EVIDENCE
    assert "several caches" in record.result.explanation
    assert {e.component_id for e in record.trace.rule_evaluations} == {
        "redis-cache",
        "session-cache",
    }


def test_a_tampered_proposal_fails_validation_and_stays_auditable(store, topo, monkeypatch):
    # Inject a forged claim through R3, as a broken or compromised rule would.
    real = rules.caller_cache_error_logs

    def forging(*args):
        finding = real(*args)
        forged = LogObservationClaim(
            evidence_id="INC-AB4B24-LOG-9999",
            service_id="order-service",
            level=LogLevel.WARNING,
            error_type="CacheUnavailableError",
        )
        return RuleFinding(
            finding.rule_id,
            finding.rule_name,
            finding.signal_group,
            finding.assessment,
            (*finding.claims, forged),
            finding.contradicting_ids,
            finding.detail,
        )

    monkeypatch.setattr(rules, "caller_cache_error_logs", forging)
    record = run(store, topo)
    result, trace = record.result, record.trace

    # R2 (ADR-011): failed / validation_rejected, never abstained, no root cause.
    assert result.outcome is InvestigationOutcome.FAILED
    assert result.failure_reason is FailureReason.VALIDATION_REJECTED
    assert result.root_cause is None and result.confidence is None
    assert trace.proposed_diagnosis.root_cause == REDIS
    assert trace.validation.verdict.value == "rejected"
    assert [(r.code.value, r.evidence_ids) for r in trace.validation.rejections] == [
        ("unknown_evidence_id", ("INC-AB4B24-LOG-9999",))
    ]
    assert "INC-AB4B24-LOG-9999" not in result.supporting_evidence_ids


def test_a_tool_error_fails_the_run_immediately(store, topo, monkeypatch):
    def broken(request, **kwargs):
        raise DiagnosticError("simulated tool failure")

    monkeypatch.setattr(investigator_module, "get_service_metrics", broken)
    record = run(store, topo)

    assert record.result.outcome is InvestigationOutcome.FAILED
    assert record.result.failure_reason is FailureReason.TOOL_ERROR
    last = record.trace.steps[-1]
    assert last.tool_name == "get_service_metrics"
    assert last.error == "DiagnosticError: simulated tool failure"
    assert record.trace.proposed_diagnosis is None


# =========================================================================================
# Contracts, entry points, isolation
# =========================================================================================


def test_entry_point_rejects_hidden_inputs(redis_output, store, topo):
    request = RulesInvestigationRequest(incident_id=INCIDENT)
    for fake in (redis_output.ground_truth, redis_output, store.observable, SimpleNamespace()):
        with pytest.raises(TypeError, match="SealedEvidenceStore"):
            investigate_incident(request, store=fake, topology=topo)
    with pytest.raises(TypeError, match="ServiceTopology"):
        investigate_incident(request, store=store, topology=redis_output.ground_truth)
    with pytest.raises(TypeError, match="request must be"):
        investigate_incident({"incident_id": INCIDENT}, store=store, topology=topo)
    with pytest.raises(IncidentMismatchError):
        investigate_incident(
            RulesInvestigationRequest(incident_id="INC-000000"), store=store, topology=topo
        )


def test_a_topology_not_covering_the_store_is_rejected(store):
    services = tuple(s for s in approved_services() if s.id != "redis-cache")
    edges = tuple(d for d in approved_dependencies() if d.target_id != "redis-cache")

    with pytest.raises(TopologyMismatchError):
        run(store, ServiceTopology(services=services, dependencies=edges))


def test_signatures_admit_no_expected_answer():
    # T4: nothing but the request, the store and the topology can be passed in.
    for function, request in (
        (investigate_incident, RulesInvestigationRequest),
        (validate_diagnosis, ProposedDiagnosis),
    ):
        hints = get_type_hints(function)
        hints.pop("return")
        first = "request" if function is investigate_incident else "proposal"
        if function is validate_diagnosis:
            # S9: the IDs the investigator saw; never labels.
            assert hints.pop("observed_evidence_ids") == frozenset[str] | None
        assert hints == {first: request, "store": SealedEvidenceStore, "topology": ServiceTopology}


NOT_DIAGNOSED = {"root_cause": None, "confidence": None, "confidence_basis": None}


@pytest.mark.parametrize(
    "fields,message",
    [
        ({"root_cause": None}, "root_cause is present iff"),
        ({"outcome": "abstained", **NOT_DIAGNOSED}, "abstention_reason is present iff"),
        ({"outcome": "failed", **NOT_DIAGNOSED}, "failure_reason is present iff"),
        (
            {
                "outcome": "abstained",
                "abstention_reason": "insufficient_evidence",
                "root_cause": None,
            },
            "confidence and its basis",
        ),
        ({"confidence": None}, "confidence and its basis"),
        (
            {"supporting_evidence_ids": ["INC-AB4B24-HC-0119", "INC-AB4B24-HC-0118"]},
            "sorted and without repeats",
        ),
    ],
)
def test_result_invariants(record, fields, message):
    # Each case breaks exactly one invariant of a real result.
    data = json.loads(record.result.model_dump_json())
    data.update(fields)

    with pytest.raises(ValidationError, match=message):
        InvestigationResult.model_validate_json(json.dumps(data))


def test_record_invariants(record):
    data = json.loads(record.model_dump_json())
    data["trace"]["final_outcome"] = "abstained"
    with pytest.raises(ValidationError, match="final_outcome"):
        InvestigationRecord.model_validate_json(json.dumps(data))

    data = json.loads(record.model_dump_json())
    data["result"]["root_cause"]["component_id"] = "database"
    with pytest.raises(ValidationError, match="accepted proposal"):
        InvestigationRecord.model_validate_json(json.dumps(data))

    data = json.loads(record.model_dump_json())
    data["trace"]["validation"] = None
    data["trace"]["proposed_diagnosis"] = None
    with pytest.raises(ValidationError):
        InvestigationRecord.model_validate_json(json.dumps(data))

    assert InvestigationRecord.model_validate_json(record.model_dump_json()) == record


_T10_SCRIPT = """
import sys
sys.path.insert(0, sys.argv[1])
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import load_sealed_store
from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident

topology_json, data = sys.stdin.buffer.read().split(b"\\n", 1)
topology = ServiceTopology.model_validate_json(topology_json)
store = load_sealed_store(data, topology=topology)
record = investigate_incident(
    RulesInvestigationRequest(incident_id=store.incident.id), store=store, topology=topology
)
store.verify()
result = record.result
print(result.outcome.value, result.root_cause.component_id, result.confidence)
forbidden = (
    "sentinelops.simulation", "sentinelops.evaluation", "sentinelops.api",
    "sentinelops.investigation", "langgraph", "langchain", "fastapi", "ollama", "httpx",
)
print(sorted(m for m in sys.modules if m.startswith(forbidden)))
"""


def test_investigator_runs_without_hidden_or_framework_modules(store, topo):
    payload = topo.model_dump_json().encode() + b"\n" + store.canonical_bytes()

    result = subprocess.run(
        [sys.executable, "-c", _T10_SCRIPT, str(BACKEND_DIR / "src")],
        input=payload,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        check=True,
    )

    assert result.stdout.decode().splitlines() == ["diagnosed redis-cache 0.8333", "[]"]


def test_window_shift_does_not_change_the_answer_shape():
    # The rules use relative time only: the same pattern later in the window
    # gives the same outcome and confidence.
    def store_at(offset):
        return seal(
            [
                *[
                    check(i, "redis-cache", _syn_at(offset + 5 * i), LIVENESS, UNHEALTHY)
                    for i in (1, 2)
                ],
                *[
                    check(
                        10 + i,
                        "order-service",
                        _syn_at(offset + 5 * i),
                        DEPENDENCY,
                        UNHEALTHY,
                        "redis-cache",
                    )
                    for i in (1, 2)
                ],
            ]
        )

    early, late = run(store_at(0)).result, run(store_at(30)).result
    assert early.outcome is late.outcome is InvestigationOutcome.DIAGNOSED
    assert early.confidence == late.confidence


def test_a_single_unhealthy_check_is_not_an_outage():
    # One blip is not repeated evidence (MIN_REPEATED), however loud the callers are.
    store = seal(
        [
            check(1, "redis-cache", _syn_at(5), LIVENESS, UNHEALTHY),
            check(2, "redis-cache", _syn_at(10), LIVENESS, HEALTHY),
            *[
                check(10 + i, "order-service", _syn_at(5 * i), DEPENDENCY, UNHEALTHY, "redis-cache")
                for i in (1, 2, 3)
            ],
        ]
    )
    record = run(store)
    r1 = record.trace.rule_evaluations[0]  # S11: the other families follow, unanchored

    assert r1.rule_id == "R1"
    assert r1.assessment is S.NEUTRAL
    assert "1 unhealthy check of 2" in r1.detail
    assert record.result.abstention_reason is AbstentionReason.INSUFFICIENT_EVIDENCE


def test_observed_ids_reject_guessed_but_real_evidence(store, topo):
    # S9: an existing ID the investigator was never shown is not evidence.
    shown, guessed = raw_checks(store, "redis-cache", LIVENESS, status=UNHEALTHY)[:2]
    claims = (hc_claim(shown), hc_claim(guessed))
    proposal = ProposedDiagnosis(root_cause=REDIS, claims=claims)

    unchecked = validate_diagnosis(proposal, store=store, topology=topo)
    checked = validate_diagnosis(
        proposal, store=store, topology=topo, observed_evidence_ids=frozenset({shown.id})
    )

    assert codes(unchecked) == []
    assert [(r.code.value, r.evidence_ids) for r in checked.rejections] == [
        ("evidence_not_observed", (guessed.id,))
    ]
    # Invented IDs still report as unknown, not as unobserved.
    forged = hc_claim(shown).model_copy(update={"evidence_id": "INC-AB4B24-HC-9999"})
    report = validate_diagnosis(
        ProposedDiagnosis(root_cause=REDIS, claims=(hc_claim(shown), forged)),
        store=store,
        topology=topo,
        observed_evidence_ids=frozenset({shown.id}),
    )
    assert codes(report) == ["unknown_evidence_id"]
    with pytest.raises(TypeError, match="frozenset"):
        validate_diagnosis(proposal, store=store, topology=topo, observed_evidence_ids={shown.id})
