"""T9 (DOMAIN_MODEL.md §6.2, AI_INVESTIGATOR.md §7.1): hidden-label canaries.

A redis scenario is re-labelled with a unique canary scenario ID and
simulated. Its GroundTruth therefore holds values that exist nowhere else:
the canary ID, the trusted store fingerprint, the evidence and component
role assignment. Both investigators then run on the sealed store, and every
investigator-facing artifact is searched for those values:

- graph state after every node, model prompts, tool arguments, tool
  results (as shown to the model), trace steps, model turns, the final
  record (``graph-v1`` with a stubbed model, as §7.1 plans);
- the ``rules-v1`` record;
- a fresh interpreter that only receives the store bytes and the topology
  (dynamic check: no hidden module is ever loaded).

These are architectural isolation checks, not a security sandbox: a test
cannot prove that no channel exists, only that these channels stay clean.
"""

import hashlib
import json
import os
import re
import subprocess
import sys

import pytest
from ai_doubles import (
    CONCLUDE,
    ScriptedModel,
    abstention,
    act,
    careful_reviewer,
    competent_script,
    review,
)
from conftest import approved_topology
from test_diagnostics import BACKEND_DIR, SCENARIO_ID, SCENARIOS_DIR
from test_schema_label_leakage import (
    COMPONENT_ROLE_VALUES,
    EVIDENCE_ROLE_VALUES,
    EXPECTED_OUTCOME_VALUES,
    FORBIDDEN_PROPERTY_NAMES,
)

from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident
from sentinelops.investigation import (
    ClaimMode,
    InvestigatorLimits,
    ModelInvestigationRequest,
    Strategy,
    investigate_with_model,
)
from sentinelops.investigation.graph import Dependencies, build_graph
from sentinelops.investigation.investigator import settings_for
from sentinelops.investigation.state import InvestigationState
from sentinelops.simulation.run import simulate_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

CANARY_ID = "canary-t9-q7x2m4p8z5"
HIDDEN_WORDS = (COMPONENT_ROLE_VALUES - {"root_cause"}) | EVIDENCE_ROLE_VALUES


@pytest.fixture(scope="module")
def canary_output():
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    canary = scenario.model_copy(update={"scenario_id": CANARY_ID})
    return simulate_cache_outage(scenario=canary, topology=approved_topology())


@pytest.fixture(scope="module")
def hidden(canary_output) -> set[str]:
    truth = canary_output.ground_truth
    assert truth.scenario_id == CANARY_ID
    return {
        CANARY_ID,
        truth.store_fingerprint,
        hashlib.sha256(truth.model_dump_json().encode()).hexdigest(),
        SCENARIO_ID,
    }


def six_tool_script():
    return [
        act("get_incident_details"),
        act("inspect_dependencies", service_id="order-service"),
        act("get_service_health", service_id="redis-cache"),
        act("query_service_logs", service_id="order-service", limit=5),
        act("get_service_metrics", service_id="order-service"),
        act("analyse_error_patterns", service_id="order-service"),
        CONCLUDE,
        abstention("insufficient_evidence"),
    ]


def _tokens(node) -> tuple[set[str], set[str]]:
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


def assert_structured_clean(document: str, hidden: set[str]) -> None:
    for secret in hidden:
        assert secret not in document
    keys, values = _tokens(json.loads(document))
    assert keys.isdisjoint(FORBIDDEN_PROPERTY_NAMES - {"root_cause"})
    assert values.isdisjoint(COMPONENT_ROLE_VALUES | EVIDENCE_ROLE_VALUES | EXPECTED_OUTCOME_VALUES)


def assert_text_clean(text: str, hidden: set[str]) -> None:
    for secret in hidden:
        assert secret not in text
    for word in HIDDEN_WORDS:
        assert not re.search(rf"\b{re.escape(word)}\b", text), word


def grounded_script():
    return competent_script(grounded=True)


def refused_script():
    """Grounded, but one proposal cites a record that does not exist: a refused construction."""

    script = competent_script(grounded=True)
    final = script[-1]

    def forged(messages):
        answer = json.loads(final(messages))
        incident = answer["claims"][0]["evidence_id"].rsplit("-", 2)[0]
        answer["claims"].append(
            {
                "observation": "health_status",
                "evidence_id": f"{incident}-HC-9999",
                "asserted_status": "unhealthy",
            }
        )
        return json.dumps(answer)

    return [*script[:-1], forged]


def guided_script():
    return [careful_reviewer]


def guided_request_script():
    """S9.2: one extra observation, then a grounded diagnosis."""

    request = review(
        "C1",
        "insufficient",
        next_step="request_evidence",
        request={"tool": "query_service_logs", "arguments": {"service_id": "order-service"}},
        abstention_reason="insufficient_evidence",
    )
    return [request, careful_reviewer]


def guided_refused_script():
    """S9.2: the review agrees but one claim cites a record that does not exist."""

    def forged(messages):
        answer = json.loads(careful_reviewer(messages))
        incident = answer["claims"][0]["evidence_id"].rsplit("-", 2)[0]
        answer["claims"].append(
            {
                "observation": "health_status",
                "evidence_id": f"{incident}-HC-9999",
                "asserted_status": "unhealthy",
            }
        )
        return json.dumps(answer)

    return [forged]


EXPLORATORY, GUIDED = Strategy.EXPLORATORY, Strategy.RULES_GUIDED


@pytest.mark.parametrize(
    ("script", "strategy", "mode", "expected"),
    [
        (six_tool_script, EXPLORATORY, ClaimMode.GROUNDED, "abstained"),
        (competent_script, EXPLORATORY, ClaimMode.RESTATED, "diagnosed"),
        (grounded_script, EXPLORATORY, ClaimMode.GROUNDED, "diagnosed"),
        (refused_script, EXPLORATORY, ClaimMode.GROUNDED, "failed"),
        (guided_script, GUIDED, ClaimMode.GROUNDED, "diagnosed"),
        (guided_request_script, GUIDED, ClaimMode.GROUNDED, "diagnosed"),
        (guided_refused_script, GUIDED, ClaimMode.GROUNDED, "failed"),
    ],
    ids=[
        "six",
        "competent-restated",
        "competent-grounded",
        "refused-construction",
        "guided",
        "guided-request",
        "guided-refused",
    ],
)
def test_graph_artifacts_carry_no_canary(canary_output, hidden, script, strategy, mode, expected):
    store, topology = canary_output.store, approved_topology()
    model = ScriptedModel(script())
    record = investigate_with_model(
        ModelInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=topology,
        model=model,
        claim_mode=mode,
        strategy=strategy,
    )

    assert record.result.outcome.value == expected  # non-vacuous: the path really ran
    if script in (refused_script, guided_refused_script):
        assert record.trace.claim_construction.rejections[0].code.value == "unknown_evidence_id"
    if strategy is GUIDED:  # the bundles (record-derived facts) were really shown
        assert record.trace.candidate_analysis.records_presented > 0
        assert any("Candidate C1 bundle" in p for p in model.prompts())

    assert_structured_clean(record.model_dump_json(), hidden)
    assert model.calls
    for prompt in model.prompts():  # includes every tool result shown to the model
        assert_text_clean(prompt, hidden)
    for step in record.trace.steps:  # tool arguments as executed
        assert_text_clean(step.input_json, hidden)
    for turn in record.trace.model_turns:
        assert_text_clean(turn.model_dump_json(), hidden)


@pytest.mark.parametrize(
    ("script", "strategy"),
    [
        (six_tool_script, EXPLORATORY),
        (grounded_script, EXPLORATORY),
        (guided_request_script, GUIDED),
    ],
    ids=["six", "grounded", "guided-request"],
)
def test_graph_state_after_every_node_carries_no_canary(canary_output, hidden, script, strategy):
    store, topology = canary_output.store, approved_topology()
    model = ScriptedModel(script())
    limits = InvestigatorLimits()
    deps = Dependencies(
        store=store,
        topology=topology,
        model=model,
        limits=limits,
        settings=settings_for(model, limits),
        clock=lambda: 0.0,
        strategy=strategy,
    )
    initial = InvestigationState(
        investigation_id="INV-000000000000", incident_id=store.incident.id, started_at=0.0
    )
    states = list(
        build_graph(deps).stream(initial, stream_mode="values", config={"recursion_limit": 100})
    )

    assert len(states) > (8 if strategy is GUIDED else 10)
    for raw in states:
        assert_structured_clean(InvestigationState.model_validate(raw).model_dump_json(), hidden)


def test_rules_baseline_carries_no_canary(canary_output, hidden):
    store = canary_output.store
    record = investigate_incident(
        RulesInvestigationRequest(incident_id=store.incident.id),
        store=store,
        topology=approved_topology(),
    )

    assert record.result.outcome.value == "diagnosed"
    assert_structured_clean(record.model_dump_json(), hidden)


def test_the_canaries_are_real(canary_output, hidden):
    # Non-vacuous: the hidden values exist and the checks would see them.
    truth_json = canary_output.ground_truth.model_dump_json()
    assert CANARY_ID in truth_json
    with pytest.raises(AssertionError):
        assert_structured_clean(json.dumps({"x": CANARY_ID}), hidden)
    with pytest.raises(AssertionError):
        assert_structured_clean(json.dumps({"role": "propagated"}), hidden)
    with pytest.raises(AssertionError):
        assert_text_clean("this log is background_noise", hidden)


_FRESH_SCRIPT = """
import json, sys
sys.path.insert(0, sys.argv[1])
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import load_sealed_store
from sentinelops.investigation import (
    ModelIdentity, ModelInvestigationRequest, ModelReply, investigate_with_model,
)

class Model:
    identity = ModelIdentity("test_double", "fresh-double", None, 0.0, None, 32768, 2048, 30.0)
    def __init__(self):
        self.prompts = []
        # S9.2 default (rules-guided): two evidence requests, then an abstention.
        tools = [("get_service_health", {"service_id": "redis-cache"}),
                 ("query_service_logs", {"service_id": "order-service"})]
        base = {"candidate_id": "C1", "verdict": "insufficient",
                "recommendation": "abstention", "abstention_reason": "insufficient_evidence",
                "relevant_evidence_ids": [], "contradicting_evidence_ids": [],
                "missing_signal_groups": [], "claims": [], "reasoning": "x",
                "competing_assessment": ""}
        self.replies = [json.dumps(base | {"next_step": "request_evidence",
                                           "evidence_request": {"tool": t, "arguments": a}})
                        for t, a in tools]
        self.replies.append(json.dumps(base | {"next_step": "conclude",
                                               "evidence_request": None}))
    def check_available(self):
        pass
    def chat(self, messages, *, response_schema, timeout_s):
        self.prompts += [m.content for m in messages]
        return ModelReply(self.replies.pop(0))

topology_json, data = sys.stdin.buffer.read().split(b"\\n", 1)
topology = ServiceTopology.model_validate_json(topology_json)
store = load_sealed_store(data, topology=topology)
model = Model()
record = investigate_with_model(
    ModelInvestigationRequest(incident_id=store.incident.id),
    store=store, topology=topology, model=model,
)
forbidden = ("sentinelops.simulation", "sentinelops.evaluation", "sentinelops.api",
             "langchain_ollama", "ollama", "openai", "anthropic")
print(json.dumps({
    "record": record.model_dump_json(),
    "prompts": model.prompts,
    "modules": sorted(m for m in sys.modules if m.startswith(forbidden)),
}))
"""


def test_fresh_interpreter_runs_the_graph_without_hidden_modules(canary_output, hidden):
    store, topology = canary_output.store, approved_topology()
    payload = topology.model_dump_json().encode() + b"\n" + store.canonical_bytes()

    completed = subprocess.run(
        [sys.executable, "-c", _FRESH_SCRIPT, str(BACKEND_DIR / "src")],
        input=payload,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        check=True,
    )
    output = json.loads(completed.stdout)

    assert output["modules"] == []
    assert_structured_clean(output["record"], hidden)
    for prompt in output["prompts"]:
        assert_text_clean(prompt, hidden)
    record = json.loads(output["record"])
    assert record["result"]["outcome"] == "abstained"
    assert record["result"]["investigator"] == "graph-v2"
    assert len(record["trace"]["reviews"]) == 3
