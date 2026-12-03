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
| 008 | Metrics as enum-keyed mapping | Proposed · mechanism adopted with amendments by ADR-013 (2026-12-04) |
| 009 | No persistence in the domain milestone | Proposed |
| 010 | HealthCheckResult evidence type | **Accepted** (review Q3) · field design Proposed |
| 011 | Investigation outcome separate from root cause; validation rejection | **Accepted** (requirement + R2) |
| 012 | LangGraph AI investigator architecture (planned) | Single-agent direction **Accepted** (2026-12-02) · MVP workflow defaults **Accepted** (2026-12-03) · detailed design Proposed · implementation not started |
| 013 | Metric contract reconciliation | D1–D9 **Accepted** (2026-12-04) · applicability TBDs and Q-M1–Q-M8 unresolved · migration M1–M7 not started |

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

- **Status:** Proposed (2026-11-27). Mechanism adopted with amendments by
  ADR-013 (2026-12-04): domain location, float values, `values` field, enum
  keys, applicability by kind. The text below is unchanged.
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

## ADR-013: Metric contract reconciliation

- **Status:** recorded per part.

  | Part | Status |
  |---|---|
  | Decisions D1–D9 | **Accepted** (2026-12-04, developer instruction) |
  | Applicability entries marked **TBD** in the MetricName table | **Unresolved** — need developer approval |
  | Open questions Q-M1 to Q-M8 | **Unresolved** |
  | Migration M1–M7 | **Planned. Not started.** The current code does **not** conform to this ADR. |

- **Context:**
  - The metric code was built in `sentinelops.simulation.metrics`: commit `235a602` plus uncommitted work from 2026-12-03/04.
  - A read-only audit (2026-12-04) found it diverges from DOMAIN_MODEL §5.6, ADR-008 (Proposed) and ADR-004 R1 (Accepted).
  - **Current implementation, unchanged by this ADR:**
    - **`MetricSnapshot`:** defined in `simulation/metrics/models.py`. Its field `metrics` is a `Mapping[str, int | float]`, and empty mappings are accepted. It has no consistency rules.
    - **Registry:** `MetricDefinition`, `MetricRegistry` and a JSON loader, all in `simulation/metrics/`. Applicability is per **service ID**. There are 15 definitions, and the two `metric_definitions.json` copies are identical when parsed.
    - **Metric names:** several differ from the spec, for example `p95_latency_ms`, `active_connections` and `hit_rate`.
    - **Undocumented metrics:** four have no spec equivalent: `pool_timeout_count`, `query_latency_ms`, redis `availability` and redis `latency_ms`. `payment_failure_rate` is also not in the spec.
    - **Fallback and database metrics:** `fallback_request_rate` is on `redis-cache`, and there is no `db_connections_max`.
  - **Consequences of the divergence:**
    - The planned `get_service_metrics()` tool can't read `MetricSnapshot` without importing `simulation`, which DOMAIN_MODEL §2.2 forbids.
    - The p99 health classification and test T7 can't be expressed as specified.

- **Existing accepted decisions this ADR applies (unchanged):**
  - **ADR-004 R1:**
    - fallback request volume is `cache_fallback_requests_per_s` on the **callers**;
    - additional database load is `db_queries_per_s`;
    - connection utilisation is `db_connection_utilisation`, consistent with `active/max`;
    - test T7 (DOMAIN_MODEL §3.5).
  - **ADR-004 propagation (DOMAIN_MODEL §3.3):** `degraded` is defined by "p99 ≥ 2 × baseline p99". The scenario config key is `degraded_p99_multiplier` (§3.2.1).
  - **ADR-001 layout:** the top-level `simulation/` holds scenario definitions and fixtures (data only).
  - **ADR-003 / DOMAIN_MODEL §2.2:** `diagnostics`, `investigation` and `remediation` must not import `simulation` or `evaluation`.
  - **ADR-006 and DOMAIN_MODEL §6.5:** evidence is deeply immutable, with canonical serialization.

- **Decision (Accepted 2026-12-04):**
  - **D1 — Source of truth.** Approved architecture documents and accepted ADRs take precedence over the implementation. Accepted decisions are not changed just to keep code that was written recently.
  - **D2 — Domain registry (ADR-008 mechanism, "Option A").**
    - `MetricName`, the metric definitions, units, bounds and applicable service kinds belong in `domain/`. `MetricSnapshot` moves to `domain/metric_snapshot.py`.
    - All of these can be imported without importing `simulation`.
    - The JSON metric definition loader and the simulation `MetricRegistry` / `MetricDefinition` will be retired (M6).
  - **D3 — Values.**
    - `MetricSnapshot.values: Mapping[MetricName, float]`, read-only.
    - The field is named `values`, not `metrics`.
    - Keys are `MetricName` enum members, not arbitrary strings.
    - Values are floats only (ADR-008).
  - **D4 — Undocumented metrics are not part of the contract.**
    - `pool_timeout_count`, `query_latency_ms`, redis `availability` and redis `latency_ms` are removed or deferred. They are **not** reinterpreted as approved metrics.
    - For reference: the documents treat `PoolTimeoutError` as a log signal (§3.3, T7.3), and redis liveness as a `HealthCheckResult` (§3.4).
    - Bringing any of them back needs a new, reviewed decision.
  - **D5 — Fallback metric owner.**
    - `cache_fallback_requests_per_s` applies to **application services that have at least one `cache` dependency** in the topology.
    - In the approved topology these are `order-service` (E7) and `inventory-service` (E6). `payment-service` does not report it.
    - The rule is a service kind plus a topology condition. It is checked by the cross-object validator and is **never** a list of service IDs, which keeps it consistent with D7.
  - **D6 — Snapshot validation.**
    - `values` must be non-empty.
    - Each value must be finite and within its metric's bounds.
    - Within one snapshot:
      - `latency_p50_ms ≤ latency_p99_ms` when both are present;
      - `db_connections_active ≤ db_connections_max` when both are present;
      - `|db_connection_utilisation − db_connections_active / db_connections_max| ≤ 1e-9` when all three are present.
  - **D7 — Applicability by service kind**, not by service ID, plus the D5 topology condition for the fallback metric.
    - The documents state applicability for only some of the original v0.1/v0.2 metrics.
    - Missing entries are marked **TBD** below and are **not** inferred.
  - **D8 — CPU and memory deferred.** `cpu_utilization` and `memory_utilization` are left out of the MVP `MetricName` set. Bringing them back is a future decision.
  - **D9 — Canonical data location (ADR-001).**
    - The canonical scenario fixture is the top-level `simulation/scenarios/database_connection_exhaustion/scenario.json`, which the scenario tests already read.
    - The package copy `backend/src/sentinelops/simulation/scenarios/database_connection_exhaustion/scenario.json` parses to identical JSON (only whitespace differs) and is removed in M6.
    - Both `metric_definitions.json` copies are retired in M6, not moved.

- **Name mapping (current implementation → contract).** No code is changed by this ADR; renames happen in M4.

  | Current (service) | Contract | Basis |
  |---|---|---|
  | `request_rate` | `request_rate_rps` | §5.6 |
  | `error_rate` | `error_rate` | §5.6 (unchanged) |
  | `p95_latency_ms` | `latency_p50_ms`, `latency_p99_ms` | §5.6, §3.3, §3.4. p95 appears in no approved document, and p95 values cannot be converted to p50/p99. |
  | `active_connections` | `db_connections_active` | §5.6, §3.4, T7.1 |
  | `connection_utilisation` | `db_connection_utilisation` | §5.6 (R1), ADR-004 R1 |
  | `hit_rate` | `cache_hit_ratio` | §5.6 |
  | `fallback_request_rate` (redis-cache) | `cache_fallback_requests_per_s` (application services with a cache dependency) | ADR-004 R1, §3.5, D5 |
  | `pool_timeout_count`, `query_latency_ms`, `availability`, `latency_ms` | none | D4 |
  | `payment_failure_rate` | **unresolved** (Q-M5) | not in D4; §3.4 describes payment failure through `error_rate` plus the log `error_type` |
  | — (missing) | `db_connections_max`, `db_connection_wait_ms`, `db_queries_per_s`, `cache_connection_errors_per_s`, `latency_p50_ms`, `latency_p99_ms` | §5.6, §3.4, ADR-004 R1 |

- **MetricName MVP set and applicability.**
  - **What the cells mean:**
    - *Documented*: the cell cites the approved text.
    - *No (§5.6)*: the R1 table limits that metric to one kind.
    - **TBD**: the documents do not decide. It does **not** mean "not applicable".
  - **Units and bounds:** documented only for the three R1 metrics. The others are TBD (Q-M3).

  | MetricName | Unit / bounds | application | database | cache |
  |---|---|---|---|---|
  | `request_rate_rps` | TBD | TBD | TBD | TBD |
  | `error_rate` | TBD | Documented (§3.3 caller error_rate; §3.4 order, payment, inventory) | TBD | TBD |
  | `latency_p50_ms` | TBD | TBD | TBD | TBD |
  | `latency_p99_ms` | TBD | Documented (§3.3 classification; §3.4 regression on order/payment/inventory; inventory/order latency during redis outage) | TBD (§3.4 says "database: … latency up" but names no metric) | TBD |
  | `db_connections_active` | TBD | TBD | Documented (§3.4, §3.5, T7.1) | TBD |
  | `db_connections_max` | TBD | TBD | Documented (§3.4 exhaustion signal; §3.5 `active / max`) | TBD |
  | `db_connection_wait_ms` | TBD | TBD | Documented (§3.4) | TBD |
  | `db_connection_utilisation` | ratio, 0–1 (§5.6) | No (§5.6) | Documented (§5.6) | No (§5.6) |
  | `db_queries_per_s` | queries/s, ≥ 0 (§5.6) | No (§5.6) | Documented (§5.6) | No (§5.6) |
  | `cache_hit_ratio` | TBD | TBD | TBD | TBD (§3.2 gives hit ratio as edge configuration, not as a metric on a service) |
  | `cache_connection_errors_per_s` | TBD | TBD | TBD | TBD (§3.4 lists it as a redis-outage root-cause signal without saying which service reports it) |
  | `cache_fallback_requests_per_s` | req/s, ≥ 0 (§5.6) | Documented (§5.6), only with a cache dependency (D5) | No (§5.6) | No (§5.6) |

  Deferred (D8): `cpu_utilization`, `memory_utilization`.

- **Open questions (unresolved; need approval):**
  - **Q-M1 — Applicability TBDs.** Every TBD cell in the applicability columns above.
  - **Q-M2 — Completeness.** Must a snapshot contain **every** metric applicable to its service, or is any non-empty subset valid? §5.6 requires only "non-empty". The current simulation registry requires completeness.
  - **Q-M3 — Units and bounds** for the nine metrics that aren't from R1.
  - **Q-M4 — Integer input.** Under "float-only", is a Python `int` rejected, or accepted and stored as `float`? Precedent: `HealthCheckResult.response_time_ms` accepts `int` and stores `float` (BUG-003).
  - **Q-M5 — `payment_failure_rate`.** Map it to `error_rate`, or drop it?
  - **Q-M6 — Connection counts.** Must `db_connections_max` be > 0, which the utilisation ratio requires? Must the connection counts be whole numbers?
  - **Q-M7 — "Normal bounds".** §5.4.1 accepts "the dependency's own `MetricSnapshot` within normal bounds" as healthy evidence. No document defines "normal bounds". Registry bounds are validity bounds, not healthy ranges.
  - **Q-M8 — Healthy baseline.** The approved healthy baseline (`healthy-baseline-v1`, 2026-12-04) uses the current names. Values for the new metrics, and p50/p99 values in place of p95, need approval before M4.

- **Migration (planned; each step is separately reviewed and must keep the suite passing):**

  | Step | Scope |
  |---|---|
  | M1 | T1 import-boundary test (AST check of the DOMAIN_MODEL §2.2 table). Test only. |
  | M2 | Move `MetricSnapshot` unchanged to `domain/metric_snapshot.py`. Update imports. Extend the evidence identity and immutability tests to MET. No behaviour change. |
  | M3 | Add the domain `MetricName` enum and registry (unit, bounds, applicable kinds) for approved entries. Additive and unused at first. |
  | M4 | Migrate `MetricSnapshot` to `values: Mapping[MetricName, float]`, with non-empty validation and the D6 consistency rules. Migrate the generator, baseline, effects and tests in the same step. Needs Q-M2 to Q-M4, Q-M6 and Q-M8. |
  | M5 | Applicability validation by kind (cross-object validator in `evidence/validation.py`, including the D5 condition), plus T2. Needs Q-M1. |
  | M6 | Retire both `metric_definitions.json` copies, the JSON loader, and the simulation `MetricRegistry` / `MetricDefinition`. Remove the duplicate package `scenario.json` (D9). |
  | M7 | Scenario-specific fault parameters. |

- **Alternatives considered:**
  - **Hybrid registry, "Option B":** the contract in `domain/`, the data in simulation JSON. Rejected: diagnostics could not see units, bounds or applicability without importing `simulation`, and there would be two sources of truth.
  - **Amend the documents to match the code:** rejected by D1, because it would reverse ADR-004 R1 (Accepted).
  - **Keep `int | float` values:** rejected (ADR-008).
  - **Keep the four extra metrics:** rejected (D4), because they duplicate log and health-check evidence or have no documented meaning.

- **Consequences:**
  - The metric work from 2026-12-03/04 is partly superseded. The JSON loader and the per-service registry are retired.
  - `MetricEffect.metric_name` becomes a `MetricName` in M4.
  - The MET evidence ID format and the per-incident sequence are unaffected.
  - Test T7 and the §3.3 p99 health classification become expressible.
  - The renames must land **before** the sealed `EvidenceStore` and canonical serialization (§6.3, §6.5). Otherwise each rename would need a `schema_version` bump and would change fingerprints.
  - Until M4, DOMAIN_MODEL §5.6 describes the approved contract, **not** the code (risk R14).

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
