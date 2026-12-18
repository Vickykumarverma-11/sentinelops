"""S11 audit H1: the validator's healthy-check rules are time-aware.

The audit showed the validator accepting wrong diagnoses built only from true
records: a healthy dependency check from before the fault was taken as
evidence that the dependency was healthy during it. Conversely, a true
pre-fault healthy readiness check rejected a correct database diagnosis.

Onsets never come from GroundTruth or labels. For payment and latency the onset
is the earliest valid signal claim (leaving one out only makes the rule
stricter). For the database it is the earliest unhealthy readiness or
dependency record in the sealed store, so it cannot be moved by leaving out
records. Most tests build claims from real records of the simulated stores.
"""

from datetime import UTC, datetime

import pytest
from conftest import approved_topology
from test_diagnostics import SCENARIOS_DIR, _syn_at, check, seal

from sentinelops.diagnostics.validator import validate_diagnosis
from sentinelops.domain.claims import (
    ChangeDirection,
    HealthObservationClaim,
    MetricChangeClaim,
    ProposedDiagnosis,
)
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.root_cause import RootCause, RootCauseCategory
from sentinelops.simulation.run import simulate_scenario
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

DB_ONSET = datetime(2026, 12, 3, 10, 20, tzinfo=UTC)
LATENCY_ONSET = datetime(2026, 12, 3, 10, 25, tzinfo=UTC)
PAYMENT_ONSET = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
DEPENDENCY, READINESS = HealthCheckType.DEPENDENCY, HealthCheckType.READINESS
HEALTHY, UNHEALTHY = HealthStatus.HEALTHY, HealthStatus.UNHEALTHY


@pytest.fixture(scope="module")
def stores():
    registry = load_scenarios(SCENARIOS_DIR, ScenarioRegistry())
    return {
        name: simulate_scenario(scenario=registry.get(sid), topology=approved_topology()).store
        for name, sid in (
            ("db", "database-connection-exhaustion-01"),
            ("latency", "application-latency-regression-01"),
            ("payment", "payment-service-failure-01"),
            ("redis", "redis-outage-protected-fallback-01"),
        )
    }


def at(hour, minute):
    return datetime(2026, 12, 3, hour, minute, tzinfo=UTC)


def health(store, service, check_type, target, when, status):
    (check,) = [
        h
        for h in store.health_checks
        if h.service_id == service
        and h.check_type is check_type
        and h.target_service_id == target
        and h.timestamp == when
    ]
    assert check.status is status  # the claim is true: only its timing is at issue
    return HealthObservationClaim(
        evidence_id=check.id,
        service_id=service,
        check_type=check_type,
        target_service_id=target,
        status=status,
    )


def increase(store, service, metric, before, after):
    def snap(when):
        (s,) = [
            m
            for m in store.metric_snapshots
            if m.service_id == service and m.timestamp == when and metric in m.values
        ]
        return s

    earlier, later = snap(before), snap(after)
    assert later.values[metric] > earlier.values[metric]
    return MetricChangeClaim(
        baseline_evidence_id=earlier.id,
        evidence_id=later.id,
        service_id=service,
        metric_name=metric,
        direction=ChangeDirection.INCREASED,
    )


def validate(store, category, component, *claims):
    proposal = ProposedDiagnosis(
        root_cause=RootCause(category=category, component_id=component), claims=claims
    )
    return validate_diagnosis(proposal, store=store, topology=approved_topology())


def codes(report):
    return [r.code.value for r in report.rejections]


# --- the three audit cases ---------------------------------------------------------------


def test_audit_case_1_wrong_payment_diagnosis_with_a_pre_onset_check_is_rejected(stores):
    store = stores["db"]  # the truth is database exhaustion
    stale = health(store, "payment-service", DEPENDENCY, "database", at(10, 0), HEALTHY)
    report = validate(
        store,
        RootCauseCategory.PAYMENT_SERVICE_FAILURE,
        "payment-service",
        increase(store, "payment-service", MetricName.ERROR_RATE, at(10, 15), at(10, 30)),
        stale,
    )

    assert report.verdict.value == "rejected"
    assert codes(report) == ["missing_dependency_health_evidence"]
    (rejection,) = report.rejections
    assert rejection.evidence_ids == (stale.evidence_id,)  # named, not silently ignored
    assert "before the onset" in rejection.message


def test_audit_case_2_wrong_latency_diagnosis_with_pre_onset_checks_is_rejected(stores):
    store = stores["db"]
    report = validate(
        store,
        RootCauseCategory.APPLICATION_LATENCY_REGRESSION,
        "inventory-service",
        increase(store, "inventory-service", MetricName.LATENCY_P99_MS, at(10, 15), at(10, 30)),
        health(store, "inventory-service", DEPENDENCY, "database", at(10, 0), HEALTHY),
        health(store, "inventory-service", DEPENDENCY, "redis-cache", at(10, 0), HEALTHY),
    )

    assert report.verdict.value == "rejected"
    assert codes(report) == ["missing_dependency_health_evidence"]


def test_audit_case_3_correct_database_diagnosis_with_a_pre_fault_healthy_check_passes(stores):
    store = stores["db"]
    before = health(store, "database", READINESS, None, at(10, 15), HEALTHY)
    during = health(store, "database", READINESS, None, DB_ONSET, UNHEALTHY)
    report = validate(
        store,
        RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION,
        "database",
        during,
        before,
    )

    assert report.verdict.value == "accepted"
    assert report.contradictions == ()
    # The pre-fault observation is true and stays valid evidence.
    assert before.evidence_id in report.valid_evidence_ids


# --- boundaries of the temporal rule ---------------------------------------------------------


def _db_claim(item):
    return HealthObservationClaim(
        evidence_id=item.id,
        service_id=item.service_id,
        check_type=item.check_type,
        target_service_id=item.target_service_id,
        status=item.status,
    )


def test_database_contradictions_apply_only_from_the_onset():
    # A synthetic store whose database recovers: healthy at 5, unhealthy at 10 and 15,
    # healthy again at 20 (readiness), plus a caller's healthy check on it at 25.
    items = [
        check(1, "database", _syn_at(5), READINESS, HEALTHY),
        check(2, "database", _syn_at(10), READINESS, UNHEALTHY),
        check(3, "database", _syn_at(15), READINESS, UNHEALTHY),
        check(4, "database", _syn_at(20), READINESS, HEALTHY),
        check(5, "order-service", _syn_at(25), DEPENDENCY, HEALTHY, "database"),
    ]
    store = seal(items)
    before, onset, later_bad, after, caller_after = (_db_claim(i) for i in items)
    category = RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION

    # Before the earliest unhealthy claim: true, valid, no contradiction.
    ok = validate(store, category, "database", onset, later_bad, before)
    assert ok.verdict.value == "accepted" and ok.contradictions == ()

    # At or after it: each healthy claim contradicts and is rejected individually.
    bad = validate(store, category, "database", onset, after, caller_after)
    assert codes(bad) == ["claim_contradicts_diagnosis", "claim_contradicts_diagnosis"]
    assert {c.claimed_evidence_ids for c in bad.contradictions} == {
        (after.evidence_id,),
        (caller_after.evidence_id,),
    }
    assert after.evidence_id in bad.rejected_evidence_ids
    assert onset.evidence_id in bad.valid_evidence_ids

    # The healthy check at 5 is before the store's first unhealthy record (10), so it
    # stays harmless whichever unhealthy record is cited.
    assert validate(store, category, "database", later_bad, before).verdict.value == "accepted"


def test_without_an_unhealthy_claim_every_healthy_database_claim_contradicts(stores):
    store = stores["db"]
    healthy_only = health(store, "database", READINESS, None, at(10, 15), HEALTHY)
    report = validate(
        store, RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION, "database", healthy_only
    )

    # No onset can be read from the claims, so the S11 rule applies unchanged.
    assert "claim_contradicts_diagnosis" in codes(report)
    assert report.contradictions[0].claimed_evidence_ids == (healthy_only.evidence_id,)


def test_a_correct_payment_diagnosis_needs_checks_from_the_onset_on(stores):
    store = stores["payment"]
    failure = increase(store, "payment-service", MetricName.ERROR_RATE, at(10, 25), PAYMENT_ONSET)
    after = health(store, "payment-service", DEPENDENCY, "database", PAYMENT_ONSET, HEALTHY)
    stale = health(store, "payment-service", DEPENDENCY, "database", at(10, 25), HEALTHY)
    category = RootCauseCategory.PAYMENT_SERVICE_FAILURE

    assert validate(store, category, "payment-service", failure, after).verdict.value == "accepted"
    rejected = validate(store, category, "payment-service", failure, stale)
    assert codes(rejected) == ["missing_dependency_health_evidence"]


def test_a_correct_latency_diagnosis_needs_checks_from_the_onset_on(stores):
    store = stores["latency"]
    slower = increase(
        store, "inventory-service", MetricName.LATENCY_P99_MS, at(10, 20), LATENCY_ONSET
    )
    category = RootCauseCategory.APPLICATION_LATENCY_REGRESSION

    def checks(when):
        return [
            health(store, "inventory-service", DEPENDENCY, target, when, HEALTHY)
            for target in ("database", "redis-cache")
        ]

    accepted = validate(store, category, "inventory-service", slower, *checks(LATENCY_ONSET))
    assert accepted.verdict.value == "accepted"
    stale = validate(store, category, "inventory-service", slower, *checks(at(10, 20)))
    assert codes(stale) == ["missing_dependency_health_evidence"]
    mixed = validate(
        store,
        category,
        "inventory-service",
        slower,
        checks(LATENCY_ONSET)[0],  # database: after the onset
        checks(at(10, 20))[1],  # redis-cache: only before it
    )
    assert codes(mixed) == ["missing_dependency_health_evidence"]
    assert "redis-cache" in mixed.rejections[0].message
    assert "'database'" not in mixed.rejections[0].message


def test_redis_keeps_its_time_independent_contradiction_rule(stores):
    # Preserved on purpose (audit requirement 4): any healthy cache claim contradicts a
    # redis outage, before or during the outage, exactly as in S8.
    store = stores["redis"]
    first_unhealthy = min(
        h.timestamp
        for h in store.health_checks
        if h.service_id == "redis-cache" and h.status is UNHEALTHY
    )
    healthy_before = next(
        h
        for h in store.health_checks
        if h.service_id == "redis-cache"
        and h.check_type is HealthCheckType.LIVENESS
        and h.status is HEALTHY
        and h.timestamp < first_unhealthy
    )
    unhealthy = next(
        h
        for h in store.health_checks
        if h.service_id == "redis-cache"
        and h.check_type is HealthCheckType.LIVENESS
        and h.status is UNHEALTHY
    )
    claims = [
        HealthObservationClaim(
            evidence_id=h.id,
            service_id="redis-cache",
            check_type=HealthCheckType.LIVENESS,
            target_service_id=None,
            status=h.status,
        )
        for h in (unhealthy, healthy_before)
    ]
    report = validate(store, RootCauseCategory.REDIS_OUTAGE, "redis-cache", *claims)

    assert codes(report) == ["claim_contradicts_diagnosis"]
    assert report.rejections[0].message.endswith("against an outage")


# --- database onset comes from the store, not the cited claims (audit follow-up) ----------

LIVENESS = HealthCheckType.LIVENESS
DB_CATEGORY = RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION


def _omission_store():
    # Unhealthy readiness at 5, a caller's healthy check on the database at 10, and
    # unhealthy readiness again at 15.
    items = [
        check(1, "database", _syn_at(5), READINESS, UNHEALTHY),
        check(2, "order-service", _syn_at(10), DEPENDENCY, HEALTHY, "database"),
        check(3, "database", _syn_at(15), READINESS, UNHEALTHY),
    ]
    return seal(items), [_db_claim(i) for i in items]


def test_omitting_the_earliest_unhealthy_record_cannot_hide_a_later_healthy_one():
    store, (early, between, late) = _omission_store()

    omitted = validate(store, DB_CATEGORY, "database", late, between)
    complete = validate(store, DB_CATEGORY, "database", early, late, between)

    # Same healthy claim, same verdict, whether or not the earlier record is cited.
    for report in (omitted, complete):
        assert report.verdict.value == "rejected"
        assert codes(report) == ["claim_contradicts_diagnosis"]
        assert report.contradictions[0].claimed_evidence_ids == (between.evidence_id,)
        assert between.evidence_id in report.rejected_evidence_ids


def test_an_uncited_intervening_healthy_record_is_outside_the_claim_contract():
    # The contradiction rule judges cited claims; uncited records are not searched for
    # disagreement except at the same signal and time (step 6). Unchanged since S11.
    store, (_, _, late) = _omission_store()
    assert validate(store, DB_CATEGORY, "database", late).verdict.value == "accepted"


def test_genuine_pre_fault_healthy_evidence_still_supports_a_database_diagnosis():
    items = [
        check(1, "database", _syn_at(5), READINESS, HEALTHY),
        check(2, "order-service", _syn_at(5), DEPENDENCY, HEALTHY, "database"),
        check(3, "database", _syn_at(10), READINESS, UNHEALTHY),
        check(4, "database", _syn_at(15), READINESS, UNHEALTHY),
    ]
    store = seal(items)
    pre_ready, pre_dep, first_bad, later_bad = (_db_claim(i) for i in items)

    for cited_unhealthy in (first_bad, later_bad):
        report = validate(store, DB_CATEGORY, "database", cited_unhealthy, pre_ready, pre_dep)
        assert report.verdict.value == "accepted"
        assert report.contradictions == ()
        assert {pre_ready.evidence_id, pre_dep.evidence_id} <= set(report.valid_evidence_ids)


def test_database_liveness_neither_contradicts_nor_sets_the_onset():
    items = [
        check(1, "database", _syn_at(5), LIVENESS, UNHEALTHY),  # not a pool signal
        check(2, "database", _syn_at(8), READINESS, HEALTHY),
        check(3, "database", _syn_at(10), READINESS, UNHEALTHY),
        check(4, "database", _syn_at(12), LIVENESS, HEALTHY),
    ]
    store = seal(items)
    early_live_bad, pre_ready, bad, live_ok = (_db_claim(i) for i in items)

    # The unhealthy liveness at 5 does not start the onset, so readiness at 8 is
    # pre-fault; healthy liveness during exhaustion is expected (§3.4).
    report = validate(store, DB_CATEGORY, "database", bad, pre_ready, live_ok)
    assert report.verdict.value == "accepted"
    assert report.contradictions == ()
    # Unhealthy liveness alone is not the category signal either.
    alone = validate(store, DB_CATEGORY, "database", early_live_bad)
    assert codes(alone) == ["missing_category_signal"]
