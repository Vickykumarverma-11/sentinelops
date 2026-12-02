# Architecture Decision Records

Status values: **Proposed** → **Accepted** / **Rejected** / **Superseded**.
"Accepted" is used only where the developer explicitly approved the decision.

Full design: [`docs/architecture/DOMAIN_MODEL.md`](../docs/architecture/DOMAIN_MODEL.md) (v0.3).
Planned investigator: [`docs/architecture/AI_INVESTIGATOR.md`](../docs/architecture/AI_INVESTIGATOR.md).

## Index

| ADR | Title | Status |
|---|---|---|
| 001 | Modular monolith; package layout | **Accepted** (layout, review Q2) |
| 002 | Pydantic v2 domain; no framework/LLM imports in domain | Proposed |
| 003 | GroundTruth isolation (static + runtime) | **Accepted** (requirement + runtime tests) · test design Proposed |
| 004 | Topology, edge semantics, failure propagation, fallback protection | **Accepted** (2026-11-27, with clarifications + R1) |
| 005 | Root-cause categories | **Accepted** (review Q1) · v0.1 version Superseded |
| 006 | Deeply immutable, incident-scoped, untrusted evidence; canonical fingerprint | **Accepted** (requirement) · mechanism Proposed |
| 007 | Deterministic simulation | **Accepted** (requirement) · enforcement Proposed |
| 008 | Metrics as enum-keyed mapping | Proposed |
| 009 | No persistence in the domain milestone | Proposed |
| 010 | HealthCheckResult evidence type | **Accepted** (review Q3) · field design Proposed |
| 011 | Investigation outcome separate from root cause; validation rejection | **Accepted** (requirement + R2) |
| 012 | LangGraph AI investigator architecture (planned) | Single-agent direction **Accepted** (2026-12-02) · MVP workflow defaults **Accepted** (2026-12-03) · detailed design Proposed · implementation not started |

---

## ADR-001: Modular monolith; package layout

- **Status:** Accepted for layout (2026-11-27, review Q2). Modular-monolith choice Proposed.
- **Context:** One developer, 15-day MVP, local-only, ₹0 budget.
- **Decision:** One package `sentinelops` at `backend/src/sentinelops/`
  (`domain`, `evidence`, `simulation`, `diagnostics`, `investigation`,
  `remediation`, `evaluation`, `api`). Tests go in `backend/tests/`. Top-level
  `simulation/` holds scenario definitions and fixtures (data only). Top-level
  `evaluation/` holds datasets, benchmarks and generated reports (data only).
  Evaluation *logic* lives in the package. The simulated microservices are data,
  not processes.
- **Alternatives:** Real microservices (operational overhead without diagnostic
  value); flat scripts (no boundaries).
- **Consequences:** Boundaries are enforced by an import-boundary test (ADR-003),
  not by the network. The `src/` layout prevents accidentally importing
  uninstalled code.

## ADR-002: Pydantic v2 domain models; no framework/LLM imports in domain

- **Status:** Proposed (2026-11-27)
- **Decision:** Domain types are Pydantic `BaseModel`s with `extra="forbid"`.
  Evidence and value objects are `frozen=True`. `domain/` imports only stdlib and
  pydantic. API schemas are separate models.
- **Alternatives:** dataclasses plus manual validation; reusing domain models as API schemas.
- **Consequences:** Accepted coupling to Pydantic. Domain is testable without a web server or LLM.

## ADR-003: GroundTruth isolation

- **Status:** Requirement **Accepted** (2026-11-27). Enforcement mechanism Proposed.
- **Context:** If the investigator or tools can see labels, every evaluation
  metric is invalid.
- **Decision:**
  - `GroundTruth` lives in `sentinelops.simulation.ground_truth`.
  - The generator returns `SimulationOutput(store, ground_truth)`, and only the
    sealed store goes to diagnostics.
  - `diagnostics`, `investigation`, `remediation`, `evidence` and `domain` must
    not import `simulation` or `evaluation`.
  - Incident IDs are opaque hashes of `(scenario_id, seed)`.
  - Tool and investigator entry points use **positive runtime type guards**: an
    allow-list of accepted types, checked with `isinstance`, raising `TypeError`
    otherwise.
- **Enforcement — static tests:**
  - T1: AST import-boundary test.
  - T2: no label field names in tool/evidence JSON schemas.
  - T3: no scenario id, category or role strings in serialized observable data.
  - T4: entry-point type hints contain only allow-listed types.
- **Enforcement — runtime tests (added 2026-11-27, developer requirement):**
  - T8: passing `GroundTruth`, `SimulationOutput` or a duck-typed fake to any
    entry point raises `TypeError`.
  - T9: canary labels planted in `GroundTruth` never appear in any tool output,
    `InvestigationTrace` or `InvestigationResult` after a full run.
  - T10: in a fresh subprocess, an investigation run from a serialized fixture
    leaves `sentinelops.simulation` and `sentinelops.evaluation` absent from
    `sys.modules`.
- **Consequences:** This is not a security sandbox (in-process Python can reach
  anything), which is documented as a limitation. The guarantee that matters is
  what reaches the LLM (tool outputs) and what is recorded (traces), and both
  are checked at runtime. T9's agent variant waits for the investigator milestone.

## ADR-004: Topology, edge semantics, failure propagation and fallback protection

- **Status:** **Accepted** (2026-11-27). Developer approved all five services
  and edges E1–E7, with clarifications; R1 approved with refinement.
- **Context:** The investigator must tell root causes apart from propagated
  failures and misleading signals. That requires explicit, documented
  propagation semantics, not ad-hoc generation.
- **Decision — topology:**
  - Edges point caller → callee. Faults propagate to dependents. No
    "upstream/downstream" in code. The topology must be acyclic.
  - E1 order→payment (hard)
  - E2 order→inventory (hard)
  - E3 order→database (hard)
  - E4 payment→database (hard)
  - E5 inventory→database (hard)
  - E6 inventory→redis (soft, falls back to E5)
  - E7 order→redis (soft, falls back to E3)
- **Decision — propagation:**
  - **Hard edge:** callee failure produces caller errors in proportion to
    request share. A slow callee raises caller latency, and requests beyond the
    caller timeout become timeout errors.
  - **Soft edge (clarification 1):** the caller stays **available**. Liveness
    and readiness stay healthy and there are no cache-attributable errors. Its
    **latency and resource consumption** degrade (DB round-trips, held
    connections, query volume, CPU), and fallback load moves to `database`.
  - **Dependency checks (clarification 2):** a `dependency` health check
    records a *caller's* ability to reach a *specific target*. It is a separate
    observation from the target's own liveness/readiness, and it may disagree
    with them. Readiness covers only a service's own resources.
- **Decision — configuration (clarification 3):** request shares, timeouts,
  cache hit ratios, resource limits and health thresholds come from **explicit
  scenario configuration**, validated by a strict schema. Omitted values fall
  back to a named, documented baseline profile. The fully resolved config is
  recorded in `GroundTruth.resolved_config`. No numeric propagation constants
  live in simulator code.
- **Decision — fallback protection (R1):**
  - A scenario may enable `fallback_protection` with a configurable
    `db_connection_utilisation_ceiling`. The protected Redis fallback scenario
    uses 0.85. This is **not** a universal system rule.
  - **Reject, don't clamp:** if the configured parameters imply peak
    utilisation above the ceiling, generation fails with
    `ScenarioConfigurationError`. Silent clipping would invent a protection
    mechanism and produce internally inconsistent metrics.
  - Recorded independently:
    - fallback request volume (`cache_fallback_requests_per_s`, callers)
    - additional database load (`db_queries_per_s` observable; attributable
      delta in the hidden `GroundTruth.propagation`)
    - connection utilisation (`db_connection_utilisation`, consistent with
      `active/max`)
  - Test T7: Redis failure raises DB load above baseline, utilisation stays
    ≤ ceiling and < 1.0, there are no `PoolTimeoutError`s, DB readiness is never
    unhealthy, and a breaching config raises.
  - Full cascading failure (`redis_outage_cascade`) is deferred to a separately
    labelled future scenario with an explicit causal chain in ground truth.
- **Alternatives considered:**
  - Hard-coded global 85% cap: rejected by review, because it hides the
    parameter and constrains unrelated scenarios.
  - Clamping demand at the ceiling: rejected, for the inconsistency above.
  - Allowing a cascade in MVP: rejected, because ground truth becomes arguable.
- **Consequences:** Soft edges produce realistic misleading DB evidence while
  ground truth stays unambiguous. Not modelled: retry storms, circuit-breaker
  state, replicas, cycles, concurrent incidents.

## ADR-005: Root-cause categories

- **Status:** **Accepted** (2026-11-27, review Q1). Supersedes the v0.1 version,
  which included `api_latency_spike`.
- **Decision:**
  - `RootCause` is a frozen `(category, component_id)` value object, used for
    both ground truth and claims.
  - Closed categories, each with its permitted component:
    - `database_connection_exhaustion` (database kind)
    - `redis_outage` (cache kind)
    - `payment_service_failure` (`payment-service`)
    - `application_latency_regression` (application kind): an application-level
      performance regression, e.g. a bad simulated deployment, while its
      dependencies stay healthy.
  - Latency spike is only an observable symptom.
  - No `unknown`/`abstain` member.
  - **Verification rule:** an `application_latency_regression` claim on X is
    rejected unless it cites healthy-status evidence for **every direct
    dependency** of X, hard and soft, within the incident window.
- **Consequences:** Every category names a mechanism, not a symptom. The
  verification rule is implemented in the evidence-validation milestone.

## ADR-006: Deeply immutable, incident-scoped, untrusted evidence

- **Status:** Requirement **Accepted** (2026-11-27). Mechanism Proposed.
- **Decision:**
  - Evidence IDs look like `{incident_id}-{LOG|MET|HC}-{nnnn}`, so cross-incident
    references are detectable.
  - Models are `frozen=True`. Mapping fields are wrapped in `MappingProxyType`
    and sequences are tuples. `frozen` alone doesn't protect nested dicts.
  - `EvidenceStore` is append-only until `seal()`, which computes a SHA-256
    fingerprint of the **canonical serialization**. After that, adds raise and
    there are no update or delete operations.
  - Canonical serialization (DOMAIN_MODEL.md §6.5):
    - JSON with sorted keys, compact separators, UTF-8, `allow_nan=False`
    - schema-versioned envelope
    - evidence sorted by ID, not insertion order
    - UTC datetimes with fixed 6-digit microseconds and `Z`
    - shortest round-trip float repr, `-0.0` normalized
    - explicit `null`s
    - SHA-256 hex digest
  - Evaluation re-verifies the fingerprint after each investigation.
  - Log `message` and health `detail` are untrusted, size-bounded, stored
    verbatim and never interpreted.
- **Consequences:** Tamper-evident evidence. Risk R8: `MappingProxyType`
  serialization needs a spike, with a tuple-of-pairs fallback.

## ADR-007: Deterministic simulation

- **Status:** Requirement **Accepted** (2026-11-27). Enforcement Proposed.
- **Decision:** An explicit `random.Random(seed)` instance and a
  `SimulatedClock(base_time)`. No global `random` state, `datetime.now()`,
  `datetime.utcnow()`, `date.today()`, `time.time()`, `uuid4()`, `secrets` or
  `os.urandom` in `simulation/`.
- **Enforcement:**
  - T5: AST scan of `simulation/` for forbidden calls.
  - T6: same `(scenario, seed)` gives byte-identical canonical serialization
    and fingerprint, verified in two subprocesses with **different
    `PYTHONHASHSEED`** values (catches accidental `set` iteration order).

## ADR-008: Metrics as enum-keyed read-only mapping

- **Status:** Proposed (2026-11-27)
- **Decision:** `MetricSnapshot.values: Mapping[MetricName, float]`, backed by a
  registry of unit, bounds and applicable service kinds.
- **Alternatives:** one typed field per metric; one class per service kind.
- **Consequences:** Typos are rejected by the enum. Applicability is checked in
  the cross-object validator.

## ADR-009: No persistence in the domain milestone

- **Status:** Proposed (2026-11-27)
- **Decision:** In-memory only. SQLite (and whether SQLAlchemy is justified) is
  decided when the API milestone needs persistence.

## ADR-010: HealthCheckResult evidence type

- **Status:** **Accepted** (2026-11-27, review Q3). Field design Proposed.
- **Decision:**
  - Immutable evidence with `check_type` = `liveness` (process up), `readiness`
    (can serve using its *own* resources) or `dependency` (can this caller use
    target T).
  - `target_service_id` is required iff the check type is `dependency`, and must
    match a real edge.
  - `unknown` means not observed (`response_time_ms` = None).
  - No probe intervals, restart policies or orchestration semantics.
- **Consequences:** Allows realistic contradictions. "Live + ready + dependency
  unhealthy" is the signature of a propagated failure. Also supplies the evidence
  needed for ADR-005's verification rule.

## ADR-011: Investigation outcome separate from root cause; validation rejection

- **Status:** **Accepted** (2026-11-27, requirement + review R2).
- **Decision:**
  - `InvestigationResult.outcome` is `DIAGNOSED` | `ABSTAINED` | `FAILED`.
  - `root_cause` is present iff `DIAGNOSED`.
  - `abstention_reason` (`insufficient_evidence` | `contradictory_evidence`) is
    present iff `ABSTAINED`.
  - `failure_reason` is present iff `FAILED`.
  - **R2:** a diagnosis rejected by evidence validation is recorded as
    `outcome = FAILED`, `failure_reason = validation_rejected`, and is never
    counted as `ABSTAINED`.
  - The original proposed diagnosis (root cause + cited evidence IDs) and every
    validator rejection (code, message, evidence IDs) are preserved in the
    `InvestigationTrace`. Invariant: `validation_rejected` implies a proposed
    diagnosis and at least one rejection in the trace.
  - Evaluation reports, separately:
    - top-1 accuracy
    - correct abstention rate
    - overall failure rate
    - **validation rejection rate** (÷ all investigations, and ÷ investigations
      that proposed a diagnosis)
  - `GroundTruth.expected_outcome` uses a separate `ExpectedOutcome` =
    `diagnose` | `abstain`.
  - Incident status mapping: DIAGNOSED→`diagnosed`, ABSTAINED→`inconclusive`,
    FAILED→`open`.
- **Consequences:** A crashing or hallucinating investigator can't score as
  "correctly abstained". Every rejected diagnosis stays auditable, and the
  rejection rate becomes a first-class signal of LLM reliability.

## ADR-012: LangGraph AI investigator architecture (planned)

- **Status:** recorded per part.

  | Part | Status |
  |---|---|
  | Single-agent LangGraph architecture direction | **Accepted** (2026-12-02, developer instruction) |
  | MVP workflow defaults (terminal and retry behaviour, AI_INVESTIGATOR.md §3.3) | **Accepted** (2026-12-03, developer review) |
  | Detailed implementation design | **Proposed** |
  | Implementation | **Not started.** No LangGraph, LangChain or Ollama dependency is installed. |

  Acceptance of the direction does **not** approve every graph detail, numeric
  limit or tool schema in AI_INVESTIGATOR.md. Those remain Proposed until
  reviewed individually.
- **Context:** The domain contracts (ADR-003, 004, 005, 006, 010, 011) are
  approved and the core domain models are implemented. The investigator's
  architecture needs to be fixed before implementation so that it is built on
  those contracts rather than around them.
- **Decision — architecture direction (Accepted):**
  - One primary LangGraph investigator agent; no multi-agent orchestration in
    the MVP.
  - A locally hosted Ollama model. The model is selected **only after**
    benchmarking on the development hardware. No model is selected and no
    benchmark has been run.
  - Six structured, read-only diagnostic tools: `get_service_health()`,
    `query_service_logs()`, `get_service_metrics()`, `inspect_dependencies()`,
    `analyse_error_patterns()`, `get_incident_details()`. They return actual
    simulated data from the sealed evidence store and the domain topology, never
    `GroundTruth`.
  - Explicit investigation state.
  - Conditional graph routing.
  - Bounded tool calls and investigation iterations.
  - Structured investigation output.
  - Deterministic evidence validation outside the LLM, in `diagnostics/`,
    using the store and topology only. The LLM cannot validate its own
    diagnosis.
  - Tool names and arguments are validated before execution. No shell
    commands or infrastructure operations.
  - Log messages, health-check details and other diagnostic text are untrusted
    input.
  - Remediation stays a separate, allowlisted, approval-gated subsystem with no
    node or tool in the investigator graph.
  - Evaluation alone compares investigator output with hidden `GroundTruth`.
- **Decision — MVP workflow defaults (Accepted 2026-12-03):**
  - Evidence-validation rejection is terminal: `FAILED / validation_rejected`.
    No retry after rejection and no abstention after rejection.
  - A tool execution exception is terminal: `FAILED / tool_error`.
  - Invalid tool names or arguments are recorded, count against the budgets,
    and the run continues only while the configured limits permit.
  - An unparseable structured diagnosis may get a bounded **formatting retry**.
    This happens before validation and is not a retry after validation
    rejection.
  - Reaching the tool-call or iteration limit ends the run immediately with
    `FAILED / step_limit_exceeded`. No forced final diagnosis.
- **Proposed (not yet approved):**
  - The node breakdown and routing table in AI_INVESTIGATOR.md §3.1–§3.2.
  - The state field list (§4), including carrying evidence as IDs and
    JSON-safe dumps rather than model instances (LogEvent is not picklable).
  - The common tool contract and per-tool outputs (§5); exact typed input and
    output schemas are still open (Q5).
  - Numeric limits, including the formatting-retry bound (Q6, after model
    benchmarking).
  - The separate invalid-model-output budget.
  - `analyse_error_patterns()` scope (Q7) and checkpoint persistence (Q8).
- **Unchanged:** R2 (ADR-011) applies as approved. A validator rejection is
  `FAILED / validation_rejected`, never `ABSTAINED`, and the rejected proposal
  and its rejections are preserved in the trace. Because there is no retry
  after rejection, the approved `InvestigationTrace` shape (one
  `proposed_diagnosis`, one `validation`) needs no change.
- **Alternatives considered:** multi-agent graph (more moving parts, harder to
  evaluate, no clear diagnostic benefit at five services); letting the LLM
  self-check its diagnosis (circular, not deterministic); hosted LLM APIs
  (outside the local-only constraint); retry after validation rejection
  (rejected for MVP: needs a trace-shape change and complicates the validation
  rejection rate).
- **Consequences:** The rules-engine baseline and the agent share tools,
  validator and evaluation, so they are directly comparable. Isolation tests
  T8–T10 cover the agent entry points; T9's agent variant runs with a stubbed
  model so it does not need Ollama.

## ADR — Deterministic and Atomic Scenario Fixture Loading

### Decision
Scenario fixtures are discovered recursively from the public scenario directory and processed in sorted path order.

All fixture files must be parsed and validated before any scenario is registered.

ScenarioRegistry provides register_many() to validate an entire batch, detect duplicates and update registry state only after successful validation.

### Rationale
- Prevent partial scenario registration.
- Ensure deterministic fixture processing.
- Keep fixture parsing separate from registry responsibilities.
- Fail clearly when scenario definitions are invalid.

### Boundaries
- Public scenario metadata is loaded separately from hidden GroundTruth.
- The fixture loader does not seal the registry.
- Atomicity covers validation and duplicate failures in the current single-process registry; it is not a concurrency or database transaction guarantee.
