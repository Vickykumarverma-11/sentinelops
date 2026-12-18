"""S11 (ADR-019): rules R7-R22, arbitration and rules-guided candidates on the new stores."""

from types import SimpleNamespace

import pytest
from conftest import approved_topology
from pydantic import ValidationError
from test_diagnostics import SCENARIOS_DIR, _syn_at, check, seal
from test_guided_investigator import analysis_of

from sentinelops.diagnostics import RulesInvestigationRequest, fault_rules, investigate_incident
from sentinelops.diagnostics import investigator as rules_investigator
from sentinelops.diagnostics.fault_evaluation import FaultCandidate, arbitrate
from sentinelops.diagnostics.health import ServiceHealthRequest, get_service_health
from sentinelops.diagnostics.rules import RuleFinding, S
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.investigation import CandidateAnalysis, competing_candidates
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.investigation.graph import _fault_groups
from sentinelops.simulation.run import simulate_scenario
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

EXPECTED = {  # scenario: (category, component)
    "database-connection-exhaustion-01": ("database_connection_exhaustion", "database"),
    "application-latency-regression-01": ("application_latency_regression", "inventory-service"),
    "payment-service-failure-01": ("payment_service_failure", "payment-service"),
    "redis-outage-protected-fallback-01": ("redis_outage", "redis-cache"),
}


@pytest.fixture(scope="module")
def stores():
    registry = load_scenarios(SCENARIOS_DIR, ScenarioRegistry())
    return {
        sid: simulate_scenario(scenario=registry.get(sid), topology=approved_topology()).store
        for sid in EXPECTED
    }


def rules(store):
    return investigate_incident(
        RulesInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
    )


@pytest.mark.parametrize("sid", sorted(EXPECTED))
def test_rules_diagnose_every_category_with_validated_evidence(stores, sid):
    # Contract (S8, ADR-019): a diagnosis names the right root cause, every claim passed
    # the validator, and at least two independent signal groups support it (the anchor
    # alone never diagnoses). Exact scores and step counts are not pinned here.
    category, component = EXPECTED[sid]
    record = rules(stores[sid])
    result = record.result
    assert result.outcome.value == "diagnosed"
    assert (result.root_cause.category.value, result.root_cause.component_id) == (
        category,
        component,
    )
    assert record.trace.validation.verdict.value == "accepted"
    assert record.trace.validation.rejections == ()
    assert result.confidence_basis.supported_groups >= 2
    assert result.confidence_basis.contradicting_groups == 0
    assert 0 < result.confidence <= 1


def test_redis_store_runs_only_the_cache_rules(stores):
    record = rules(stores["redis-outage-protected-fallback-01"])
    assert {e.rule_id for e in record.trace.rule_evaluations} <= {f"R{i}" for i in range(1, 7)}


def test_symptomatic_candidates_are_contradicted_on_the_database_store(stores):
    record = rules(stores["database-connection-exhaustion-01"])
    by_rule = {
        (e.component_id, e.rule_id): e.assessment.value for e in record.trace.rule_evaluations
    }
    assert by_rule[("inventory-service", "R22")] == "contradicts"  # errors rose too: not latency
    assert by_rule[("payment-service", "R14")] == "contradicts"  # only attributed errors
    assert by_rule[("payment-service", "R15")] == "contradicts"  # its database check fails


def test_guided_candidates_single_out_one_proposal(stores):
    bundles = analysis_of(stores["database-connection-exhaustion-01"])
    proposing = [b for b in bundles if b.rules_decision == "diagnosis"]
    assert [b.root_cause.component_id for b in proposing] == ["database"]
    assert len(bundles) == 4
    redis_only = analysis_of(stores["redis-outage-protected-fallback-01"])
    assert [b.candidate_id for b in redis_only] == ["C1"]


# --- S11 audit M3: branches the scenario stores never reach ----------------------------------

DB_CAT = RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION
LAT_CAT = RootCauseCategory.APPLICATION_LATENCY_REGRESSION


def _corroborated(category, component, groups):
    """A candidate whose anchor and one more group support, nothing contradicts."""

    findings = tuple(
        RuleFinding(
            f"R{7 + n}",
            f"rule_{chr(97 + n)}",
            group,
            S.SUPPORTS if n < 2 else S.NEUTRAL,
            (),
            (),
            "x",
        )
        for n, group in enumerate(groups)
    )
    return FaultCandidate(RootCause(category=category, component_id=component), findings)


def test_arbitration_tie_is_never_resolved_by_order():
    database = _corroborated(DB_CAT, "database", fault_rules.DATABASE_GROUPS)
    latency = _corroborated(LAT_CAT, "inventory-service", fault_rules.LATENCY_GROUPS)
    assert database.decision().propose and latency.decision().propose

    for order in ([database, latency], [latency, database]):
        chosen, why = arbitrate(order)
        assert chosen is None
        assert why == "several candidates are each corroborated"
    assert arbitrate([latency])[0] is latency


def test_a_tie_makes_rules_v1_abstain_as_contradictory(monkeypatch):
    # No cache anchors on an empty synthetic store, so the S11 families run; they are
    # replaced by two corroborated candidates to reach the tie through the investigator.
    tie = [
        _corroborated(DB_CAT, "database", fault_rules.DATABASE_GROUPS),
        _corroborated(LAT_CAT, "inventory-service", fault_rules.LATENCY_GROUPS),
    ]
    monkeypatch.setattr(rules_investigator, "evaluate_fault_candidates", lambda *a: tie)
    record = rules(seal([]))

    assert record.result.outcome.value == "abstained"
    assert record.result.abstention_reason.value == "contradictory_evidence"
    assert record.result.root_cause is None
    assert record.trace.proposed_diagnosis is None
    assert "several candidates are each corroborated" in record.result.explanation


def test_r7_is_mixed_when_the_database_is_down_not_exhausted():
    # Readiness and liveness both repeatedly unhealthy: a database that is down, which
    # an exhausted pool (liveness healthy, §3.4) is not. R7 must not anchor.
    store = seal(
        [
            *[
                check(
                    i, "database", _syn_at(5 * i), HealthCheckType.READINESS, HealthStatus.UNHEALTHY
                )
                for i in (1, 2, 3)
            ],
            *[
                check(
                    10 + i,
                    "database",
                    _syn_at(5 * i),
                    HealthCheckType.LIVENESS,
                    HealthStatus.UNHEALTHY,
                )
                for i in (1, 2, 3)
            ],
        ]
    )
    record = rules(store)
    r7 = [e for e in record.trace.rule_evaluations if e.rule_id == "R7"]

    assert [e.assessment for e in r7] == [S.MIXED]
    assert len(r7[0].contradicting_evidence_ids) == 3  # the liveness checks, cited
    assert not [e for e in record.trace.rule_evaluations if e.rule_id in ("R8", "R9")]
    assert record.result.outcome.value == "abstained"
    assert record.result.root_cause is None


def test_r7_supports_when_only_readiness_fails():
    store = seal(
        [
            check(i, "database", _syn_at(5 * i), HealthCheckType.READINESS, HealthStatus.UNHEALTHY)
            for i in (1, 2, 3)
        ]
    )
    report = get_service_health(
        ServiceHealthRequest(incident_id=store.incident.id, service_id="database"),
        store=store,
        topology=approved_topology(),
    )
    finding, period = fault_rules.database_readiness_unhealthy(report)
    assert finding.assessment is S.SUPPORTS
    assert (period.start, period.end) == (_syn_at(5), _syn_at(15))


def test_competing_counts_proposals_for_non_cache_and_anchors_for_caches(stores):
    bundles = analysis_of(stores["database-connection-exhaustion-01"])
    by_category = {b.root_cause.category: b for b in bundles}
    redis = by_category[RootCauseCategory.REDIS_OUTAGE]
    database = by_category[DB_CAT]
    latency = by_category[LAT_CAT]

    # Three non-cache candidates are anchored, but only the database one proposes: no tie.
    assert sum(b.anchored for b in bundles) == 3
    assert competing_candidates(bundles) is False

    proposing = latency.model_copy(
        update={"rules_decision": "diagnosis", "rules_abstention_reason": None}
    )
    assert competing_candidates([database, proposing]) is True
    # Cache rule unchanged: two anchored caches compete, proposals or not.
    anchored_cache = redis.model_copy(update={"anchored": True})
    assert competing_candidates([anchored_cache, anchored_cache]) is True
    assert competing_candidates([anchored_cache, database]) is False

    renumbered = [
        b.model_copy(update={"candidate_id": f"C{n}"})
        for n, b in enumerate([database, proposing], start=1)
    ]
    with pytest.raises(ValidationError, match="competing means"):
        CandidateAnalysis(
            candidates=tuple(renumbered), competing=False, records_examined=10, records_presented=1
        )


def test_fault_groups_map_evidence_to_the_bundles_own_groups(stores):
    bundles = analysis_of(stores["database-connection-exhaustion-01"])
    database = next(b for b in bundles if b.root_cause.category is DB_CAT)

    def state(root_cause):
        return SimpleNamespace(
            proposal=SimpleNamespace(root_cause=root_cause),
            candidate_analysis=SimpleNamespace(candidates=bundles),
        )

    groups, by_id = _fault_groups(state(database.root_cause))
    assert groups == list(fault_rules.DATABASE_GROUPS)
    for fact in database.supporting:  # every supporting ID counts for its fact's group
        for evidence_id in fact.evidence_ids():
            assert by_id[evidence_id] in groups
    assert set(by_id.values()) <= set(groups)
    # Redis keeps the S8 mapping: the helper declines.
    redis = next(b for b in bundles if b.root_cause.category is RootCauseCategory.REDIS_OUTAGE)
    assert _fault_groups(state(redis.root_cause)) is None
