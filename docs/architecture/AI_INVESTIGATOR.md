# SentinelOps AI Investigator — Planned Architecture

> **Status:** PLANNED. **Nothing in this document is implemented.** No LangGraph,
> LangChain or Ollama dependency is installed, and no investigator, tool,
> validator or evaluation code exists yet.
> **Date:** 2026-12-02 · MVP workflow defaults added 2026-12-03 (§3.3)
> **Decision record:** ADR-012 (`engineering/ARCHITECTURE_DECISIONS.md`). The
> single-agent direction and the §3.3 MVP workflow defaults are Accepted. All
> other detail here (state fields, routing table, tool contracts, limits) is
> Proposed. Implementation has not started.
> **Foundation:** [`DOMAIN_MODEL.md`](DOMAIN_MODEL.md) v0.3. This document builds
> on the approved contracts there and does **not** change them: topology E1–E7
> (ADR-004), root-cause categories (ADR-005), GroundTruth isolation (ADR-003),
> evidence immutability (ADR-006), and investigation outcomes / R2 (ADR-011).
> Where this document and DOMAIN_MODEL.md disagree, DOMAIN_MODEL.md wins until a
> change is explicitly approved.

---

## 1. Purpose and scope

The AI investigator takes one `Incident` and the sealed, observable evidence for
it, gathers evidence through a fixed set of diagnostic tools, and produces an
`InvestigationResult` (DOMAIN_MODEL.md §5.8) plus an `InvestigationTrace` (§5.9).

In scope for this document: the agent, its state, its tools, the graph routing,
the bounds on the run, the structured output and the deterministic validation
step that follows it.

Out of scope: the simulator, the rules-engine baseline (built first, per the
project's development strategy, and using the same tools and validator),
remediation, the API and the UI.

### 1.1 Design principles

1. **One primary agent.** A single LangGraph investigator node does the
   reasoning. No multi-agent orchestration in the MVP.
2. **Local model only.** A model served by a locally hosted Ollama instance. No
   hosted LLM APIs.
3. **The LLM proposes; deterministic code decides.** The model's diagnosis is a
   *proposal*. Acceptance is decided by the deterministic evidence validator,
   never by the model.
4. **Tools are the only window onto the incident.** The agent sees only what the
   six diagnostic tools return. It never sees `GroundTruth`.
5. **Everything is bounded.** Tool calls, iterations, output sizes and wall-clock
   time all have explicit limits, and exceeding one ends the run with a defined
   `FAILED` reason.
6. **Everything is recorded.** Every step is appended to the
   `InvestigationTrace`, including rejected proposals (R2).

---

## 2. Component overview

```mermaid
flowchart LR
    subgraph INPUT["Inputs (observable only)"]
        INC[Incident]
        STORE[(SealedEvidenceStore)]
        TOPO[ServiceTopology]
    end

    subgraph INV["investigation/ — planned"]
        LOAD[Load incident context]
        AGENT[Investigator agent<br/>LangGraph node]
        EXEC[Tool executor<br/>name + argument validation]
        STATE[(InvestigationState)]
        DIAG[Structured diagnosis]
    end

    subgraph DX["diagnostics/ — planned"]
        TOOLS[Six diagnostic tools]
        VAL[Deterministic evidence validator]
    end

    LLM[[Ollama, local<br/>model selected after benchmarking]]

    OUT[InvestigationResult<br/>+ InvestigationTrace]
    EVAL[evaluation/ — planned]
    GT[(GroundTruth<br/>HIDDEN)]

    INC & TOPO --> LOAD --> STATE
    AGENT <--> LLM
    AGENT --> EXEC --> TOOLS
    TOOLS -->|read-only| STORE
    TOOLS -->|read-only| TOPO
    EXEC --> STATE --> AGENT
    AGENT --> DIAG --> VAL
    VAL -->|checks against| STORE
    VAL -->|checks against| TOPO
    VAL --> OUT
    EVAL -->|compares OUT with| GT

    classDef hidden fill:#fde2e2,stroke:#c0392b,color:#000;
    class GT hidden;
```

Placement follows the approved layout (DOMAIN_MODEL.md §2.1, §2.2): the graph
lives in `sentinelops.investigation`, the tools and validator in
`sentinelops.diagnostics`. Neither may import `sentinelops.simulation` or
`sentinelops.evaluation` (T1, T10).

---

## 3. Planned investigation flow

This is the **planned** workflow. None of these nodes exist yet. The MVP
workflow defaults that govern its failure branches are in §3.3.

```text
START
  |
Load Incident Context
  |
Investigator Agent  <--------------------+
  |                                      |
Select Diagnostic Tool                   |
  |                                      |
Execute Tool                             |
  |                                      |
Update Investigation State               |
  |                                      |
More Evidence Needed? ---- Yes ----------+
  |
  | No
  v
Generate Structured Diagnosis
  |
Deterministic Evidence Validation
  |
Valid? ---- No ----> Reject: FAILED / validation_rejected (terminal, no retry)
  |
 Yes
  v
Final Investigation Result
  |
END
```

### 3.1 Node responsibilities

| Node | Kind | Responsibility |
|---|---|---|
| Load Incident Context | deterministic | Read the `Incident` and topology summary; initialise `InvestigationState`; append the first trace step. |
| Investigator Agent | LLM | Given the current state, either request one diagnostic tool call or declare that it is ready to conclude. |
| Select Diagnostic Tool | deterministic | Parse the model's tool request into a typed call. Reject unknown tool names and invalid arguments (§5.3). |
| Execute Tool | deterministic | Run the tool against the sealed store / topology with per-call limits. Capture output, evidence IDs, duration and errors. |
| Update Investigation State | deterministic | Append the observation and trace step; increment counters; record evidence IDs seen. |
| More Evidence Needed? | conditional edge | Route back to the agent, or on to diagnosis (§3.2). |
| Generate Structured Diagnosis | LLM + schema parse | Produce a `ProposedDiagnosis` (root cause + cited evidence IDs) or a structured abstention. |
| Deterministic Evidence Validation | deterministic | Validate the proposal against the store and topology (§6). No LLM involved. |
| Final Investigation Result | deterministic | Build `InvestigationResult` and close the `InvestigationTrace`; enforce the §5.8/§5.9 invariants. |

### 3.2 Conditional routing

Routing decisions are made by **deterministic code reading the state**, not by
free-text interpretation of model output.

| From | Condition | To |
|---|---|---|
| Investigator Agent | valid tool request **and** limits not reached | Select / Execute Tool |
| Investigator Agent | model signals "ready to conclude" | Generate Structured Diagnosis |
| Investigator Agent | tool-call or iteration limit reached | run ends **immediately** with `FAILED / step_limit_exceeded`; no forced final diagnosis (§3.3) |
| Select Diagnostic Tool | unknown tool or invalid arguments | recorded as an error step and counted against the tool-call and iteration budgets; back to the agent only while those limits permit, otherwise `FAILED / step_limit_exceeded` (§3.3). *Proposed, not accepted:* a separate invalid tool request budget ending in `FAILED / invalid_model_output` (§7.3, ADR-012) |
| Execute Tool | tool raises | recorded; run ends **immediately** with `FAILED / tool_error`; no retry (§3.3) |
| Generate Structured Diagnosis | output does not parse into the schema | bounded **formatting retry**; if the bound is exhausted, `FAILED / invalid_model_output` (§3.3) |
| Generate Structured Diagnosis | structured abstention | Final result: `ABSTAINED` with `insufficient_evidence` or `contradictory_evidence` (no root cause to validate) |
| Deterministic Evidence Validation | accepted | Final result: `DIAGNOSED` |
| Deterministic Evidence Validation | rejected | run ends with `FAILED / validation_rejected` per R2; no retry (§3.3) |
| any | wall-clock budget exceeded | `FAILED / timeout` |

### 3.3 MVP workflow defaults (decided 2026-12-03)

These defaults are decided for the MVP. They apply the approved R2 contract
(ADR-011, DOMAIN_MODEL.md §5.8) and do not change it.

| Situation | MVP behaviour | Outcome |
|---|---|---|
| Evidence validator rejects the proposed diagnosis | **Terminal.** No retry after an evidence-validation rejection, and no abstention after a rejection. | `FAILED / validation_rejected` |
| A diagnostic tool raises an exception during execution | **Terminal.** Recorded in the trace; the run ends immediately. | `FAILED / tool_error` |
| Model requests an unknown tool or gives invalid arguments | Recorded as an error step and counted against the tool-call and iteration budgets. The run continues only while those limits permit. | if a limit is reached: `FAILED / step_limit_exceeded` |
| Structured diagnosis does not parse into the schema | Bounded **formatting retry**: the model is asked to re-emit its answer in the required schema. | if the bound is exhausted: `FAILED / invalid_model_output` |
| Tool-call or iteration limit reached | **Terminal, immediately.** No forced final diagnosis after the limit. | `FAILED / step_limit_exceeded` |

**R2, unchanged:**

- A diagnosis rejected by the validator ends as `outcome = FAILED`,
  `failure_reason = validation_rejected`, `root_cause = None`.
- It is **never** recorded as `ABSTAINED`. An investigator must not be able to
  turn a rejected diagnosis into a "correct abstention".
- The rejected proposal and every rejection (code, message, evidence IDs) are
  preserved in the trace.

**The formatting retry is not a retry after validation rejection.** It happens
*before* validation and only concerns whether the model's output parses into
the diagnosis schema. It does not run tools, does not see validator rejection
codes, and does not get a second chance at a claim the validator has judged.
Each formatting attempt is a trace step; `proposed_diagnosis` is set only from
the output that parses, so it is validated exactly once and the approved trace
shape (one `proposed_diagnosis`, one `validation`, DOMAIN_MODEL.md §5.9) is
unchanged.

**Not part of the accepted defaults (Proposed, ADR-012):** a *separate*
invalid-model-output budget for invalid tool requests, which would end the run
with `FAILED / invalid_model_output` before the tool-call or iteration limit is
reached. It is listed in §7.3 and is not approved.

Invalid tool requests and unparseable diagnosis output are handled separately.
Invalid tool requests happen in the tool loop and count against the tool-call
and iteration budgets. Unparseable diagnosis output happens after the loop and
is governed only by the formatting-retry bound. The two do not share a counter.

The number of formatting retries and all other numeric limits are still open
(§11).

---

## 4. Investigation state

The state is explicit, typed and JSON-safe. It is the only memory the agent has
between steps.

| Field | Content | Notes |
|---|---|---|
| `incident_id` | `IncidentId` | fixed for the run |
| `incident_summary` | title, severity, reported service, window | from `get_incident_details()`-equivalent data; no scenario labels exist in `Incident` |
| `topology_summary` | service IDs, kinds, edges with kind and criticality | domain fields only (§5.2); **no** request shares or timeouts, which are hidden scenario configuration |
| `observations` | ordered tool results (bounded summaries) | untrusted text kept clearly delimited (§7.2) |
| `evidence_ids_seen` | set of `EvidenceId`s returned by tools | the agent may only cite IDs from here; the validator re-checks independently |
| `tool_calls_used`, `iterations_used` | counters | compared against limits on every routing decision |
| `errors` | tool / parse / validation errors so far | |
| `proposed_diagnosis` | `ProposedDiagnosis \| None` | set by Generate Structured Diagnosis |
| `validation` | `ValidationReport \| None` | set by the validator |
| `trace_steps` | append-only | becomes `InvestigationTrace.steps` |

**Evidence objects are not stored in graph state.** State holds evidence IDs and
JSON-safe dumps only. `LogEvent` cannot be pickled or deep-copied
(MappingProxyType; see IMPLEMENTATION_LOG 2026-11-28), and LangGraph
checkpointing may need to copy or serialize state. This was flagged as a risk in
the evidence mutation-safety review and is resolved here by design; it must be
verified when the graph is built.

---

## 5. Diagnostic tools

### 5.1 Common contract

Every tool:

- Has a **typed input model** (Pydantic, `extra="forbid"`, strict types) and a
  **typed output model**.
- Accepts only allow-listed context types at its entry point
  (`SealedEvidenceStore`, `ServiceTopology`, `IncidentId`, its typed input),
  checked with `isinstance` (positive type guard, DOMAIN_MODEL.md §6.2). Passing
  `GroundTruth`, `SimulationOutput` or a duck-typed fake raises `TypeError` (T8).
- Is **read-only**: it queries the sealed store and topology and never writes.
- Is **scoped to the current incident**: an `incident_id` argument that differs
  from the run's incident is rejected.
- Returns **actual simulated data** from the sealed evidence store, never
  canned or hard-coded responses, and never data derived from `GroundTruth`.
- Returns the **evidence IDs** behind its output so that claims can be cited
  and validated.
- Bounds its output (record count and text length) and reports truncation
  explicitly.
- Is deterministic: the same store and arguments give the same output.

### 5.2 The six planned tools

| # | Tool | Purpose | Reads | Output (planned) | Depends on |
|---|---|---|---|---|---|
| 1 | `get_incident_details()` | Incident context | `Incident` | ID, title, severity, status, reported service, detection time, window | `Incident` (implemented) |
| 2 | `get_service_health()` | Liveness / readiness / dependency check results for a service in the window | `HealthCheckResult` evidence | per check: evidence ID, check type, status, target, response time, `detail` (untrusted) | `HealthCheckResult` (implemented), sealed store (not built) |
| 3 | `query_service_logs()` | Filtered log events for a service | `LogEvent` evidence | bounded list: evidence ID, timestamp, level, `error_type`, attributes, `message` (untrusted) | `LogEvent` (implemented), sealed store (not built) |
| 4 | `get_service_metrics()` | Metric snapshots for a service | `MetricSnapshot` evidence | per snapshot: evidence ID, timestamp, metric values | `MetricSnapshot` (implemented, ADR-013 M4), sealed store (not built) |
| 5 | `inspect_dependencies()` | Direct dependencies and dependents of a service | `ServiceTopology` | edges with direction, kind, criticality | `ServiceTopology` (implemented) |
| 6 | `analyse_error_patterns()` | Deterministic aggregation of error logs for a service or the whole incident | `LogEvent` evidence | counts by `error_type`, level and selected attributes (e.g. `dependency`), first/last seen, example evidence IDs | `LogEvent` (implemented), sealed store (not built) |

Notes:

- `inspect_dependencies()` returns **domain** topology only (DOMAIN_MODEL.md
  §5.2). Request shares, timeouts, hit ratios and thresholds are scenario
  configuration recorded in `GroundTruth.resolved_config` and must not be
  exposed.
- `analyse_error_patterns()` aggregates; it does not diagnose. It must not embed
  rules-engine conclusions or category names, otherwise the agent would be
  evaluated on the rules engine's answer (see R9 in DOMAIN_MODEL.md §7).
- Exact argument names, filters (time range, level, metric names) and output
  limits are fixed when the tools are built. They are not specified here to
  avoid inventing contracts ahead of the sealed store and `MetricSnapshot`.

### 5.3 Tool-call validation

Before any tool runs, the executor checks, deterministically:

1. The tool name is one of the six above. Anything else is rejected and
   recorded; it is never resolved dynamically (no `getattr`/import by name from
   model output).
2. The arguments parse into that tool's input model (`extra="forbid"`, strict).
3. Every `service_id` exists in the topology; any time range lies within the
   incident window; any limit is within the tool's maximum.
4. The tool-call and iteration budgets are not exhausted.

A rejected call is a trace step with an error, and it counts against the budget.

### 5.4 What the tools cannot do

- No shell commands, subprocesses, file-system writes or network calls.
- No infrastructure operations (restart, scale, deploy, config change).
- No access to `GroundTruth`, `SimulationOutput`, scenario definitions or
  evaluation data.
- No remediation actions (§8).

---

## 6. Structured output and deterministic validation

### 6.1 Structured diagnosis

The model's final answer must parse into a schema, not free text:

- **Diagnosis:** `root_cause` (`RootCauseCategory` + `component_id`) and the
  cited supporting evidence IDs. Becomes `ProposedDiagnosis` in the trace.
- **Abstention:** `abstention_reason` (`insufficient_evidence` |
  `contradictory_evidence`).

Supporting/contradicting evidence fields and confidence on
`InvestigationResult` are added in the evidence-validation milestone, as already
planned in DOMAIN_MODEL.md §5.8. Any confidence value the model emits is
recorded but is **not** used to accept or reject a diagnosis.

### 6.2 Deterministic evidence validator

The validator is plain Python in `diagnostics/`. It receives the proposal, the
sealed store and the topology. It does **not** receive `GroundTruth`, and it does
**not** call the LLM. The model therefore cannot validate its own diagnosis.

Planned checks, using the rejection codes already named in DOMAIN_MODEL.md §5.9:

| Code | Check |
|---|---|
| `unknown_evidence_id` | every cited ID exists in the sealed store |
| `foreign_incident_evidence` | every cited ID belongs to this incident |
| `incompatible_component` | the component is permitted for the category (§5.4 table, checked with topology) |
| `missing_dependency_health_evidence` | `application_latency_regression` on X cites healthy evidence for every direct dependency of X (§5.4.1) |

Further checks may be added in the evidence-validation milestone; each new code
is a reviewed change.

The validator answers "is this claim **supported by the observable evidence** and
consistent with the domain rules?" It does not answer "is this claim **correct**?"
Correctness is only decided by evaluation (§9).

---

## 7. Safety boundaries

### 7.1 GroundTruth isolation

Unchanged from ADR-003 / DOMAIN_MODEL.md §6.2, and applying fully to the agent:

- `investigation/` and `diagnostics/` cannot import `simulation/` or
  `evaluation/` (T1, AST test; T10, `sys.modules` check in a fresh subprocess).
- Tool and investigator entry points reject non-allow-listed types (T4, T8).
- T9's agent variant runs the full graph with a **stubbed model** (no Ollama
  needed) and asserts no canary or label string appears in any tool output,
  trace or result.

### 7.2 Untrusted content

Log `message`, health-check `detail` and any other diagnostic text are
**untrusted input** (ADR-006). They may contain text crafted to look like
instructions (prompt injection).

- Untrusted text is passed to the model inside clearly delimited data sections
  and labelled as data, never concatenated into instructions.
- Untrusted text can never change the tool allowlist, the limits, the routing,
  or the validator. Those are code, not prompt.
- A tool call "requested" by log content is still just a model request and goes
  through §5.3 like any other.
- Output size limits bound how much untrusted text reaches the model.
- Adversarial evidence (evidence role `adversarial`, DOMAIN_MODEL.md §6.1) is
  part of the planned evaluation scenarios.

### 7.3 Bounds

| Limit | Exceeded → |
|---|---|
| maximum tool calls per investigation | `FAILED / step_limit_exceeded` |
| maximum agent iterations | `FAILED / step_limit_exceeded` |
| invalid tool request budget: the separate invalid-model-output budget (**Proposed**, ADR-012; not an accepted default) | `FAILED / invalid_model_output` |
| formatting-retry bound: retries of an unparseable structured diagnosis (**Proposed** value, Q6; the retry itself is an accepted default, §3.3) | `FAILED / invalid_model_output` |
| per-tool output size | truncated, truncation reported in output |
| per-call and per-investigation wall-clock time | `FAILED / timeout` |
| tool execution exception (not a limit; listed for completeness) | `FAILED / tool_error`, immediately |

The two invalid-output rows are independent limits with separate counters.
Invalid tool requests never use up formatting retries, and formatting retries
never use up the invalid tool request budget.

The numeric values are **not decided**. They are set in investigator
configuration once the model is selected and benchmarked; they are not
constants scattered through the code.

---

## 8. Remediation boundary

Remediation is a **separate subsystem** (`sentinelops.remediation`, later):

- The investigator graph has no remediation node and no remediation tool.
- Remediation actions come from an explicit allowlist and require human
  approval before execution.
- An investigation result may later be an *input* to a remediation proposal; the
  investigator never executes anything.

---

## 9. Evaluation boundary

- Evaluation (`sentinelops.evaluation`, the sole reader of `GroundTruth`)
  compares each `InvestigationResult` with `GroundTruth` after the run.
- Metrics are those already fixed in DOMAIN_MODEL.md §5.8: top-1 accuracy,
  correct abstention rate, failure rate and validation rejection rate, reported
  separately.
- Evaluation re-verifies the sealed store fingerprint after each run (§6.3).
- The rules-engine baseline and the LLM investigator are evaluated with the same
  scenarios, tools and validator, so results are comparable.

---

## 10. Model selection (pending)

- The model runs locally through Ollama. No hosted LLM APIs are used.
- **No model has been selected and no benchmark has been run.** The choice is
  made only after benchmarking candidate models on the development hardware,
  covering at least structured-output reliability, tool-call validity, latency
  per step and memory fit, alongside investigation quality on the evaluation
  scenarios.
- Results will be recorded in `engineering/AI_EXPERIMENTS.md` and
  `engineering/TEST_RESULTS.md` when they exist.
- The graph is built and tested first against a stubbed model, so isolation and
  routing tests do not depend on Ollama.

---

## 11. Open questions

Still unresolved. Numbering is kept from the 2026-12-02 draft for traceability.

| # | Question | Why it matters |
|---|---|---|
| Q5 | Exact typed tool input and output schemas, especially filters for `query_service_logs()` and `get_service_metrics()`. | Depends on the sealed store, which is not built yet. `MetricSnapshot` exists (ADR-013 M4), and its metric set per service is fully decided (ADR-013 D19–D21, implemented in M5). |
| Q6 | Numeric limits (tool calls, iterations, invalid outputs, formatting retries, timeouts, output size). | Set only after the model is chosen by benchmarking. |
| Q7 | Should `analyse_error_patterns()` cover the whole incident or one service per call? | Affects how much the agent can learn in one step and the size of untrusted output. |
| Q8 | LangGraph checkpointing: in-memory only for the MVP, or persisted? | ADR-009 defers persistence; checkpoint state must stay JSON-safe either way (§4). |

### 11.1 Decided (2026-12-03)

| # | Question | Decision (§3.3) |
|---|---|---|
| Q1 | Retry after evidence-validation rejection? | No retry for the MVP. |
| Q2 | Abstain after rejection? | No. A rejection remains `FAILED / validation_rejected`. |
| Q3 | Behaviour when the step limit is reached? | Immediate `FAILED / step_limit_exceeded`; no forced final diagnosis. |
| Q4 | Are tool execution errors retryable? | No. Terminal `FAILED / tool_error`. |
