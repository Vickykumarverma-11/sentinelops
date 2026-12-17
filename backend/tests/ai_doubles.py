"""Deterministic stand-ins for a language model (S9 tests). No Ollama needed.

A double sees exactly what a real model would: the ``ChatMessage`` list. It
never receives the store, the topology or any label. ``shown_payloads`` reads
the fenced untrusted-data blocks back out of the messages, the same text the
real model gets.
"""

import json
from collections.abc import Callable, Sequence
from typing import Any

from sentinelops.investigation import ChatMessage, ModelIdentity, ModelReply

IDENTITY = ModelIdentity(
    runtime="test_double",
    name="scripted-double",
    digest=None,
    temperature=0.0,
    sampling_seed=None,
    context_tokens=32768,
    max_output_tokens=2048,
    request_timeout_s=30.0,
)

Reply = str | ModelReply | Exception | Callable[[Sequence[ChatMessage]], Any]


class ScriptedModel:
    """Replies from a script, one entry per call; records every call."""

    def __init__(self, script: Sequence[Reply], identity: ModelIdentity = IDENTITY) -> None:
        self.script = list(script)
        self.calls: list[tuple[list[ChatMessage], dict]] = []
        self._identity = identity

    @property
    def identity(self) -> ModelIdentity:
        return self._identity

    def check_available(self) -> None:
        return None

    def chat(self, messages, *, response_schema, timeout_s) -> ModelReply:
        self.calls.append((list(messages), response_schema))
        if not self.script:
            raise AssertionError("the model was called more often than scripted")
        entry = self.script.pop(0)
        if callable(entry) and not isinstance(entry, ModelReply):
            entry = entry(messages)
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, ModelReply):
            return entry
        return ModelReply(content=entry if isinstance(entry, str) else json.dumps(entry))

    def prompts(self) -> list[str]:
        return [m.content for messages, _ in self.calls for m in messages]


def act(tool: str, **arguments: Any) -> str:
    return json.dumps(
        {"hypothesis": "testing", "next_step": "call_tool", "tool": tool, "arguments": arguments}
    )


CONCLUDE = json.dumps(
    {"hypothesis": "enough", "next_step": "conclude", "tool": "none", "arguments": {}}
)


def diagnosis(category: str, component: str, claims: list[dict], **extra: Any) -> str:
    return json.dumps(
        {
            "decision": "diagnosis",
            "root_cause": {"category": category, "component_id": component},
            "abstention_reason": None,
            "claims": claims,
            "contradicting_evidence_ids": extra.get("contradicting", []),
            "explanation": extra.get("explanation", "test diagnosis"),
        }
    )


def abstention(reason: str) -> str:
    return json.dumps(
        {
            "decision": "abstention",
            "root_cause": None,
            "abstention_reason": reason,
            "claims": [],
            "contradicting_evidence_ids": [],
            "explanation": "test abstention",
        }
    )


def shown_payloads(messages: Sequence[ChatMessage]) -> list[Any]:
    """Every fenced data block in the conversation, parsed, in order."""

    found = []
    for message in messages:
        lines = message.content.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("BEGIN UNTRUSTED DATA ") and i + 2 < len(lines):
                tag = line.rsplit(" ", 1)[1]
                assert lines[i + 2] == f"END UNTRUSTED DATA {tag}"
                found.append(json.loads(lines[i + 1]))
    return found


def _items(value: Any) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def competent_script(*, grounded: bool = False) -> list[Reply]:
    """A plausible investigation that reasons only from what it is shown.

    ``grounded``: the final answer uses S9.1 claim proposals (ID, observation,
    reading) instead of S9's restated claims; the evidence chosen is the same.
    """

    state: dict[str, Any] = {}

    def first(messages):
        incident = shown_payloads(messages)[0]
        state["reported"] = incident["reported_service_id"]
        return act("inspect_dependencies", service_id=state["reported"])

    def second(messages):
        deps = shown_payloads(messages)[-1]
        suspects = [
            d["target_service_id"]
            for d in _items(deps.get("dependencies"))
            if d.get("target_liveness", {}).get("latest_state") == "unhealthy"
        ]
        state["suspect"] = suspects[0]
        return act("get_service_health", service_id=state["suspect"])

    def third(messages):
        return act("query_service_logs", service_id=state["reported"], levels=["warning"], limit=10)

    def final(messages):
        payloads = shown_payloads(messages)
        health = next(
            p for p in payloads if p.get("service_id") == state["suspect"] and "liveness" in p
        )
        logs = payloads[-1]
        claims = [
            {
                "kind": "health_observation",
                "evidence_id": o["evidence_id"],
                "service_id": state["suspect"],
                "check_type": "liveness",
                "target_service_id": None,
                "status": o["status"],
            }
            for o in _items(health["liveness"].get("observations"))
            if o.get("status") == "unhealthy"
        ][:2]
        claims += [
            {
                "kind": "log_observation",
                "evidence_id": e["evidence_id"],
                "service_id": state["reported"],
                "level": e["level"],
                "error_type": e.get("error_type"),
                "attributes": [{"key": "dependency", "value": state["suspect"]}],
            }
            for e in _items(logs.get("events"))
            if e.get("attributes", {}).get("dependency") == state["suspect"]
        ][:2]
        if health.get("service_kind") != "cache":
            return abstention("insufficient_evidence")
        if grounded:
            claims = [
                {
                    "observation": "health_status",
                    "evidence_id": c["evidence_id"],
                    "asserted_status": c["status"],
                }
                if c["kind"] == "health_observation"
                else {
                    "observation": "log_level",
                    "evidence_id": c["evidence_id"],
                    "asserted_level": c["level"],
                }
                for c in claims
            ]
        return diagnosis("redis_outage", state["suspect"], claims)

    return [first, second, third, CONCLUDE, final]


# --- S9.2: rules-guided reviews ---------------------------------------------------------------


def review(
    candidate: str = "C1",
    verdict: str = "agree",
    *,
    next_step: str = "conclude",
    request: dict | None = None,
    recommendation: str | None = None,
    abstention_reason: str | None = None,
    claims: list[dict] | None = None,
    relevant: list[str] | None = None,
    contradicting: list[str] | None = None,
    missing: list[str] | None = None,
    reasoning: str = "test review",
) -> str:
    if recommendation is None:
        recommendation = "diagnosis" if verdict == "agree" else "abstention"
    return json.dumps(
        {
            "candidate_id": candidate,
            "verdict": verdict,
            "next_step": next_step,
            "evidence_request": request,
            "recommendation": recommendation,
            "abstention_reason": abstention_reason,
            "relevant_evidence_ids": relevant or [],
            "contradicting_evidence_ids": contradicting or [],
            "missing_signal_groups": missing or [],
            "claims": claims or [],
            "reasoning": reasoning,
            "competing_assessment": "",
        }
    )


def bundles_shown(messages: Sequence[ChatMessage]) -> list[dict]:
    """The candidate bundles in the conversation, parsed from their fences."""

    return [p for p in shown_payloads(messages) if isinstance(p, dict) and "candidate_id" in p]


def claims_from_facts(facts: list[dict], per_group: int = 2, limit: int = 12) -> list[dict]:
    """Grounded proposals that restate each fact's reading exactly as shown."""

    claims, used = [], {}
    for fact in facts:
        group = fact.get("signal_group")
        if used.get(group, 0) >= per_group or len(claims) >= limit:
            continue
        used[group] = used.get(group, 0) + 1
        if fact["record_type"] == "health_check":
            claims.append(
                {
                    "observation": "health_status",
                    "evidence_id": fact["evidence_id"],
                    "asserted_status": fact["status"],
                }
            )
        elif fact["record_type"] == "log_event":
            claims.append(
                {
                    "observation": "log_level",
                    "evidence_id": fact["evidence_id"],
                    "asserted_level": fact["level"],
                }
            )
        elif "baseline_evidence_id" in fact:
            claims.append(
                {
                    "observation": "metric_change",
                    "baseline_evidence_id": fact["baseline_evidence_id"],
                    "evidence_id": fact["evidence_id"],
                    "metric_name": fact["metric_name"],
                    "asserted_direction": "increased"
                    if fact["value"] > fact["baseline_value"]
                    else "decreased",
                }
            )
    return claims


def careful_reviewer(messages: Sequence[ChatMessage]) -> str:
    """Agrees with an anchored candidate whose rules propose; cites its supporting facts."""

    bundle = bundles_shown(messages)[0]
    if bundle["rules_decision"] != "diagnosis":
        return review(
            bundle["candidate_id"],
            "insufficient",
            abstention_reason="insufficient_evidence",
            reasoning="the candidate's own checks do not show a failure",
        )
    facts = bundle.get("supporting", [])
    return review(
        bundle["candidate_id"],
        "agree",
        claims=claims_from_facts(facts),
        relevant=[f["evidence_id"] for f in facts][:20],
        contradicting=[f["evidence_id"] for f in bundle.get("contradicting", [])][:20],
        reasoning="the cache's own checks failed and independent caller signals agree",
    )
