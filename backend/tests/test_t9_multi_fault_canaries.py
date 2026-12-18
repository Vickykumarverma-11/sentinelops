"""T9 for the S11 scenarios (ADR-019): hidden-label canaries beyond redis_outage.

Each new scenario (database connection exhaustion, application latency
regression, payment service failure) is re-labelled with its own canary ID
and simulated, as ``test_t9_canaries`` does for the redis scenario (which is
left unchanged). The hidden values are the canary ID, the real scenario ID,
the trusted store fingerprint and a hash of the GroundTruth; every
investigator-facing channel is searched for them and for the role and
expected-outcome vocabulary:

- the sealed store's canonical bytes and ``get_incident_details``;
- the ``rules-v1`` record (it diagnoses each new scenario since S11);
- a rules-guided ``graph-v2`` run with a scripted reviewer: prompts (tool
  results and bundles as shown), tool arguments, model turns, the record,
  and the graph state after every node;
- a fresh interpreter given only the store bytes and the topology, which
  must not load any hidden module.

Architectural isolation checks, not a security sandbox.
"""

import hashlib
import json
import os
import subprocess
import sys

import pytest
from ai_doubles import ScriptedModel, bundles_shown, claims_from_facts, review
from conftest import approved_topology
from test_diagnostics import BACKEND_DIR, SCENARIOS_DIR
from test_t9_canaries import _FRESH_SCRIPT, assert_structured_clean, assert_text_clean

from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident
from sentinelops.diagnostics.incident import IncidentDetailsRequest, get_incident_details
from sentinelops.investigation import (
    InvestigatorLimits,
    ModelInvestigationRequest,
    Strategy,
    investigate_with_model,
)
from sentinelops.investigation.graph import Dependencies, build_graph
from sentinelops.investigation.investigator import settings_for
from sentinelops.investigation.state import InvestigationState
from sentinelops.simulation.run import simulate_scenario
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

SCENARIOS = {
    "database-connection-exhaustion-01": ("canary-t9-db-k3v8w1", "database_connection_exhaustion"),
    "application-latency-regression-01": ("canary-t9-lat-r6n2c9", "application_latency_regression"),
    "payment-service-failure-01": ("canary-t9-pay-h4t7j5", "payment_service_failure"),
}


@pytest.fixture(scope="module", params=sorted(SCENARIOS))
def case(request):
    scenario_id = request.param
    canary_id, category = SCENARIOS[scenario_id]
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(scenario_id)
    canary = scenario.model_copy(update={"scenario_id": canary_id})
    output = simulate_scenario(scenario=canary, topology=approved_topology())
    truth = output.ground_truth
    assert truth.scenario_id == canary_id
    hidden = {
        canary_id,
        scenario_id,
        truth.store_fingerprint,
        hashlib.sha256(truth.model_dump_json().encode()).hexdigest(),
    }
    return output, hidden, category


def proposing_reviewer(messages):
    """Agrees with the candidate the rules propose; cites its supporting facts."""

    bundles = bundles_shown(messages)
    chosen = next((b for b in bundles if b["rules_decision"] == "diagnosis"), bundles[0])
    facts = chosen.get("supporting", [])
    return review(
        chosen["candidate_id"],
        "agree",
        claims=claims_from_facts(facts),
        relevant=[f["evidence_id"] for f in facts][:20],
        contradicting=[f["evidence_id"] for f in chosen.get("contradicting", [])][:20],
        reasoning="the component's own signal and independent caller signals agree",
    )


def test_store_bytes_and_incident_details_carry_no_canary(case):
    output, hidden, _ = case
    store = output.store
    data = store.canonical_bytes()
    for secret in hidden:
        assert secret.encode() not in data
    details = get_incident_details(
        IncidentDetailsRequest(incident_id=store.incident.id), store=store
    ).model_dump_json()
    assert_structured_clean(details, hidden)


def test_rules_baseline_carries_no_canary(case):
    output, hidden, category = case
    store = output.store
    record = investigate_incident(
        RulesInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
    )

    assert record.result.outcome.value == "diagnosed"  # non-vacuous
    assert record.result.root_cause.category.value == category
    assert_structured_clean(record.model_dump_json(), hidden)
    assert_text_clean(record.result.explanation, hidden)


def test_guided_run_carries_no_canary(case):
    output, hidden, category = case
    store = output.store
    model = ScriptedModel([proposing_reviewer])
    record = investigate_with_model(
        ModelInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
        model=model,
        strategy=Strategy.RULES_GUIDED,
    )

    assert record.result.outcome.value == "diagnosed"  # the path really ran to validation
    assert record.result.root_cause.category.value == category
    assert record.trace.candidate_analysis.records_presented > 0
    assert_structured_clean(record.model_dump_json(), hidden)
    assert model.calls
    for prompt in model.prompts():
        assert_text_clean(prompt, hidden)
    for step in record.trace.steps:
        assert_text_clean(step.input_json, hidden)
    for turn in record.trace.model_turns:
        assert_text_clean(turn.model_dump_json(), hidden)


def test_graph_state_after_every_node_carries_no_canary(case):
    output, hidden, _ = case
    store, topology = output.store, approved_topology()
    model = ScriptedModel([proposing_reviewer])
    limits = InvestigatorLimits()
    deps = Dependencies(
        store=store,
        topology=topology,
        model=model,
        limits=limits,
        settings=settings_for(model, limits),
        clock=lambda: 0.0,
        strategy=Strategy.RULES_GUIDED,
    )
    initial = InvestigationState(
        investigation_id="INV-000000000000", incident_id=store.incident.id, started_at=0.0
    )
    states = list(
        build_graph(deps).stream(initial, stream_mode="values", config={"recursion_limit": 100})
    )

    assert len(states) > 5
    for raw in states:
        assert_structured_clean(InvestigationState.model_validate(raw).model_dump_json(), hidden)


def test_fresh_interpreter_loads_no_hidden_module(case):
    output, hidden, _ = case
    store, topology = output.store, approved_topology()
    payload = topology.model_dump_json().encode() + b"\n" + store.canonical_bytes()

    completed = subprocess.run(
        [sys.executable, "-c", _FRESH_SCRIPT, str(BACKEND_DIR / "src")],
        input=payload,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        check=True,
    )
    result = json.loads(completed.stdout)

    assert result["modules"] == []
    assert_structured_clean(result["record"], hidden)
    for prompt in result["prompts"]:
        assert_text_clean(prompt, hidden)
    assert json.loads(result["record"])["result"]["investigator"] == "graph-v2"


def test_the_multi_fault_canaries_are_real(case):
    # Non-vacuous: the canary ID and the trusted fingerprint are really in the hidden
    # GroundTruth, and the checks would catch any hidden value or role word.
    output, hidden, _ = case
    truth = output.ground_truth
    truth_json = truth.model_dump_json()
    assert truth.scenario_id in truth_json and truth.store_fingerprint in truth_json
    assert {truth.scenario_id, truth.store_fingerprint} <= hidden
    for secret in hidden:
        with pytest.raises(AssertionError):
            assert_structured_clean(json.dumps({"x": secret}), hidden)
    with pytest.raises(AssertionError):
        assert_text_clean("this line is root_cause_signal", hidden)
