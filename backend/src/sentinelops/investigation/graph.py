"""The LangGraph workflow of the model-based investigator (AI_INVESTIGATOR.md §3).

One graph, two strategies (``Strategy``):

- ``RULES_GUIDED`` (default, S9.2, ``graph-v2``): after the incident, the
  deterministic rules analysis runs (``diagnostics.candidates``), builds
  candidate root causes with record-derived evidence bundles, and the model
  *reviews* them: agree / disagree / insufficient, contradictions, missing
  signals, at most ``max_evidence_requests`` extra tool calls. A diagnosis
  goes through grounded claim construction and the validator.
- ``EXPLORATORY`` (S9/S9.1 ablation baselines): the model explores with tools
  and writes its own answer; ``ClaimMode`` picks grounded (``graph-v1.1``)
  or restated (``graph-v1``) claims.

Rules-guided path::

    START → initialize → retrieve_incident → analyse_evidence → review
    analyse_evidence ─┬─ candidates → review
                      └─ tool error / no candidate → finalize
    review ─┬─ request_evidence → select_tool → execute_tool → store_evidence → review
            ├─ unusable review, retries left → review
            ├─ diagnosis → construct_claims → validate_claims → finalize
            └─ abstention / withheld (competing candidates) / limit / model error → finalize

Exploratory path:

```
START → initialize → retrieve_incident → agent
agent ─┬─ terminal (limit, timeout, model error) ──────────────→ finalize
       ├─ call_tool, or an unparseable reply ─→ select_tool
       └─ conclude ─────────────────────────→ evaluate_sufficiency
select_tool ─┬─ valid ───────────────→ execute_tool
             ├─ rejected (counted) ──→ agent
             └─ over the tool limit ─→ finalize
execute_tool ─┬─ ok ──────────────────→ store_evidence → agent
              ├─ rejected input (§5.3) → agent
              └─ tool raised ─────────→ finalize          (failed / tool_error)
evaluate_sufficiency ─┬─ nothing seen yet, first time → agent
                      └─ otherwise ───────────────────→ diagnose
diagnose ─┬─ unparseable, retries left ─→ diagnose        (format retry, §3.3)
          ├─ diagnosis ─────────────────→ construct_claims
          └─ abstention / unsupported category / retries exhausted / timeout → finalize
construct_claims ─┬─ every proposal grounded → validate_claims
                  └─ any proposal refused ──→ finalize   (failed / validation_rejected)
validate_claims → finalize → END
```

Routing reads the state only; it never interprets model text. Every cycle
passes ``agent``, which counts an iteration and stops at the limit, and
``diagnose`` stops after ``1 + max_format_retries`` attempts, so the graph
terminates; ``recursion_limit`` is set above the longest legal path as a
second bound.
"""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from sentinelops.diagnostics import candidates as candidate_analysis
from sentinelops.diagnostics import rules
from sentinelops.diagnostics.claim_construction import construct_claims
from sentinelops.diagnostics.validator import validate_diagnosis
from sentinelops.domain.claims import (
    HealthObservationClaim,
    LogObservationClaim,
    MetricChangeClaim,
    MetricObservationClaim,
    ProposedDiagnosis,
)
from sentinelops.domain.enums import HealthCheckType, ServiceKind
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.investigation import (
    AbstentionReason,
    CandidateAnalysis,
    ConfidenceBasis,
    FailureReason,
    InvestigationOutcome,
    InvestigationRecord,
    InvestigationResult,
    InvestigationTrace,
    InvestigatorSettings,
    ModelTurn,
    ModelTurnPhase,
    TraceStep,
    ValidationVerdict,
    competing_candidates,
)
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.root_cause import RootCauseCategory
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.investigation import prompts
from sentinelops.investigation.model import (
    ChatMessage,
    ChatModel,
    ModelResponseError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from sentinelops.investigation.review import review_problems, review_record
from sentinelops.investigation.schemas import (
    AGENT_ACTION_SCHEMA,
    DIAGNOSIS_SCHEMA,
    GROUNDED_DIAGNOSIS_SCHEMA,
    NO_TOOL,
    REVIEW_CONCLUDE_SCHEMA,
    REVIEW_SCHEMA,
    AgentAction,
    DiagnosisOutput,
    GroundedDiagnosisOutput,
    ReviewOutput,
)
from sentinelops.investigation.state import (
    InvestigationState,
    Message,
    Observation,
    PendingCall,
    Phase,
    ReviewAction,
    Terminal,
)
from sentinelops.investigation.tools import (
    InvalidToolRequest,
    evidence_ids_in,
    execute,
    render,
    validate_call,
)


class ClaimMode(StrEnum):
    """How the model's final claims become domain claims."""

    GROUNDED = "grounded"  # S9.1: proposals by reference; facts copied from the records
    RESTATED = "restated"  # S9: the model restates every field (ablation baseline)


class Strategy(StrEnum):
    """How the model takes part in the investigation."""

    RULES_GUIDED = "rules_guided"  # S9.2: the model reviews deterministic candidates
    EXPLORATORY = "exploratory"  # S9/S9.1: the model explores with tools (ablation baseline)


INVESTIGATOR_NAMES = {ClaimMode.GROUNDED: "graph-v1.1", ClaimMode.RESTATED: "graph-v1"}
GUIDED_INVESTIGATOR = "graph-v2"
INVESTIGATOR = GUIDED_INVESTIGATOR
_TOOL_NAME = re.compile(r"^[a-z][a-z_]{1,63}$")  # TraceStep.tool_name; else "invalid_request"
MAX_ASSISTANT_ECHO = 4000  # characters of a model reply kept in the conversation


@dataclass(frozen=True, slots=True)
class InvestigatorLimits:
    """Numeric bounds (AI_INVESTIGATOR.md §7.3; values are configuration, Q6)."""

    max_iterations: int = 12
    max_tool_calls: int = 10
    max_format_retries: int = 2
    max_wall_clock_s: float = 900.0
    max_observation_chars: int = 6000
    chars_per_token: float = 2.5  # conservative estimate for JSON-heavy prompts
    max_evidence_requests: int = 3  # S9.2: extra tool calls a rules-guided review may ask for

    def __post_init__(self) -> None:
        if min(self.max_iterations, self.max_tool_calls) < 1 or self.max_format_retries < 0:
            raise ValueError("limits must allow at least one iteration and one tool call")
        if self.max_wall_clock_s <= 0 or self.max_observation_chars < 500:
            raise ValueError("wall clock must be positive and observations at least 500 chars")
        if self.chars_per_token <= 0:
            raise ValueError("chars_per_token must be positive")
        if self.max_evidence_requests < 0:
            raise ValueError("max_evidence_requests must not be negative")

    def recursion_limit(self) -> int:
        # initialize, retrieve_incident; 4 nodes per agent/review iteration (each
        # review or agent call counts one iteration); the diagnosis attempts;
        # analyse_evidence or evaluate_sufficiency, construct_claims,
        # validate_claims, finalize; plus margin.
        return 2 + 4 * self.max_iterations + (1 + self.max_format_retries) + 4 + 10


@dataclass(frozen=True, slots=True)
class Dependencies:
    """What the harness binds into the nodes. Never part of the state."""

    store: SealedEvidenceStore
    topology: ServiceTopology
    model: ChatModel
    limits: InvestigatorLimits
    settings: InvestigatorSettings
    clock: Callable[[], float]
    claim_mode: ClaimMode = ClaimMode.GROUNDED
    strategy: Strategy = Strategy.RULES_GUIDED

    def __post_init__(self) -> None:
        if self.strategy is Strategy.RULES_GUIDED and self.claim_mode is not ClaimMode.GROUNDED:
            raise ValueError("the rules-guided strategy only uses grounded claims")

    @property
    def guided(self) -> bool:
        return self.strategy is Strategy.RULES_GUIDED

    @property
    def investigator(self) -> str:
        return GUIDED_INVESTIGATOR if self.guided else INVESTIGATOR_NAMES[self.claim_mode]


def _parse_problem(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'reply'}: {e['msg']}"
            for e in error.errors(include_input=False, include_url=False)[:5]
        )
    return str(error)


def _link(turn: ModelTurn, step_index: int) -> ModelTurn:
    """The turn, re-validated, pointing at the tool step it requested."""

    return ModelTurn.model_validate({**turn.model_dump(), "trace_step_index": step_index})


def _excerpt(text: str, limit: int = 1000) -> str:
    return text if len(text) <= limit else text[: limit - 20] + "…[truncated]"


def _short(text: str, limit: int = 480) -> str:
    text = " ".join(text.split()) or "-"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_graph(deps: Dependencies):  # noqa: C901 - one closure per node, by design
    limits, store, topology, model = deps.limits, deps.store, deps.topology, deps.model
    if deps.claim_mode is ClaimMode.GROUNDED:
        output_model, schema = GroundedDiagnosisOutput, GROUNDED_DIAGNOSIS_SCHEMA
        instructions = prompts.GROUNDED_DIAGNOSIS_INSTRUCTIONS
    else:
        output_model, schema = DiagnosisOutput, DIAGNOSIS_SCHEMA
        instructions = prompts.DIAGNOSIS_INSTRUCTIONS

    def elapsed(state: InvestigationState) -> float:
        return deps.clock() - state.started_at

    def timed_out(state: InvestigationState) -> bool:
        return elapsed(state) >= limits.max_wall_clock_s

    def end(outcome, reason, *, abstention=None, failure=None) -> dict:
        return {
            "terminal": Terminal(
                outcome=outcome,
                abstention_reason=abstention,
                failure_reason=failure,
                reason=_short(reason),
            )
        }

    def fail(reason_code: FailureReason, reason: str) -> dict:
        return end(InvestigationOutcome.FAILED, reason, failure=reason_code)

    def step(state, tool, input_json, summary, ids=(), error=None, duration=None) -> TraceStep:
        return TraceStep(
            index=len(state.trace_steps),
            tool_name=tool,
            input_json=input_json,
            output_summary=_short(summary),
            evidence_ids=tuple(sorted(set(ids))),
            error=None if error is None else _short(error),
            duration_ms=duration,
        )

    def call_model(state: InvestigationState, schema: dict, extra: list[Message]):
        """(reply | None, terminal update | None, duration_ms)."""

        remaining = limits.max_wall_clock_s - elapsed(state)
        if remaining <= 0:
            return None, fail(FailureReason.TIMEOUT, "investigation wall-clock budget spent"), None
        messages = [ChatMessage(m.author, m.content) for m in [*state.messages, *extra]]
        # Context guard: an overfull prompt is silently truncated by the runtime,
        # which could drop the system rules. Stop instead (a resource limit).
        budget = (deps.settings.context_tokens - deps.settings.max_output_tokens) * (
            limits.chars_per_token
        )
        size = sum(len(m.content) for m in messages)
        if size > budget:
            return (
                None,
                fail(
                    FailureReason.STEP_LIMIT_EXCEEDED,
                    f"context budget reached ({size} prompt characters > {int(budget)}); "
                    "no forced diagnosis",
                ),
                None,
            )
        started = deps.clock()
        try:
            reply = model.chat(messages, response_schema=schema, timeout_s=remaining)
        except ModelTimeoutError as error:
            return None, fail(FailureReason.TIMEOUT, f"model call timed out: {error}"), None
        except ModelUnavailableError as error:
            # Mid-run (the start-up check passed): end with the partial trace kept.
            return (
                None,
                fail(FailureReason.MODEL_UNAVAILABLE, f"model became unavailable: {error}"),
                None,
            )
        except ModelResponseError as error:
            return (
                None,
                fail(FailureReason.INVALID_MODEL_OUTPUT, f"model runtime error: {error}"),
                None,
            )
        duration = round((deps.clock() - started) * 1000, 3)
        if not isinstance(reply.content, str):
            return None, fail(FailureReason.INVALID_MODEL_OUTPUT, "model reply is not text"), None
        return reply, None, duration

    def turn(state, phase, reply, duration, *, parsed, action, hypothesis=None, error=None):
        return ModelTurn(
            index=len(state.model_turns),
            phase=phase,
            parsed=parsed,
            hypothesis=None if hypothesis is None else _short(hypothesis),
            action=_short(action),
            output_excerpt=_excerpt(reply.content),
            error=None if error is None else _short(error),
            prompt_tokens=reply.prompt_tokens,
            completion_tokens=reply.completion_tokens,
            duration_ms=duration,
        )

    # --- nodes ------------------------------------------------------------------------------

    def initialize(state: InvestigationState) -> dict:
        return {
            "messages": [
                Message(
                    author="system",
                    content=prompts.GUIDED_SYSTEM_PROMPT if deps.guided else prompts.SYSTEM_PROMPT,
                )
            ],
            "topology": prompts.topology_summary(topology),
            "phase": Phase.GATHERING,
        }

    def retrieve_incident(state: InvestigationState) -> dict:
        call = validate_call("get_incident_details", {}, incident_id=state.incident_id)
        started = deps.clock()
        try:
            report = execute(call, store=store, topology=topology)
        except Exception as error:  # noqa: BLE001 - every tool failure is terminal (§3.3)
            trace = step(
                state,
                call.spec.name,
                call.input_json,
                "no output: the tool raised",
                error=f"{type(error).__name__}: {error}",
            )
            return {"trace_steps": [trace]} | fail(FailureReason.TOOL_ERROR, str(trace.error))
        duration = round((deps.clock() - started) * 1000, 3)
        trace = step(state, call.spec.name, call.input_json, "incident details", duration=duration)
        update = {
            "incident": report.model_dump(mode="json"),
            "trace_steps": [*state.trace_steps, trace],
        }
        if deps.guided:  # the task message comes with the candidates
            return update
        task = prompts.task_message(state.topology, report)
        return update | {"messages": [*state.messages, Message(author="user", content=task)]}

    def analyse_evidence(state: InvestigationState) -> dict:
        """The deterministic stage: rules analysis, candidates, bundles (no model)."""

        steps = list(state.trace_steps)

        def call(name, tool, request):
            kwargs = {"store": store, "topology": topology}
            started = deps.clock()
            try:
                report = tool(request, **kwargs)
            except Exception as error:
                steps.append(
                    TraceStep(
                        index=len(steps),
                        tool_name=name,
                        input_json=request.model_dump_json()[:2000],
                        output_summary="no output: the tool raised",
                        evidence_ids=(),
                        error=_short(f"{type(error).__name__}: {error}"),
                    )
                )
                raise _AnalysisToolFailed(name) from error
            ids = evidence_ids_in(report.model_dump(mode="json"))
            steps.append(
                TraceStep(
                    index=len(steps),
                    tool_name=name,
                    input_json=request.model_dump_json()[:2000],
                    output_summary=f"rules analysis: {type(report).__name__}, {len(ids)} IDs",
                    evidence_ids=tuple(sorted(set(ids))),
                    duration_ms=round((deps.clock() - started) * 1000, 3),
                )
            )
            return report

        started = deps.clock()
        try:
            analyses = candidate_analysis.analyse(state.incident_id, topology, call)
        except _AnalysisToolFailed as failed:
            return {"trace_steps": steps} | fail(
                FailureReason.TOOL_ERROR, f"rules analysis: {failed} raised"
            )
        analysed = deps.clock()
        bundles = candidate_analysis.build_bundles(analyses, store=store, topology=topology)
        built = deps.clock()
        examined = {i for s in steps[len(state.trace_steps) :] for i in s.evidence_ids}
        presented = sorted({i for b in bundles for i in b.evidence_ids()})
        analysis = CandidateAnalysis(
            candidates=bundles,
            competing=competing_candidates(bundles),
            records_examined=len(examined),
            records_presented=len(presented),
            analysis_ms=round((analysed - started) * 1000, 3),
            bundle_ms=round((built - analysed) * 1000, 3),
        )
        update = {"trace_steps": steps, "candidate_analysis": analysis}
        if not bundles:
            return update | end(
                InvestigationOutcome.ABSTAINED,
                "no candidate hypotheses: no component was anchored by its own signal "
                "(a cache's or database's health, a service's error rate or latency); the "
                "model was not asked",
                abstention=AbstentionReason.INSUFFICIENT_EVIDENCE,
            )
        task = prompts.guided_task_message(state.topology, state.incident, bundles)
        return update | {
            "phase": Phase.REVIEWING,
            "evidence_ids_seen": presented,
            "messages": [*state.messages, Message(author="user", content=task)],
        }

    def review(state: InvestigationState) -> dict:
        if timed_out(state):
            return fail(FailureReason.TIMEOUT, "investigation wall-clock budget spent")
        if state.iterations_used >= limits.max_iterations:
            return fail(
                FailureReason.STEP_LIMIT_EXCEEDED,
                f"iteration limit {limits.max_iterations} reached; no forced diagnosis",
            )
        spent = state.evidence_requests_used >= limits.max_evidence_requests
        schema = REVIEW_CONCLUDE_SCHEMA if spent else REVIEW_SCHEMA
        reply, terminal, duration = call_model(state, schema, [])
        update: dict = {"iterations_used": state.iterations_used + 1, "pending_action": None}
        if terminal:
            return update | terminal
        retrying = state.review_action is ReviewAction.RETRY
        phase = ModelTurnPhase.FORMAT_RETRY if retrying else ModelTurnPhase.REVIEW
        assistant = Message(author="assistant", content=reply.content[:MAX_ASSISTANT_ECHO])
        messages = [*state.messages, assistant]
        known = frozenset(store.evidence_ids)
        bundles = state.candidate_analysis.candidates

        def unusable(problems: list[str], output: ReviewOutput | None) -> dict:
            attempts = state.review_attempts + 1
            record = turn(
                state,
                phase,
                reply,
                duration,
                parsed=output is not None,
                action="unusable review",
                error="; ".join(problems),
            )
            reviews = list(state.reviews)
            if output is not None:
                reviews.append(review_record(output, problems, known))
            result = update | {
                "review_attempts": attempts,
                "model_turns": [*state.model_turns, record],
                "reviews": reviews,
                "messages": messages,
            }
            if attempts > limits.max_format_retries:
                return result | fail(
                    FailureReason.INVALID_MODEL_OUTPUT,
                    f"review unusable after {attempts} attempts: "
                    + _short("; ".join(problems), 300),
                )
            retry = Message(author="user", content=prompts.review_retry_message(problems))
            return result | {
                "review_action": ReviewAction.RETRY,
                "messages": [*messages, retry],
            }

        try:
            if reply.truncated:
                raise ValueError("reply cut off at the output token limit; write less")
            output = ReviewOutput.model_validate_json(reply.content)
        except (ValidationError, ValueError) as error:
            return unusable([_short(_parse_problem(error), 300)], None)
        problems = review_problems(
            output,
            candidates=bundles,
            observed=frozenset(state.evidence_ids_seen),
            known=known,
        )
        if output.next_step == "request_evidence" and spent:
            # Defensive: the conclude-only schema prevents this with a real decoder.
            problems.append("the evidence-request budget is spent; conclude")
        if problems:
            return unusable(problems, output)

        bundle = next(b for b in bundles if b.candidate_id == output.candidate_id)
        label = f"review {output.candidate_id} {output.verdict.value}: " + (
            f"request {output.evidence_request.tool}"
            if output.next_step == "request_evidence"
            else ("diagnosis" if output.diagnoses else "abstention")
        )
        record = turn(
            state,
            phase,
            reply,
            duration,
            parsed=True,
            action=label,
            hypothesis=f"{bundle.root_cause.category.value} on {bundle.root_cause.component_id}: "
            f"{output.verdict.value}",
        )
        update |= {
            "review_attempts": 0,
            "model_turns": [*state.model_turns, record],
            "reviews": [*state.reviews, review_record(output, [], known)],
            "hypotheses": [*state.hypotheses, _short(output.reasoning, 400)],
            "messages": messages,
        }

        if output.next_step == "request_evidence":
            request = output.evidence_request
            return update | {
                "review_action": ReviewAction.REQUEST_EVIDENCE,
                "evidence_requests_used": state.evidence_requests_used + 1,
                "pending_action": AgentAction(
                    hypothesis=_short(output.reasoning, 400),
                    next_step="call_tool",
                    tool=request.tool,
                    arguments=request.arguments,
                ),
            }

        seen = set(state.evidence_ids_seen)
        contradicting = tuple(
            sorted(
                (
                    set(output.contradicting_evidence_ids)
                    | {i for f in bundle.contradicting for i in f.evidence_ids()}
                )
                & seen
            )
        )
        answer = {
            "contradicting_evidence_ids": contradicting,
            "explanation": output.reasoning,
        }
        if not output.diagnoses:
            reason = output.abstention()
            note = (
                ""
                if output.consistent
                else f"; its verdict ({output.verdict.value}) and recommendation "
                f"({output.recommendation}) disagree, so it is treated as an abstention"
            )
            diagnosis = GroundedDiagnosisOutput(
                decision="abstention", abstention_reason=reason, **answer
            )
            return (
                update
                | {"diagnosis": diagnosis}
                | end(
                    InvestigationOutcome.ABSTAINED,
                    f"the model reviewed {output.candidate_id} ({output.verdict.value}) and "
                    f"abstained ({reason.value}){note}",
                    abstention=reason,
                )
            )
        diagnosis = GroundedDiagnosisOutput(
            decision="diagnosis", root_cause=bundle.root_cause, claims=output.claims, **answer
        )
        if state.candidate_analysis.competing:
            return (
                update
                | {"diagnosis": diagnosis}
                | end(
                    InvestigationOutcome.ABSTAINED,
                    f"the model agreed with {output.candidate_id}, but {_tie(state)}; a model "
                    "cannot break that tie, so the diagnosis is withheld",
                    abstention=AbstentionReason.CONTRADICTORY_EVIDENCE,
                )
            )
        if bundle.rules_decision != "diagnosis":
            # The rules saw every record of this candidate and found too little (or
            # contradicting) corroboration; agreement adds no evidence, so it cannot
            # turn their abstention into a diagnosis (the validator checks claims, not
            # corroboration).
            reason = bundle.rules_abstention_reason
            return (
                update
                | {"diagnosis": diagnosis}
                | end(
                    InvestigationOutcome.ABSTAINED,
                    f"the model agreed with {output.candidate_id}, but the rules abstained on it "
                    f"({reason.value}: {_short(bundle.rules_detail, 200)}); agreement is not "
                    "corroboration, so the diagnosis is withheld",
                    abstention=reason,
                )
            )
        return update | {
            "diagnosis": diagnosis,
            "review_action": ReviewAction.CONCLUDE,
            "phase": Phase.CONSTRUCTING,
        }

    def agent(state: InvestigationState) -> dict:
        if timed_out(state):
            return fail(FailureReason.TIMEOUT, "investigation wall-clock budget spent")
        if state.iterations_used >= limits.max_iterations:
            return fail(
                FailureReason.STEP_LIMIT_EXCEEDED,
                f"iteration limit {limits.max_iterations} reached; no forced diagnosis",
            )
        reply, terminal, duration = call_model(state, AGENT_ACTION_SCHEMA, [])
        update: dict = {"iterations_used": state.iterations_used + 1}
        if terminal:
            return update | terminal

        assistant = Message(author="assistant", content=reply.content[:MAX_ASSISTANT_ECHO])
        try:
            if reply.truncated:
                raise ValueError("reply cut off at the output token limit")
            action = AgentAction.model_validate_json(reply.content)
        except (ValidationError, ValueError) as error:
            reason = _short(_parse_problem(error), 200)
            record = turn(
                state,
                ModelTurnPhase.AGENT_STEP,
                reply,
                duration,
                parsed=False,
                action="unparseable action",
                error=reason,
            )
            return update | {
                "pending_action": None,
                "pending_error": reason,
                "model_turns": [*state.model_turns, record],
                "messages": [*state.messages, assistant],
            }

        if action.next_step == "call_tool":
            label = f"call_tool {action.tool}"
        else:
            label = "conclude"
        record = turn(
            state,
            ModelTurnPhase.AGENT_STEP,
            reply,
            duration,
            parsed=True,
            action=label,
            hypothesis=action.hypothesis,
        )
        return update | {
            "pending_action": action,
            "pending_error": None,
            "hypotheses": [*state.hypotheses, _short(action.hypothesis, 400)],
            "model_turns": [*state.model_turns, record],
            "messages": [*state.messages, assistant],
        }

    def select_tool(state: InvestigationState) -> dict:
        used = state.tool_calls_used + 1
        action = state.pending_action
        if action is not None:
            requested = {"tool": action.tool, "arguments": action.arguments}
        else:
            requested = {"unparseable": True}
        input_json = _excerpt(json.dumps(requested, ensure_ascii=True, default=str), 1990)
        if len(input_json) < 2:
            input_json = "{}"
        name = action.tool if action and isinstance(action.tool, str) else ""
        tool_name = name if _TOOL_NAME.fullmatch(name) else "invalid_request"

        def rejected(reason: str) -> dict:
            trace = step(
                state, tool_name, input_json, "not executed: request rejected", error=reason
            )
            turns = list(state.model_turns)
            if turns:
                turns[-1] = _link(turns[-1], trace.index)
            message = (
                prompts.unparseable_action_message(reason)
                if action is None
                else prompts.rejected_request_message(trace.index, reason)
            )
            return {
                "tool_calls_used": used,
                "trace_steps": [*state.trace_steps, trace],
                "model_turns": turns,
                "pending_call": None,
                "messages": [*state.messages, Message(author="user", content=message)],
            }

        if used > limits.max_tool_calls:
            update = rejected(f"tool-call limit {limits.max_tool_calls} reached")
            return update | fail(
                FailureReason.STEP_LIMIT_EXCEEDED,
                f"tool-call limit {limits.max_tool_calls} reached; no forced diagnosis",
            )
        if action is None:
            return rejected(state.pending_error or "unparseable action")
        if deps.guided and state.evidence_requests_used > limits.max_evidence_requests:
            return rejected(
                f"evidence-request limit {limits.max_evidence_requests} reached; conclude"
            )
        if action.tool in (None, NO_TOOL):
            return rejected("call_tool needs a tool name")
        try:
            call = validate_call(action.tool, action.arguments, incident_id=state.incident_id)
        except InvalidToolRequest as error:
            return rejected(str(error))
        if call.input_json in state.executed_calls:
            return rejected(
                prompts.duplicate_call_reason(state.executed_calls[call.input_json])
            ) | {"tool_calls_used": used}
        return {
            "tool_calls_used": used,
            "pending_call": PendingCall(tool=call.spec.name, input_json=call.input_json),
        }

    def execute_tool(state: InvestigationState) -> dict:
        pending = state.pending_call
        if timed_out(state):
            return fail(FailureReason.TIMEOUT, "investigation wall-clock budget spent")
        call = validate_call(
            pending.tool, json.loads(pending.input_json), incident_id=state.incident_id
        )
        turns = list(state.model_turns)
        index = len(state.trace_steps)
        if turns:
            turns[-1] = _link(turns[-1], index)
        started = deps.clock()
        try:
            report = execute(call, store=store, topology=topology)
        except InvalidToolRequest as error:
            trace = step(
                state,
                call.spec.name,
                call.input_json,
                "not executed: input rejected",
                error=str(error),
            )
            message = prompts.rejected_request_message(index, str(error))
            return {
                "trace_steps": [*state.trace_steps, trace],
                "model_turns": turns,
                "pending_call": None,
                "messages": [*state.messages, Message(author="user", content=message)],
            }
        except Exception as error:  # noqa: BLE001 - every tool failure is terminal (§3.3)
            trace = step(
                state,
                call.spec.name,
                call.input_json,
                "no output: the tool raised",
                error=f"{type(error).__name__}: {error}",
            )
            return {
                "trace_steps": [*state.trace_steps, trace],
                "model_turns": turns,
                "pending_call": None,
            } | fail(FailureReason.TOOL_ERROR, f"{call.spec.name} raised {type(error).__name__}")
        duration = round((deps.clock() - started) * 1000, 3)
        rendered = render(report, max_chars=limits.max_observation_chars)
        all_ids = evidence_ids_in(report.model_dump(mode="json"))
        summary = (
            f"{type(report).__name__}: {len(all_ids)} evidence IDs, "
            f"{len(rendered.evidence_ids)} shown to the model"
            + (" (reduced to fit)" if rendered.reduced else "")
        )
        trace = step(state, call.spec.name, call.input_json, summary, all_ids, duration=duration)
        return {
            "executed_calls": state.executed_calls | {call.input_json: index},
            "trace_steps": [*state.trace_steps, trace],
            "model_turns": turns,
            "pending_call": None,
            "last_result": rendered.text,
            "last_result_reduced": rendered.reduced,
            "last_shown_ids": list(rendered.evidence_ids),
            "observations": [
                *state.observations,
                Observation(
                    step=index,
                    tool=call.spec.name,
                    input_json=call.input_json,
                    shown_evidence_ids=rendered.evidence_ids,
                    reduced=rendered.reduced,
                ),
            ],
        }

    def store_evidence(state: InvestigationState) -> dict:
        seen = sorted(set(state.evidence_ids_seen) | set(state.last_shown_ids))
        observation = state.observations[-1]
        if deps.guided:
            new = set(state.last_shown_ids) - set(state.evidence_ids_seen)
            facts, left_out = candidate_analysis.observed_facts(new, store=store, topology=topology)
            content = "\n".join(
                [
                    prompts.evidence_update_message(
                        observation.step,
                        observation.tool,
                        state.last_result,
                        facts,
                        left_out,
                        reduced=state.last_result_reduced,
                    ),
                    prompts.guided_budget_note(
                        reviews=state.iterations_used,
                        max_reviews=limits.max_iterations,
                        requests=state.evidence_requests_used,
                        max_requests=limits.max_evidence_requests,
                        seen=len(seen),
                    ),
                ]
            )
            return {
                "evidence_ids_seen": seen,
                "last_result": None,
                "last_shown_ids": [],
                "messages": [*state.messages, Message(author="user", content=content)],
            }
        content = "\n".join(
            [
                prompts.tool_result_message(
                    observation.step,
                    observation.tool,
                    state.last_result,
                    reduced=state.last_result_reduced,
                ),
                prompts.budget_note(
                    tool_calls_used=state.tool_calls_used,
                    max_tool_calls=limits.max_tool_calls,
                    turns_used=state.iterations_used,
                    max_turns=limits.max_iterations,
                    evidence_seen=len(seen),
                ),
            ]
        )
        return {
            "evidence_ids_seen": seen,
            "last_result": None,
            "last_shown_ids": [],
            "messages": [*state.messages, Message(author="user", content=content)],
        }

    def evaluate_sufficiency(state: InvestigationState) -> dict:
        if not state.evidence_ids_seen and state.sufficiency_prompts == 0:
            return {
                "sufficiency_prompts": 1,
                "messages": [
                    *state.messages,
                    Message(author="user", content=prompts.sufficiency_message()),
                ],
            }
        return {"phase": Phase.DIAGNOSING}

    def diagnose(state: InvestigationState) -> dict:
        first = state.format_attempts == 0
        extra = [Message(author="user", content=instructions)] if first else []
        messages = [*state.messages, *extra]
        reply, terminal, duration = call_model(state, schema, extra)
        attempts = state.format_attempts + 1
        update: dict = {"format_attempts": attempts, "messages": messages}
        if terminal:
            return update | terminal
        phase = ModelTurnPhase.DIAGNOSIS if first else ModelTurnPhase.FORMAT_RETRY
        assistant = Message(author="assistant", content=reply.content[:MAX_ASSISTANT_ECHO])

        try:
            if reply.truncated:
                raise ValueError(
                    "reply cut off at the output token limit; give fewer claims and a shorter "
                    "explanation"
                )
            output = output_model.model_validate_json(reply.content)
        except (ValidationError, ValueError) as error:
            reason = _short(_parse_problem(error), 300)
            record = turn(
                state,
                phase,
                reply,
                duration,
                parsed=False,
                action="unparseable final answer",
                error=reason,
            )
            update |= {"model_turns": [*state.model_turns, record]}
            if attempts > limits.max_format_retries:
                return update | fail(
                    FailureReason.INVALID_MODEL_OUTPUT,
                    f"final answer unparseable after {attempts} attempts: {reason}",
                )
            retry = Message(author="user", content=prompts.format_retry_message(reason))
            return update | {"messages": [*messages, assistant, retry]}

        if output.decision == "abstention":
            label = f"abstention {output.abstention_reason.value}"
        else:
            label = (
                f"diagnosis {output.root_cause.category.value} on "
                f"{output.root_cause.component_id} with {len(output.claims)} claims"
            )
        record = turn(state, phase, reply, duration, parsed=True, action=label)
        update |= {
            "diagnosis": output,
            "model_turns": [*state.model_turns, record],
            "messages": [*messages, assistant],
        }
        if output.decision == "abstention":
            return update | end(
                InvestigationOutcome.ABSTAINED,
                f"the model abstained ({output.abstention_reason.value})",
                abstention=output.abstention_reason,
            )
        if output.root_cause.category not in prompts.SUPPORTED_CATEGORIES:
            return update | end(
                InvestigationOutcome.ABSTAINED,
                f"the model proposed {output.root_cause.category.value}, which {deps.investigator} "
                "cannot validate; recorded as a hypothesis only",
                abstention=AbstentionReason.INSUFFICIENT_EVIDENCE,
            )
        return update | {"phase": Phase.CONSTRUCTING}

    def construct(state: InvestigationState) -> dict:
        output = state.diagnosis
        if deps.claim_mode is ClaimMode.RESTATED:
            proposal = ProposedDiagnosis(root_cause=output.root_cause, claims=output.claims)
            return {"proposal": proposal, "phase": Phase.VALIDATING}
        built = construct_claims(
            output.root_cause,
            output.claims,
            store=store,
            observed_evidence_ids=frozenset(state.evidence_ids_seen),
        )
        if built.proposal is None:
            rejections = built.report.rejections
            codes = sorted({r.code.value for r in rejections})
            return {"construction": built.report} | fail(
                FailureReason.VALIDATION_REJECTED,
                f"the claim constructor refused {len(rejections)} of "
                f"{len(output.claims)} proposals ({codes}); no claim was built or validated",
            )
        return {
            "construction": built.report,
            "proposal": built.proposal,
            "phase": Phase.VALIDATING,
        }

    def validate_claims(state: InvestigationState) -> dict:
        report = validate_diagnosis(
            state.proposal,
            store=store,
            topology=topology,
            observed_evidence_ids=frozenset(state.evidence_ids_seen),
        )
        if report.verdict is ValidationVerdict.ACCEPTED:
            return {"validation": report} | end(
                InvestigationOutcome.DIAGNOSED, "the validator accepted every claim"
            )
        codes = sorted({r.code.value for r in report.rejections})
        return {"validation": report} | fail(
            FailureReason.VALIDATION_REJECTED,
            f"the validator rejected the proposal ({len(report.rejections)} rejections: {codes})",
        )

    def finalize(state: InvestigationState) -> dict:
        record = assemble_record(state, deps)
        return {"record": record, "phase": Phase.FINISHED}

    # --- routing ----------------------------------------------------------------------------

    def after_agent(state: InvestigationState) -> str:
        if state.terminal:
            return "finalize"
        if state.pending_action is not None and state.pending_action.next_step == "conclude":
            return "evaluate_sufficiency"
        return "select_tool"

    back = "review" if deps.guided else "agent"

    def after_retrieve(state: InvestigationState) -> str:
        if state.terminal:
            return "finalize"
        return "analyse_evidence" if deps.guided else "agent"

    def after_analysis(state: InvestigationState) -> str:
        return "finalize" if state.terminal else "review"

    def after_review(state: InvestigationState) -> str:
        if state.terminal:
            return "finalize"
        return {
            ReviewAction.REQUEST_EVIDENCE: "select_tool",
            ReviewAction.RETRY: "review",
            ReviewAction.CONCLUDE: "construct_claims",
        }[state.review_action]

    def after_select(state: InvestigationState) -> str:
        if state.terminal:
            return "finalize"
        return "execute_tool" if state.pending_call else back

    def after_execute(state: InvestigationState) -> str:
        if state.terminal:
            return "finalize"
        return "store_evidence" if state.last_result is not None else back

    def after_sufficiency(state: InvestigationState) -> str:
        return "diagnose" if state.phase is Phase.DIAGNOSING else "agent"

    def after_diagnose(state: InvestigationState) -> str:
        if state.terminal:
            return "finalize"
        return "construct_claims" if state.phase is Phase.CONSTRUCTING else "diagnose"

    def after_construct(state: InvestigationState) -> str:
        return "finalize" if state.terminal else "validate_claims"

    graph = StateGraph(InvestigationState)
    for name, node in (
        ("initialize", initialize),
        ("retrieve_incident", retrieve_incident),
        ("analyse_evidence", analyse_evidence),
        ("review", review),
        ("agent", agent),
        ("select_tool", select_tool),
        ("execute_tool", execute_tool),
        ("store_evidence", store_evidence),
        ("evaluate_sufficiency", evaluate_sufficiency),
        ("diagnose", diagnose),
        ("construct_claims", construct),
        ("validate_claims", validate_claims),
        ("finalize", finalize),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "retrieve_incident")
    graph.add_conditional_edges(
        "retrieve_incident", after_retrieve, ["agent", "analyse_evidence", "finalize"]
    )
    graph.add_conditional_edges("analyse_evidence", after_analysis, ["review", "finalize"])
    graph.add_conditional_edges(
        "review", after_review, ["finalize", "select_tool", "review", "construct_claims"]
    )
    graph.add_conditional_edges(
        "agent", after_agent, ["finalize", "evaluate_sufficiency", "select_tool"]
    )
    graph.add_conditional_edges(
        "select_tool", after_select, ["finalize", "execute_tool", "agent", "review"]
    )
    graph.add_conditional_edges(
        "execute_tool", after_execute, ["finalize", "store_evidence", "agent", "review"]
    )
    graph.add_conditional_edges("store_evidence", lambda s: back, ["agent", "review"])
    graph.add_conditional_edges("evaluate_sufficiency", after_sufficiency, ["diagnose", "agent"])
    graph.add_conditional_edges(
        "diagnose", after_diagnose, ["finalize", "construct_claims", "diagnose"]
    )
    graph.add_conditional_edges(
        "construct_claims", after_construct, ["finalize", "validate_claims"]
    )
    graph.add_edge("validate_claims", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


# --- Result assembly ------------------------------------------------------------------------


def _tie(state: InvestigationState) -> str:
    caches = sum(
        c.anchored
        for c in state.candidate_analysis.candidates
        if c.root_cause.category is RootCauseCategory.REDIS_OUTAGE
    )
    if caches > 1:
        return "several candidates' own checks were repeatedly unhealthy"
    return "the rules corroborate several candidates"


def _group_of_claim(claim, component: str) -> str | None:
    if type(claim) is HealthObservationClaim:
        if claim.service_id == component and claim.check_type is not HealthCheckType.DEPENDENCY:
            return "component_health"
        if claim.check_type is HealthCheckType.DEPENDENCY and claim.target_service_id == component:
            return "caller_dependency_checks"
        return None
    if type(claim) is LogObservationClaim:
        return "caller_error_logs" if claim.service_id != component else None
    if type(claim) in (MetricObservationClaim, MetricChangeClaim):
        name = claim.metric_name.value
        if name.startswith("cache_"):
            return "caller_cache_metrics"
        if name.startswith("db_"):
            return "downstream_load"
    return None


def _group_of_item(item, component: str, topology: ServiceTopology) -> str | None:
    if type(item) is HealthCheckResult:
        if item.service_id == component and item.check_type is not HealthCheckType.DEPENDENCY:
            return "component_health"
        if item.check_type is HealthCheckType.DEPENDENCY and item.target_service_id == component:
            return "caller_dependency_checks"
        return None
    if type(item) is LogEvent:
        return "caller_error_logs" if item.service_id != component else None
    kinds = {s.id: s.kind for s in topology.services}
    if kinds.get(item.service_id) is ServiceKind.DATABASE:
        return "downstream_load"
    return "caller_cache_metrics"


def _fault_groups(state: InvestigationState):
    """For an S11 candidate: its groups, and each evidence ID's group in its bundle
    (supporting facts first). ``None`` for redis_outage, which keeps the S8 mapping."""

    root_cause = state.proposal.root_cause
    if root_cause.category is RootCauseCategory.REDIS_OUTAGE:
        return None
    bundle = next(c for c in state.candidate_analysis.candidates if c.root_cause == root_cause)
    by_id: dict[str, str] = {}
    for fact in (*bundle.supporting, *bundle.contradicting):
        for i in fact.evidence_ids():
            by_id.setdefault(i, fact.signal_group)
    return [g.signal_group for g in bundle.group_assessments], by_id


def confidence_basis(state: InvestigationState, deps: Dependencies, contradicting: tuple[str, ...]):
    """The S8 confidence formula over the same five signal groups (comparability).

    S11: for another category the groups are its rule family's five, and an
    evidence ID counts for the group of the bundle fact that holds it (a claim
    counts when all its IDs are valid and its first ID is in a bundle fact; an
    ID only seen in a later tool result counts for no group).

    Supported groups: groups with at least one validated claim. Contradicting
    groups: groups of the evidence the model itself cited against its answer
    (only IDs it was shown and that exist). The model's own confidence, if
    any, is never used.
    """

    component = state.proposal.root_cause.component_id
    report = state.validation
    valid_ids = set(report.valid_evidence_ids)
    fault = _fault_groups(state)
    if fault is not None:
        groups, by_id = fault
        supported = {
            by_id[claim.evidence_ids()[0]]
            for claim in state.proposal.claims
            if set(claim.evidence_ids()) <= valid_ids and claim.evidence_ids()[0] in by_id
        }
        return ConfidenceBasis(
            signal_groups_total=len(groups),
            supported_groups=len(supported),
            contradicting_groups=len({by_id[i] for i in contradicting if i in by_id}),
            unique_claims=report.coverage.unique_claims,
            valid_claims=report.coverage.valid_claims,
        )
    supported = {
        g
        for claim in state.proposal.claims
        if set(claim.evidence_ids()) <= valid_ids
        and (g := _group_of_claim(claim, component)) is not None
    }
    against = {
        g
        for i in contradicting
        if (g := _group_of_item(deps.store.get(i), component, deps.topology)) is not None
    }
    return ConfidenceBasis(
        signal_groups_total=len(rules.SIGNAL_GROUPS),
        supported_groups=len(supported),
        contradicting_groups=len(against),
        unique_claims=report.coverage.unique_claims,
        valid_claims=report.coverage.valid_claims,
    )


def _model_contradicting_ids(state: InvestigationState, store: SealedEvidenceStore) -> tuple:
    if state.diagnosis is None:
        return ()
    seen = set(state.evidence_ids_seen)
    known = set(store.evidence_ids)
    return tuple(
        sorted({i for i in state.diagnosis.contradicting_evidence_ids if i in seen and i in known})
    )


def assemble_record(state: InvestigationState, deps: Dependencies) -> InvestigationRecord:
    terminal = state.terminal or Terminal(
        outcome=InvestigationOutcome.FAILED,
        failure_reason=FailureReason.STEP_LIMIT_EXCEEDED,
        reason="the graph ended without a decision",
    )
    model_name = deps.settings.model_name
    header = f"{deps.investigator} (model {model_name} via {deps.settings.model_runtime})"
    contradicting = _model_contradicting_ids(state, deps.store)
    report = state.validation
    if report is not None:
        contradicting = tuple(
            sorted(
                set(contradicting)
                | {i for c in report.contradictions for i in c.contradicting_evidence_ids}
            )
        )
    model_text = (
        " Model explanation (model-generated, not verified): "
        + _short(state.diagnosis.explanation, 600)
        if state.diagnosis is not None
        else ""
    )

    root_cause = confidence = basis = None
    supporting: tuple[str, ...] = ()
    if terminal.outcome is InvestigationOutcome.DIAGNOSED:
        root_cause = state.proposal.root_cause
        supporting = report.valid_evidence_ids
        basis = confidence_basis(state, deps, contradicting)
        confidence = rules.confidence(basis)
        explanation = (
            f"{header}: validated diagnosis {root_cause.category.value} on "
            f"{root_cause.component_id}. The model proposed it; the deterministic validator "
            f"accepted {report.coverage.valid_claims} of {report.coverage.unique_claims} claims "
            f"over {len(supporting)} evidence items. Confidence {confidence} (heuristic, not "
            f"calibrated): {basis.supported_groups} of {basis.signal_groups_total} signal groups "
            f"supported, {basis.contradicting_groups} contradicting."
        )
    elif terminal.outcome is InvestigationOutcome.ABSTAINED:
        explanation = f"{header} abstained: {terminal.reason}. No root cause is asserted."
    else:
        explanation = (
            f"{header} failed ({terminal.failure_reason.value}): {terminal.reason}. "
            "No root cause is asserted"
            + (
                "; the rejected model proposal is kept in the trace."
                if state.proposal is not None or state.construction is not None
                else "."
            )
        )
    explanation = (explanation + model_text)[:2000]

    common = {
        "investigation_id": state.investigation_id,
        "incident_id": state.incident_id,
        "investigator": deps.investigator,
    }
    validated = state.proposal is not None and report is not None
    return InvestigationRecord(
        result=InvestigationResult(
            **common,
            outcome=terminal.outcome,
            root_cause=root_cause,
            abstention_reason=terminal.abstention_reason,
            failure_reason=terminal.failure_reason,
            supporting_evidence_ids=supporting,
            contradicting_evidence_ids=contradicting,
            confidence=confidence,
            confidence_basis=basis,
            explanation=explanation,
        ),
        trace=InvestigationTrace(
            **common,
            steps=tuple(state.trace_steps),
            rule_evaluations=(),
            proposed_diagnosis=state.proposal if validated else None,
            validation=report if validated else None,
            final_outcome=terminal.outcome,
            model_turns=tuple(state.model_turns),
            settings=deps.settings,
            claim_construction=state.construction,
            candidate_analysis=state.candidate_analysis,
            reviews=tuple(state.reviews),
        ),
    )


class _AnalysisToolFailed(Exception):
    pass


def monotonic() -> float:
    return time.monotonic()
