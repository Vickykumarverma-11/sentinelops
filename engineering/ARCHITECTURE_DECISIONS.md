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
| 013 | Metric contract reconciliation | D1–D9 **Accepted** (2026-12-04) · D10–D18 (Q-M2–Q-M6, Q-M8, issues A–D) **Accepted** (2026-12-04) · D19–D25 (Q-M1, rest of Q-M3, D15 correction, baseline v3, Q-M7 deferral, T2) **Accepted** (2026-12-05) · Q-M7 deferred · D26–D31 (M7 scope) **Accepted** (2026-12-05) · G1–G7 (M7 Stage 3) **Accepted** (2026-12-05) · M1–M6 implemented · M7 complete (2026-12-06; T7.3 deferred under D31) |
| 014 | Redis outage log planning; observable/hidden run boundary (M8.2) | **Accepted** (2026-12-12) · implemented, not committed |
| 015 | Health-check evidence for the redis outage; `service_id` clarification; partial outages deferred (M8.3) | **Accepted** (2026-12-12) · implemented, not committed |
| 016 | Rules-guided AI investigation (S9.2) | Proposed · implemented and committed (`9f5a65c`) |
| 017 | Local HTTP API, SQLite run store and Flutter Web dashboard (S10) | Proposed · implemented, committed (`9d59cdf`); §3 superseded by ADR-018 |
| 018 | Asynchronous investigation runs: SQLite lifecycle, in-process workers, polling (S10.1) | Proposed · implemented, not committed |
| 019 | Multi-fault deterministic simulation and rule families R7–R22 (S11) | Proposed · implemented, not committed |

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
    - *Status (2026-12-06, ADR-013 M7):* T7.1, T7.2 and T7.4–T7.6 are
      implemented. T7.3 (no `PoolTimeoutError`s, readiness never unhealthy) is
      deferred under ADR-013 D31, pending log and health-check generation.
    - *Clarification (2026-12-12, M8.3):* the health-check generation T7.3
      needed for the protected redis run was completed in M8.3 (ADR-015); the
      log half was completed in M8.2 (ADR-014). The deferred status above is
      kept as the 2026-12-06 record.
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
  | Implementation | **Implemented, not committed, pending review** (2026-12-18): S9 `graph-v1`, S9.1 `graph-v1.1`, S9.2 `graph-v2` (rules-guided, ADR-016). langgraph is installed; Ollama is used through its local HTTP API. |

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
  | Decisions D10–D18 (answers to Q-M2, Q-M3, Q-M4, Q-M5, Q-M6, Q-M8 and issues A–D) | **Accepted** (2026-12-04, developer approval before M4) |
  | Decisions D19–D25 (answers to Q-M1 and the rest of Q-M3, D15 correction, baseline v3, Q-M7 deferral, T2 contract) | **Accepted** (2026-12-05, developer approval before M5) |
  | Applicability entries | All decided by D19 (2026-12-05); no cell is TBD. `Applicability.TBD` remains available for future metrics. |
  | Open questions | Q-M1 to Q-M6 and Q-M8 **resolved**. Q-M7 **deferred** to the evidence-validation milestone (D24). |
  | Migration | M1–M3 done (commits `7a239b6`, `e360a1a`, `cc76943`). M4 done 2026-12-04 (commit `7cf9c7e`, rescoped by D17). M5 implemented 2026-12-05 (D19–D23, D25). M6 done 2026-12-05 (legacy metric definitions retired). M7 complete 2026-12-06 (D26–D31, G1–G7; Stages 2, 3 and 4 done; T7.3 deferred under D31). |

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
    - The JSON metric definition loader and the simulation `MetricRegistry` / `MetricDefinition` will be retired (M6). *Done in M6 (2026-12-05).*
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
  - **D7 — Applicability by service kind**, not by service ID, plus the D5 topology condition for the fallback metric. *(Its TBD cells are all resolved by D19, 2026-12-05.)*
    - The documents state applicability for only some of the original v0.1/v0.2 metrics.
    - Missing entries are marked **TBD** below and are **not** inferred.
  - **D8 — CPU and memory deferred.** `cpu_utilization` and `memory_utilization` are left out of the MVP `MetricName` set. Bringing them back is a future decision.
  - **D9 — Canonical data location (ADR-001).**
    - The canonical scenario fixture is the top-level `simulation/scenarios/database_connection_exhaustion/scenario.json`, which the scenario tests already read.
    - The package copy `backend/src/sentinelops/simulation/scenarios/database_connection_exhaustion/scenario.json` parses to identical JSON (only whitespace differs) and is removed in M6.
    - Both `metric_definitions.json` copies are retired in M6, not moved.
    - *Done in M6 (2026-12-05):* both JSON copies and the package `scenario.json` are deleted. The top-level fixture is the only copy, guarded by `tests/test_legacy_metric_retirement.py`.

- **Decision (Accepted 2026-12-04, developer approval before M4):**
  - **D10 — Completeness (Q-M2).** A snapshot must contain **every** metric documented as applicable to its service, and nothing else. Missing applicable metrics and unexpected metrics are both rejected. A metric whose applicability for the service's kind is TBD counts as unexpected.
  - **D11 — Documented metadata only (Q-M3, issue D).** *(Its "units and upper bounds stay open" part is resolved by D20, 2026-12-05.)*
    - Units, bounds and applicability come only from approved documents and approved decisions. Nothing is inferred.
    - **All 12 metrics are non-negative.** This is explicit validity metadata in the registry (`minimum = 0`), not a separate hidden rule.
    - Upper bounds: only `db_connection_utilisation` (≤ 1) is documented. Units are documented only for the three R1 metrics. The remaining units and upper bounds stay open (rest of Q-M3, M5).
  - **D12 — Numeric input (Q-M4).** `int` and `float` are accepted and stored as `float`. `bool`, `str`, `Decimal`, NaN, +inf and −inf are rejected. Keys must be `MetricName` members or their exact string values.
  - **D13 — `payment_failure_rate` dropped (Q-M5).** Payment-service failures are reported through `error_rate`, with the log `error_type` as the discriminator (DOMAIN_MODEL §3.4).
  - **D14 — Connection counts (Q-M6).**
    - `db_connections_active` and `db_connections_max` are whole-number counts (explicit `whole_number` registry metadata).
    - `db_connections_max > 0`. For a whole number this is recorded as the validity bound `minimum = 1`.
    - `0 ≤ db_connections_active ≤ db_connections_max` (the bound plus the D6 rule).
  - **D15 — Healthy baseline v2 (Q-M8).** *(Superseded 2026-12-05: its `db_queries_per_s` derivation is corrected by D22, and v2 is replaced by v3 in D23. v2's values are kept in DOMAIN_MODEL §5.6 as history.)* `healthy-baseline-v2` replaces v1. Its values are **designed simulation values, not measured production values**. Table in DOMAIN_MODEL §5.6.
  - **D16 — No snapshot without applicable metrics (issue A).** A service with no documented applicable metric gets **no** metric snapshot from the generator. In the approved topology that is `redis-cache`. No cache metric is invented to fill the gap. Ordering (timestamp, then service ID) and the single per-incident MET sequence are unchanged for the snapshots that are generated.
  - **D17 — Applicability validation moves into M4 (issue B).** Topology-aware validation (applicability by kind, the D5 cache-dependency condition, completeness and unexpected metrics) is implemented in M4, in `evidence/validation.py`. Snapshot-only rules (D3, D6, D11, D12, D14) stay in the domain model. The two layers stay separate.
  - **D18 — Generator and baseline migrate in M4 (issue C).** They use the domain contract. Obsolete validation calls on the simulation `MetricRegistry` are removed. The simulation registry, loader and JSON definitions are physically retired in M6 as planned. *Done 2026-12-05.*
  - **Q-M7 direction (not a full decision).** Validity bounds stay separate from healthy operating thresholds. The evidence validator must not derive healthy thresholds from hidden `GroundTruth` (the §3.3 thresholds live in scenario configuration). Observable pre-incident samples are to be investigated later.

- **Decision (Accepted 2026-12-05, developer approval before M5):**
  - **D19 — Applicability is fully decided (Q-M1).**
    - The final matrix is the MetricName table below. Every one of the 24 former TBD cells is decided.
    - New "applies" cells:
      - `request_rate_rps` and `latency_p50_ms` on application services;
      - `latency_p99_ms` on `database` (§3.4 "database: … latency up");
      - `cache_hit_ratio` and `cache_connection_errors_per_s` on application services with a `cache` dependency (D21).
    - All other former TBD cells are **not applicable**:
      - `error_rate` on database and cache (errors are observed at the callers, §3.3);
      - `request_rate_rps` on database and cache (the database's load is `db_queries_per_s`);
      - `latency_p50_ms` on database (no database p50 is defined) and on cache;
      - `latency_p99_ms` on cache;
      - the `db_*` connection metrics on application and cache (the pool belongs to the database);
      - the cache metrics on database and cache (D21).
    - Approved cells from D1–D18 are unchanged.
    - `Applicability.TBD` remains a supported state for future metric definitions. A TBD cell still counts as unexpected (D10), and that is tested.
  - **D20 — Units and upper bounds (rest of Q-M3).**
    - Units:
      - `req/s`: `request_rate_rps`, `cache_fallback_requests_per_s` (unchanged);
      - `ratio`: `error_rate`, `db_connection_utilisation` (unchanged), `cache_hit_ratio`;
      - `ms`: `latency_p50_ms`, `latency_p99_ms`, `db_connection_wait_ms`;
      - `connections`: `db_connections_active`, `db_connections_max`;
      - `queries/s`: `db_queries_per_s` (unchanged);
      - `errors/s`: `cache_connection_errors_per_s`.
    - The three R1 units are kept as approved.
    - Upper bound 1: `error_rate`, `cache_hit_ratio`, and `db_connection_utilisation` (unchanged).
    - Every other metric has **no upper bound, by decision**. After D20 an absent maximum always means "unbounded", never "undecided"; every metric has a unit.
    - Minimum 0 (D11), the whole-number counts and `db_connections_max ≥ 1` (D14) are unchanged.
  - **D21 — Cache metrics on the callers.**
    - `cache_hit_ratio` and `cache_connection_errors_per_s` are reported by application services that have at least one `cache` dependency (the D5 condition, a kind plus a topology rule, never a list of IDs).
    - They are **aggregate service-level** values, not per-edge values.
    - `redis-cache` itself still has no applicable metric and no snapshot (D16). Its health is observed through `HealthCheckResult`.
    - So the §3.4 `redis_outage` root-cause signal "`cache_connection_errors_per_s` high" appears in snapshots of the callers.
  - **D22 — Cache-path read semantics; correction of D15's `db_queries_per_s`.**
    - Rules (DOMAIN_MODEL §3.2):
      1. The E3, E4 and E5 request shares stay at 1.00.
      2. A request that uses a cache edge makes an **additional** read on the cache path, which does not replace the database access counted by E3/E5.
      3. A cache miss serves that read from the database through the fallback edge (E7 → E3, E6 → E5), adding one database read.
      4. One database access is one query (the D15 assumption, kept).
    - Per caller: `rate × db_share + rate × cache_share × (1 − hit_ratio)`.
      - order: 120 × 1.00 + 120 × 0.40 × (1 − 0.70) = 134.4
      - payment: 36 × 1.00 = 36
      - inventory: 72 × 1.00 + 72 × 0.90 × (1 − 0.90) = 78.48
      - **total 248.88 queries/s**
    - **Why D15's 163.2 was inconsistent:** it counted all 120 order requests but none of order's cache misses; it counted only cache misses for inventory although E5's share is 1.00; and it applied the 10 % miss rate to all 72 inventory requests although only 90 % use the cache (E6 share 0.90).
    - **Rejected readings:**
      - "a miss is the same database access" gives 228 and makes a cache outage add no queries, contradicting §3.3 and T7.1;
      - "a hit replaces the database access" gives 136.08 but contradicts the E3/E5 shares of 1.00, an ADR-004 default.
    - **Outage consistency:** a full cache outage adds the lost hits, order 120 × 0.40 × 0.70 = 33.6 and inventory 72 × 0.90 × 0.90 = 58.32, so +91.92 and 340.8 queries/s in total, matching §3.3 ("in proportion to the lost hit ratio") and T7.1.
    - `db_connection_utilisation` (0.35) and `db_connection_wait_ms` (1.0) are unchanged: no approved document ties them to query rate. The query-to-connection relationship needed for T7.2 and the fallback ceiling is decided with the scenario fault parameters (M7).
  - **D23 — Healthy baseline v3.**
    - `healthy-baseline-v3` replaces v2. Its values are **designed simulation values, not measured**. Table in DOMAIN_MODEL §5.6.
    - Added values:
      - request rates: order 120, payment 36 (0.30 × 120, E1), inventory 72 (0.60 × 120, E2);
      - p50: order 120 ms, payment 150 ms, inventory 40 ms (each ≤ its p99, D6);
      - cache hit ratio: order 0.70 (E7 default), inventory 0.90 (E6 default);
      - cache connection errors: 0 on both callers;
      - database p99: 20 ms.
    - `db_queries_per_s` is 248.88 (D22). Every other v2 value is unchanged, including payment `error_rate` 0.001 (D13).
    - Not present, by decision: payment cache metrics (no cache dependency), database p50 (D19), any `redis-cache` entry (D16).
  - **D24 — Healthy ranges deferred (Q-M7).**
    - M5 adds no healthy thresholds, anomaly multipliers or incident signatures, and nothing derived from `GroundTruth`.
    - The approach is decided in the evidence-validation milestone, which must answer:
      1. **Zero baselines:** a multiplier such as "2 × baseline" is meaningless at 0 (fallback requests, cache connection errors).
      2. **Low volume:** at 36 req/s an `error_rate` of 0.001 is about 0.04 errors/s, so single errors swing the ratio.
      3. **Fluctuating baselines:** generated healthy values are constant today; once noise is added, a range needs a variance estimate.
      4. **Comparison window:** "pre-incident samples" need snapshots before fault onset, but onset is hidden `GroundTruth` and the generator covers only the incident window.
      5. **Statistic and scope:** mean, median or percentile; per service or per kind.
      6. **Isolation:** the §3.3 thresholds are scenario configuration, recorded in `GroundTruth.resolved_config`, and the baseline lives in `simulation/`; ranges can come only from observable evidence.
      7. **Bounded ratios:** a relative rule cannot apply near the maximum of `error_rate` or `cache_hit_ratio`.
      8. **The redis dependency in §5.4.1:** redis has no snapshot, so its health evidence can only be a `dependency` health check.
  - **D25 — T2 schema leakage contract.**
    - **Covered now:** the JSON schemas of every `Evidence` subclass in `domain` (`LogEvent`, `HealthCheckResult`, `MetricSnapshot`) and the observable models tools return (`Incident`, `ServiceTopology`, `Service`, `Dependency`). Diagnostic tool output models join when the diagnostic tools are implemented; their schemas are not assumed now.
    - **Forbidden property names (exact match):** `scenario_id`, `seed`, `expected_outcome`, `component_roles`, `evidence_roles`, `role` (§6.2), plus `fault_category`, `root_cause`, `ground_truth`, `resolved_config`, `propagation`, `causal_chain`.
    - **Forbidden enum values (exact match):**
      - every `FaultCategory` value, checked by a sync test;
      - the component roles `root_cause`, `propagated`, `unaffected`;
      - the evidence roles `root_cause_signal`, `propagated_symptom`, `background_noise`, `misleading`, `adversarial`;
      - the expected outcomes `diagnose`, `abstain`.
    - **Mechanics:**
      - Schemas are walked recursively, including `$defs`, `properties`, `propertyNames` and nested schemas.
      - Matching is exact, never by substring, so legitimate names such as `database`, `error_type`, `cache_hit_ratio` or `controller` pass.
      - Every covered model must forbid extra fields (`additionalProperties: false`).
      - A discovery test fails if an `Evidence` subclass is not covered.
      - Self-tests use deliberately leaky models to prove the checker detects each case.
    - **Limits:** T2 checks schema *shape* only. Free-form content (`LogEvent.message`, `LogEvent.attributes` values, `HealthCheckResult.detail`) needs the content tests T3 and T9 in a later milestone. `InvestigationResult.root_cause` is investigator output, not tool output, and is outside T2.

- **Decision (Accepted 2026-12-05, M7 scope).** Developer approval of the M7 Stage 1 proposal (A1–A12).
  - **D26 — Query-to-connections model (A1).**
    - **Model:** Little's law. Each database query holds one pool connection for the same average time W, so active connections = query rate × W.
    - **W:** derived from the healthy baseline (35 / 248.88 s), not a new constant.
    - **Outage formula:** active = baseline active + `ceil(added queries/s × W)`, and utilisation = active / max.
    - **Status:** implemented in M7 Stage 3 (2026-12-05), in `simulation/propagation.py` (see G1–G7 below).
  - **D27 — Configuration fields and edge IDs (A2, A3).**
    - **Optional scenario fields:** `baseline_profile`, `edges` (keyed by edge ID E1–E7), `resources`, `fallback_protection` and `fault`.
    - **Profile:** omitted values come from `propagation-profile-v1`, the DOMAIN_MODEL §3.2 edge defaults plus `db_connections_max` 100.
    - **Edge endpoints:** the profile fixes the mapping from edge ID to caller, callee and kind.
    - **Not the healthy baseline:** this profile is separate from `healthy-baseline-v3`, which holds metric values.
  - **D28 — Hidden-record models (A4).**
    - **Added in M7:** `ResolvedScenarioConfig` and `PropagationRecord`.
    - **Deferred:** the full `GroundTruth` (roles, root cause, expected outcome) waits for evidence generation and the sealed store.
  - **D29 — Protected redis fallback scenario (A5).**
    - **Identity:** `redis-outage-protected-fallback-01`, seed 1042.
    - **Timing:** 2-hour window; the fault starts 30 minutes after `window_start` and lasts to the window end.
    - **Size and protection:** failing fraction 1.0, ceiling 0.85.
    - **Where 0.85 lives:** only in that fixture.
  - **D30 — Outage metric semantics (A6, A7).**
    - **Cache connection errors:** `cache_connection_errors_per_s` counts failed cache attempts.
    - **Wait time:** `db_connection_wait_ms` stays at its baseline (1 ms) below the configured ceiling. This is an explicit simulation assumption.
  - **D31 — Scope limits (A8–A12).**
    - **Fallback protection** applies only to `redis_outage`.
    - **Deferred:**
      - DB p99 and caller latency effects during the outage (no approved values);
      - T7.3 together with log and health-check generation;
      - health thresholds;
      - healthy ranges (D24).
    - **Existing fixture:** the database-exhaustion fixture is unchanged.
    - **Cascade:** `redis_outage_cascade` stays deferred.
  - **Stage 2 implementation note (2026-12-05).**
    - **Built:** the schema and resolver in `simulation/scenarios/config.py` and `resolver.py`, and `PropagationRecord` in `simulation/ground_truth.py`.
    - **A fault is optional for `redis_outage` at this stage.** Requiring one would reject the existing registry tests' scenarios, and the requirement was not part of A1–A12. Whether generation requires a fault is decided in the propagation stage.
  - **Stage 2 review corrections (2026-12-05).**
    - **Duplicate keys:** the scenario loader rejects duplicate JSON keys at any depth, naming the file, key and JSON path. Standard parsers keep the last duplicate silently.
    - **Single edge definition:** `APPROVED_EDGE_ENDPOINTS` in `simulation/scenarios/config.py` is the only production definition of which caller, callee and kind each of E1–E7 means. The profile is built from it.
    - **Direct construction:** a directly built `ResolvedScenarioConfig` is checked against `APPROVED_EDGE_ENDPOINTS`. It also requires a known profile name and enforces the 6-hour window limit.

- **Decision (Accepted 2026-12-05, M7 Stage 3: G1–G7).** Developer approval with clarifications. Implemented in `simulation/propagation.py`.
  - **G1 — Fallback and added load per cache edge.** With caller request rate `r`, request share `s`, baseline hit ratio `h` and failing fraction `f`:
    - `fallback_requests_per_s = r × s × f`;
    - `added_db_queries_per_s = fallback_requests_per_s × h` (only lost hits are new database reads; a miss already read the database, D22).
    - Full outage: E7 fallback 48.0, added 33.6; E6 fallback 64.8, added 58.32; total +91.92, so 340.8 queries/s.
  - **G2 — Observed hit ratio.** `cache_hit_ratio = (1 − f) × h`, with all attempted cache reads as the denominator.
  - **G3 — Fault to the window end.** When `fault.end_at` equals `window_end`, the effects use `end_at = None`, so the generator's inclusive final sample at `window_end` stays in the fault state. A half-open `[start, window_end)` would revert it to baseline; verified against the generator.
  - **G4 — Fault required.** A `redis_outage` without fault parameters is rejected at propagation time (`ScenarioConfigurationError`). Scenario files may still omit it.
  - **G5 — Baseline must match the configuration.** Request rates along E1/E2, caller hit ratios, zero healthy fallback and cache-error rates, `db_connections_max` and the D22 query total are checked exactly. A mismatch is rejected. Scenario-specific healthy baselines are not supported in this stage.
  - **G6 — Pool limit.** Peak active connections ≥ resolved `db_connections_max` is rejected, including exactly 100 % utilisation, whether or not fallback protection is enabled. That case is the deferred cascade.
  - **G7 — Exact arithmetic.** Propagation uses `Fraction`; inputs enter through their shortest decimal `repr`, and values become `float` only when the output models are built.
  - **Also applied (D26, D30, D31):** Little's law with `W = 35 / 248.88 s` gives `ceil(91.92 × W) = 13` added connections (48 active, utilisation 0.48 ≤ 0.85); `cache_connection_errors_per_s` equals the fallback rate (failed attempts); wait time, latency, request and error rates are unchanged.
  - **Implementation choices made without a separate decision (for review):**
    - Propagation for categories other than `redis_outage` raises `ScenarioConfigurationError`; it is not defined yet.
    - A caller with more than one cache or database edge is rejected as unsupported; the approved topology has one of each per caller.
    - A caller with a cache edge but no database edge to fall back to is rejected (`ScenarioConfigurationError`), because the §3.3 soft-edge fallback needs a database edge. The approved topology has no such caller. *(Recorded 2026-12-06 after the Stage 3 close-out audit; present in the Stage 3 code but missing from this list.)*
    - The protected fixture uses severity `sev3` and `reported_service_id` `order-service`; D29 does not fix these.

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
  | `payment_failure_rate` | `error_rate` on payment-service; the separate metric is dropped | D13 (Q-M5); §3.4 describes payment failure through `error_rate` plus the log `error_type` |
  | — (missing) | `db_connections_max`, `db_connection_wait_ms`, `db_queries_per_s`, `cache_connection_errors_per_s`, `latency_p50_ms`, `latency_p99_ms` | §5.6, §3.4, ADR-004 R1 |

- **MetricName MVP set and applicability** (final after D19–D21, 2026-12-05; the earlier TBD version is in git history at commit `7cf9c7e`).
  - **What the cells mean:**
    - *Yes*: applies; the basis is cited.
    - *Yes†*: applies only to an application service with at least one `cache` dependency (D5 condition), as one aggregate value for the service (D21).
    - *No*: not applicable, by the cited decision.
  - No cell is TBD. `Applicability.TBD` remains available for future metrics and counts as unexpected (D10, D19).

  | MetricName | Unit | Validity bounds | application | database | cache |
  |---|---|---|---|---|---|
  | `request_rate_rps` | req/s | ≥ 0; no max (D20) | Yes (D19) | No (D19) | No (D19) |
  | `error_rate` | ratio | 0–1 (D20) | Yes (§3.3, §3.4) | No (D19) | No (D19) |
  | `latency_p50_ms` | ms | ≥ 0; no max | Yes (D19) | No (D19) | No (D19) |
  | `latency_p99_ms` | ms | ≥ 0; no max | Yes (§3.3, §3.4) | Yes (§3.4, D19) | No (D19) |
  | `db_connections_active` | connections | ≥ 0, whole (D11, D14); ≤ max via D6 | No (D19) | Yes (§3.4, §3.5, T7.1) | No (D19) |
  | `db_connections_max` | connections | ≥ 1, whole (D14) | No (D19) | Yes (§3.4, §3.5) | No (D19) |
  | `db_connection_wait_ms` | ms | ≥ 0; no max | No (D19) | Yes (§3.4) | No (D19) |
  | `db_connection_utilisation` | ratio | 0–1 (§5.6) | No (§5.6) | Yes (§5.6) | No (§5.6) |
  | `db_queries_per_s` | queries/s | ≥ 0; no max | No (§5.6) | Yes (§5.6) | No (§5.6) |
  | `cache_hit_ratio` | ratio | 0–1 (D20) | Yes† (§3.2, D21) | No (D19) | No (D19, D21) |
  | `cache_connection_errors_per_s` | errors/s | ≥ 0; no max | Yes† (§3.4, D21) | No (D19) | No (D19, D21) |
  | `cache_fallback_requests_per_s` | req/s | ≥ 0; no max | Yes† (§5.6, D5) | No (§5.6) | No (§5.6) |

  Deferred (D8): `cpu_utilization`, `memory_utilization`.

- **Open questions:**
  - **Q-M1 — Applicability TBDs.** *Resolved by D19 (2026-12-05).*
  - **Q-M2 — Completeness.** *Resolved by D10.*
  - **Q-M3 — Units and bounds** for the nine metrics that aren't from R1. *Resolved:* minimum 0 for all (D11), count rules (D14), units and upper bounds (D20, 2026-12-05).
  - **Q-M4 — Integer input.** *Resolved by D12.*
  - **Q-M5 — `payment_failure_rate`.** *Resolved by D13 (dropped).*
  - **Q-M6 — Connection counts.** *Resolved by D14.*
  - **Q-M7 — "Normal bounds".** *Unresolved; deferred by D24 to the evidence-validation milestone.* §5.4.1 accepts "the dependency's own `MetricSnapshot` within normal bounds" as healthy evidence. No document defines "normal bounds". Registry bounds are validity bounds, not healthy ranges. Direction recorded above: no thresholds from `GroundTruth`; investigate observable pre-incident samples. The open questions are listed in D24 (2026-12-05).
  - **Q-M8 — Healthy baseline.** *Resolved by D15 (2026-12-04).* The D15 baseline (`healthy-baseline-v2`) was later superseded by `healthy-baseline-v3` (D23, 2026-12-05), with its query-rate derivation corrected by D22. D15 is kept as the historical decision.

- **Migration (planned; each step is separately reviewed and must keep the suite passing):**

  | Step | Scope |
  |---|---|
  | M1 | T1 import-boundary test (AST check of the DOMAIN_MODEL §2.2 table). Test only. |
  | M2 | Move `MetricSnapshot` unchanged to `domain/metric_snapshot.py`. Update imports. Extend the evidence identity and immutability tests to MET. No behaviour change. |
  | M3 | Add the domain `MetricName` enum and registry (unit, bounds, applicable kinds) for approved entries. Additive and unused at first. |
  | M4 | *Rescoped by D17 (2026-12-04).* Migrate `MetricSnapshot` to `values: Mapping[MetricName, float]` with the snapshot-only rules (non-empty, D6, D11, D12, D14). Add registry metadata for D11 and D14. Add the topology-aware validator in `evidence/validation.py`: applicability by kind for documented cells, the D5 condition, completeness and unexpected metrics (D10). Migrate the generator, baseline (D15, D16), effects and tests in the same step (D18). |
  | M5 | *Rescoped by D17; scope fixed by D19–D25 (2026-12-05).* Implement D19–D21 in the registry (applicability, units, upper bounds), `healthy-baseline-v3` with the D22 query-rate correction (D23), and the T2 schema leakage test (D25). Applying the decided applicability is a registry data change, not new validation logic. The Q-M7 healthy-range approach is **not** part of M5: D24 defers it to the evidence-validation milestone. *Implemented 2026-12-05:* registry data in `domain/metric_registry.py`, `healthy-baseline-v3` in `simulation/metrics/baseline.py`, T2 in `tests/test_schema_label_leakage.py`; generator fingerprint re-recorded in TEST_RESULTS. |
  | M6 | Retire both `metric_definitions.json` copies, the JSON loader, and the simulation `MetricRegistry` / `MetricDefinition`. Remove the duplicate package `scenario.json` (D9). *Done 2026-12-05:* deleted `simulation/metrics/definitions.py`, `registry.py`, `loader.py`, both `metric_definitions.json` copies, the package `scenario.json` and the 3 legacy test files (66 tests). Added 16 retirement guard tests. No production caller needed migrating. The active metric contract is `domain/metric_name.py`, `domain/metric_registry.py`, `domain/metric_snapshot.py` and the topology-aware validation in `evidence/validation.py`. Generator fingerprint unchanged. |
  | M7 | Scenario-specific fault parameters. *Scope fixed by D26–D31 (2026-12-05).* **Stage 2** implemented 2026-12-05: configuration schema, `propagation-profile-v1`, resolver, `PropagationRecord`, plus the review corrections (duplicate JSON keys rejected; `ResolvedScenarioConfig` checks profile name, E1–E7 endpoints and the 6-hour window). **Stage 3** implemented 2026-12-05 (G1–G7): `simulation/propagation.py` (redis outage only) and the `redis-outage-protected-fallback-01` fixture. Verified in the read-only close-out audit (2026-12-06): 1585 tests passing. **Stage 4** implemented 2026-12-06: T7.1, T7.2 and T7.4–T7.6 as test-only acceptance tests (`tests/test_protected_fallback_t7.py`), 1605 tests passing. **M7 is complete** with T7.3 explicitly deferred under D31. Follow-up outside M7: extend the T5 static determinism scan to `propagation.py` and the rest of `simulation/`. Still deferred: T7.3, latency effects, logs, health checks, full `GroundTruth`, `SimulationOutput`, the cascade. |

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
  - Until M4, DOMAIN_MODEL §5.6 describes the approved contract, **not** the code (risk R14). *(2026-12-06)* R14 is resolved by M4–M6; only Q-M7 healthy ranges remain, deferred by D24 to evidence validation.
  - D16 means `redis-cache` has no metric evidence until Q-M1 documents a cache metric. Redis liveness remains observable through `HealthCheckResult` (§3.4).
  - The generator's output changes intentionally in M4 (names, values, no `redis-cache` snapshots). Its fingerprint is re-recorded in TEST_RESULTS.
  - *(2026-12-05)* D19 and D21 confirm that `redis-cache` has no metric evidence: cache metrics are measured by its callers. A diagnosis of `redis_outage @ redis-cache` will cite caller snapshots; the evidence validator must allow that.
  - *(2026-12-05)* D22 and D23 change the generator's output again in M5: more metrics per snapshot and `db_queries_per_s` 248.88. The snapshot count (100 in the reference run) is unchanged. The fingerprint is re-recorded in TEST_RESULTS.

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

## ADR-014: Redis outage log planning and the observable/hidden run boundary (M8.2)

- **Status:** **Accepted** (2026-12-12, developer approval of the M8.2
  pre-implementation review). Implemented the same day; not yet committed.
- **Context:** M8.1 gave a generic `generate_log_events`, but nothing produced
  scenario log specs, and T7 ran its pipeline in test code only. DOMAIN_MODEL
  §3.3 describes cache-caller logs ("WARNING `CacheUnavailableError` with
  `fallback=database`; after the first N occurrences a periodic summary").
  The fixture produces 349,920 inventory and 259,200 order fallback occurrences
  in 90 minutes, far beyond the 9,999 LOG ID budget, so logs must aggregate
  without losing the count, and a run must hand investigator-facing code its
  evidence without its hidden configuration.
- **Decisions:**
  - **L4 (observable inputs only).** `plan_cache_outage_logs` receives the
    metric effects, the healthy baseline, the topology, a `LogProfile` and the
    sampling interval. It never receives the scenario, the fault, the failing
    fraction or the `PropagationRecord`. The failing fraction is applied once,
    in propagation; occurrence rates are `Fraction(repr(effect.value))`.
  - **Accounting.** `N(t) = ceil(v·(t − s))` occurrences in `[s, t)`;
    occurrence `k` at `s + floor((k − 1)/v)` (µs); half-open summary intervals
    anchored at `window_start`; the first `min(N_first, N(e))` occurrences are
    individual, each summary reports the interval count minus the individuals
    inside it; zero-remainder summaries are omitted; ordinals never reset.
    Individuals plus summaries equal `N(e)` exactly.
  - **Decision 7–8: `log-profile-v1`, N = 10, no scenario override.** N lives in
    the named profile (with 300 s summary and background intervals, required to
    be multiples of the sampling interval). **Documented deviation** from
    DOMAIN_MODEL §3.3 ("N is a scenario parameter"): there is no
    `ScenarioDefinition` override in M8.2; the profile used is recorded on the
    hidden side of the run.
  - **Decisions 1–3: background summaries.** One INFO "Periodic request
    summary" per application service per background interval with aggregate
    `requests` (from `request_rate_rps`) and `errors` (from
    `request_rate_rps × error_rate`) counts. No individual background error
    events, and no invented error type, message or trace ID for baseline
    errors: the baseline says how many requests fail, not how or why.
  - **Trace identity.** `RequestIdentity(incident, origin, target, ordinal)`;
    `trace_id = sha256("sentinelops-trace-v1" ␟ fields…)[:32]` with U+001F as
    separator. Summaries carry no trace ID. Duplicates are rejected.
  - **Decisions 10–13: reject, never clamp.** The planner rejects
    `request_rate_rps` and `error_rate` effects; more than one fallback (or
    cache-error) effect for the same service and metric; a cache-error effect
    that differs from its fallback effect in value, start or end; a non-zero
    baseline fallback; effects outside the window; occurrence rates above
    1,000,000/s; and any run needing more than 9,999 LOG IDs (checked before
    any spec is built). Background intervals with more errors than requests are
    rejected.
  - **Decision 4: `ObservableEvidence`** is a frozen Pydantic model in
    `evidence/bundle.py` with domain types only (incident, window, metric
    snapshots, log events), validating ownership, window, ID uniqueness and
    strict ID order. It joins the T2 schema test.
  - **Decision 5: `SimulationRun`** is a plain, final `__slots__` class
    (not a dataclass, NamedTuple or Pydantic model, all of which Pydantic can
    serialise). Properties: `observable` and the hidden `resolved_config`,
    `propagation`, `log_profile`. It cannot be set, deleted, re-initialised,
    subclassed, pickled or copied; Pydantic cannot build a schema for it, and
    `json`, `dataclasses.asdict` and `vars` refuse it.
  - **Decision 6:** `simulation.run` joins `simulation.ground_truth` as
    forbidden to `api` (T1).
  - **Decision 9:** `run_cache_outage` validates the topology against the
    approved edge endpoints and kinds (and the matching service set) only.
    Criticality validation is **deferred**: no production module defines the
    approved criticality.
  - **L12:** no database or redis log lines; **L11:** no `PoolTimeoutError`
    in a protected run (the log half of T7.3).
- **Consequences:**
  - The fixture run produces 128 LOG events: 20 individual, 36 fault
    summaries, 72 background summaries; no recovery line, since the fault lasts
    to the window end.
  - Metric snapshots and the recorded MET and propagation fingerprints are
    unchanged; the run's metrics equal a direct `generate_metric_snapshots`
    call with the run's incident ID (`INC-AB4B24`).
  - **Limitation:** no caller/callee log pair exists in the redis outage
    (redis is down, the database does not log), so cross-service trace
    correlation is tested at unit level only, not end to end.
  - `SimulationRun` and `ObservableEvidence` are interim: the sealed
    `EvidenceStore`, canonical fingerprint, `GroundTruth` labels and
    `SimulationOutput` (§6.1, §6.3) are still to come. `object.__setattr__` on
    the slot is not prevented by Python; the existing mutation-safety scan
    forbids it in project code.

## ADR-015: Health-check evidence for the redis outage (M8.3)

- **Status:** **Accepted** (2026-12-12, developer approval of the M8.3 design
  review, including domain decisions A and B). Implemented the same day; not
  yet committed.
- **Context:** after M8.2 the run produced metrics and logs but no health
  checks. redis-cache has no metric evidence (D16, D21), so its §3.4
  root-cause signal ("redis liveness `unhealthy`") could not be observed, and
  the readiness half of T7.3 could not be tested. `HealthCheckResult` and
  `validate_health_check_topology` already existed (ADR-010).
- **Decision A — `service_id` (domain clarification).** For liveness and
  readiness, `service_id` is the service being observed; the probe that
  observes it is external and not modelled. For dependency, `service_id` is
  the caller that performs the check (DOMAIN_MODEL §5.7). No monitoring
  service, no reporter field; `HealthCheckResult` and its validator are
  unchanged.
- **Decision B — partial outages.** Health planning for a partial cache outage
  is rejected (`HealthPlanningError`), and so is `run_cache_outage`. A partial
  outage is recognised from observable data: ADR-013 G2 makes the caller's
  observed `cache_hit_ratio` equal `(1 − f) × h`, where `h` is its baseline hit
  ratio. **Provided `h > 0`**, that is 0 exactly when `f = 1`, so a non-zero
  observed hit ratio means a partial outage. When `h = 0` the observed hit
  ratio is 0 for every `f` and full and partial outages are indistinguishable;
  such a cache caller is rejected (audit correction below). No `degraded`
  semantics are invented; partial-outage health is **deferred**.
- **Other decisions:**
  - **Cadence:** one round at every metric sampling time (`sampling_timestamps`,
    300 s, `window_end` included when it is on the grid); effect activity uses
    the metric generator's half-open rule (`MetricEffect.is_active_at`). The
    fixture has 25 rounds: 10:00–10:25 before the outage, 10:30–12:00 during it.
  - **Coverage:** liveness and readiness for all five services; one dependency
    check per approved edge E1–E7 from its application caller; 17 per round.
    `database` and `redis-cache` never perform dependency checks.
  - **Full-outage matrix:** redis-cache liveness and readiness `unhealthy`;
    order → redis and inventory → redis `unhealthy`; all other checks
    `healthy`. Redis readiness is emitted (a process that is down cannot serve)
    rather than omitted, so coverage never has gaps that would themselves be a
    signal.
  - **Database readiness** is derived at each sampling time from observable
    `db_connection_utilisation` (the active effect, else the baseline):
    `unhealthy` exactly when ≥ 1.0 (`active == max`, §3.4). It is never
    hard-coded, so T7.3 is a real test; G6 guarantees it stays `healthy` in a
    protected redis run.
  - Failed dependency checks are `unhealthy`, not `unknown` (§3.3: connection
    refused, not "couldn't observe").
  - **No invented values:** `response_time_ms` and `detail` are always `None`.
    Caller health classification and latency effects stay deferred (D31).
  - **Boundary:** the planner takes observable inputs only (incident ID,
    window, topology, healthy baseline, metric effects, sampling interval) and
    imports no scenario, propagation, ground-truth, resolver or run module. The
    generic generator reuses `HealthCheckResult`'s field types and its
    cross-field validator, checks every result with
    `validate_health_check_topology`, rejects duplicate checks (same time,
    service, type and target), orders by that identity and assigns
    `HC-0001`… within the 9,999 budget.
  - **`ObservableEvidence`** gains a required `health_checks` tuple, validated
    like the others, with one evidence ID set shared by MET, LOG and HC.
- **Consequences:**
  - The fixture run has 425 health checks (`HC-0001`–`HC-0425`): 76
    `unhealthy` (19 outage rounds × 4) and 349 `healthy`. **T7.3 is complete.**
  - Metric snapshots, the 128 log events and the three recorded fingerprints
    are unchanged; the bundle without `health_checks` still has the M8.2
    digest `2807a48c…`. The full bundle digest is now `ff934320…`.
  - `run_cache_outage` now rejects partial outages that M8.2 accepted.
  - **Remaining M8.2 audit follow-ups (unchanged by M8.3):** the
    mutation-safety scan misses descriptor `__set__` and `super(…).__setattr__`
    bypasses (and the `run.py` docstring and ADR-014 overstate it);
    `SimulationRun.__getstate__()` returns all hidden values at once; the
    leakage-label pin test does not compare the full set; the API denylist does
    not cover `simulation.propagation` or `simulation.scenarios.resolver`; minor
    documentation inaccuracies (the "2,000 ordinals" claim).
  - Still deferred: partial-outage health, `degraded`/`unknown` generation,
    response times, caller health classification, other categories,
    `GroundTruth`, `SimulationOutput`, the sealed store, criticality
    validation.
- **Audit corrections (2026-12-12, after the independent M8.3 audit; M8.3
  remains pending formal approval):**
  - **Zero baseline hit ratio rejected.** The audit reproduced a bypass: with
    `baseline_cache_hit_ratio = 0.0` on E6/E7 (allowed by the configuration
    schema) and a G5-consistent baseline, a 50 % outage showed observed hit
    ratio 0 and was reported as a full outage (redis liveness `unhealthy`).
    The planner now rejects any affected cache caller whose baseline
    `cache_hit_ratio` is exactly 0 (or missing), for every failing fraction,
    since the observable data cannot tell full from partial. The propagation
    formula and the fixture are unchanged.
  - **Exhausted database rejected.** The redis planner rejects any database
    `db_connection_utilisation` ≥ 1.0, in an effect (even one active only
    between sampling times) or the baseline. An exhausted pool is the
    `database_connection_exhaustion` signature (DOMAIN_MODEL §3.4), where
    callers' dependency checks on the database are also `unhealthy`; the redis
    matrix keeps them `healthy`, so emitting readiness `unhealthy` would
    produce a combination the domain says does not occur. A protected redis run
    cannot reach it: propagation rejects a peak at the pool limit (ADR-013 G6)
    or above the configured ceiling (DOMAIN_MODEL §3.5). The exhaustion rule is
    kept as the separately tested function `database_readiness`, which the
    planner still calls at every sampling time (never hard-coded).
  - **Documentation:** the planner docstring and decision B now state the
    `h > 0` precondition, and cite G2 in ADR-013 (not DOMAIN_MODEL §3.2).
    ADR-004's T7 status gained a dated M8.3 clarification.

## ADR-016: Rules-guided AI investigation (S9.2)

- **Status:** **Proposed** (2026-12-18). Implemented, not committed, pending
  developer review.
- **Context:**
  - In S9 and S9.1 the local model (qwen2.5:3b) explored the evidence
    with tools and wrote its own diagnosis. It never produced an accepted
    diagnosis on the redis scenario: 0/3 in each mode.
  - S9.1 showed why. The model cited the first records of each list, which
    are healthy pre-outage checks, and called them unhealthy. It also made
    up IDs by counting on from the last one shown.
  - Selecting evidence from long raw lists is the part a 3B model does
    worst. The deterministic rules engine (rules-v1) already does it
    reliably.
- **Decision:** change the model's role from *explorer and author* to
  *reviewer*.
  1. **Deterministic analysis.** The rules engine runs first, once per cache
     in the topology. It makes the same tool calls as rules-v1 through a
     shared `evaluate_cache` function, so rules-v1's record stays
     byte-identical.
  2. **Candidates.** Each cache becomes a candidate (`C1`, `C2`, …) with a
     strict, immutable `CandidateBundle`, containing:
     - the root cause;
     - the rules' own decision;
     - one assessment per signal group and one summary per rule;
     - record-derived `EvidenceFact`s: each copies one stored record's
       fields (and a metric change copies two), looked up by the IDs the
       rules cited.

     A bundle holds no free text from logs or health-check details, and no
     hidden label. Bounds are explicit:
     - 6 supporting facts per group and 24 in total, plus 12 contradicting;
     - whatever is left out is counted in `OmittedFacts` and named in
       `limitations`;
     - contradictions have their own bound and are listed first.
  3. **Review.** The model returns a `ReviewOutput`:
     - the candidate it reviewed, by ID;
     - a verdict: agree, disagree or insufficient;
     - the relevant and contradicting evidence IDs and any missing signal
       groups;
     - reasoning, and an assessment of competing candidates;
     - a recommendation: diagnosis or abstention;
     - an optional evidence request;
     - grounded claims (the S9.1 `ClaimProposal`).

     **The model never names a root cause**: it comes from the chosen
     candidate.
  4. **Checks before routing** (deterministic):
     - an unknown candidate, or an ID that is unknown or was never shown,
       gets one bounded retry and then `failed / invalid_model_output`;
     - a malformed reply gets the same treatment.
  5. **Evidence requests.** A request is checked against the S9 allowlist
     and argument validation, executed and recorded. The IDs it shows become
     observed. The model then gets the fenced tool result plus the new
     records as facts.
     - Requests are bounded by `max_evidence_requests` (default 3). Once
       the budget is spent, the review schema offers only `conclude`, so the
       decoder cannot keep requesting.
     - Repeats are refused (S9's duplicate rule).
  6. **Conclusion.** A diagnosis needs **both** `verdict = agree` **and**
     `recommendation = diagnosis`. Any other combination is an abstention,
     and an inconsistent one is named in the explanation.
  7. **Deterministic gates before claim construction:**
     - if more than one candidate's own checks were repeatedly unhealthy
       (competing), the diagnosis is withheld (`contradictory_evidence`);
     - if the rules abstained on the chosen candidate, the diagnosis is
       withheld with the rules' reason, because agreement is not
       corroboration;
     - otherwise the claims go through the S9.1 constructor and then the
       unchanged validator.
  8. **Edge cases:**
     - no candidate means abstention with no model call;
     - a tool failure in the analysis is `failed / tool_error`;
     - the model becoming unavailable mid-run is a new
       `failed / model_unavailable` that keeps the partial trace (an
       unavailable model at start still raises).
- **Accepted-diagnosis path:** candidate evidence → LLM review → grounded
  claim construction → existing validator → accepted diagnosis. There is no
  other path.
- **Routing:** by Python enums only (`ReviewAction`, the parsed
  `next_step`, the verdict and recommendation, and the deterministic
  gates). No natural-language field routes the graph.
- **Kept:**
  - one LangGraph graph; `Strategy.EXPLORATORY` keeps `graph-v1` and
    `graph-v1.1` as ablation baselines in the same graph;
  - rules-v1 unchanged, verified by a pinned SHA-256 of its record;
  - the validator unchanged;
  - S9.1 construction semantics unchanged.
- **Consequences:**
  - graph-v2 can never diagnose more than rules-v1 does. The gates make the
    model a second check (it can veto, and it explains) rather than a
    second source of diagnoses. That is intended for a 3B model, but it
    limits what the model can add. A stronger model might justify relaxing
    the rules-abstention gate, which would need a new decision.
  - Candidates exist only for `redis_outage` (the rules' scope), and the
    bundle says so. Other categories cannot be diagnosed by graph-v2.
  - Injected log text can reach the model only through an evidence request,
    inside an untrusted-data fence. Bundles carry record fields, never
    message text.
  - Additive contract changes, pending review:
    - `FailureReason.MODEL_UNAVAILABLE`;
    - `ModelTurnPhase.REVIEW`;
    - `InvestigatorSettings.max_evidence_requests`;
    - trace fields `candidate_analysis` and `reviews`, left out of the
      serialised trace when unused so that other investigators' records
      keep their bytes.

---

## ADR-017: Local HTTP API, SQLite run store and Flutter Web dashboard (S10)

- **Status:** **Proposed** (2026-12-18). Implemented, not committed, pending
  developer review.
- **Context:**
  - The investigators (`rules-v1`, `graph-v2`) ran only from tests and
    scripts. S10 makes them a locally runnable product.
  - T1 forbids `api` from importing `simulation.run`, `simulation.ground_truth`
    and `simulation.labelling`. `simulate_cache_outage` lives in
    `simulation.run`, so the API cannot run the simulator.
  - Domain `investigation_id`s are deterministic per incident and
    investigator (`rules-v1`: one ID per incident), so they cannot identify
    repeated runs.
- **Decision:**
  1. **Incident catalog from exported sealed stores.**
     `scripts/export_incidents.py` simulates the runnable scenarios and
     writes, for each, exactly `SealedEvidenceStore.canonical_bytes()`, plus
     the domain topology and a manifest of SHA-256 digests, to
     `simulation/fixtures/incidents/`. The API loads them with the existing
     strict `load_sealed_store` and checks each digest (server-side only,
     never returned). `sentinelops.api` imports no `simulation` module at
     all; a fresh-interpreter test checks `sys.modules`.
  2. **Run IDs.** Every POST creates a run, `RUN-` + 16 hex digits. The
     domain `investigation_id` is kept and shown alongside it.
  3. **Synchronous execution.** `POST /api/v1/investigations` runs the
     investigator in FastAPI's thread pool and returns the recorded run.
     There is no job queue. One AI run at a time (local model; HTTP 409 for
     a second). Rules runs take about 10 ms.
  4. **Run outcomes.** `completed` = a domain record exists (diagnosed,
     abstained or failed, including `failed / model_unavailable` mid-run).
     `error` = no record (`model_unavailable` at start,
     `configuration_error`, `investigation_error`, `interrupted`). A
     `verdict` field (`diagnosed | abstained | failed | model_unavailable |
     error | running`) gives the dashboard one value to display. The rules
     investigator is never substituted for AI.
  5. **Diagnosis safety.** `InvestigationView.diagnosis` comes only from
     `InvestigationResult.root_cause`, which the domain allows only for a
     validator-accepted proposal. Model hypotheses and review reasoning
     appear only in the trace, labelled unvalidated. Raw model output
     excerpts are not exposed.
  6. **SQLite.** stdlib `sqlite3`, one `investigations` table, schema
     version in `PRAGMA user_version` (0 → create, 1 → use, newer → refuse;
     unknown tables → refuse). CHECK constraints tie status to its columns.
     `result_json` and `trace_json` are rebuilt into an
     `InvestigationRecord` on read, so a row that breaks any domain
     invariant is reported as `record_corrupted` (HTTP 500), never served.
     Runs left `running` are marked `interrupted` at startup.
  7. **Trace view.** Events are rebuilt in execution order from recorded
     links only. Unrequested tool steps run before the first model call;
     a model-requested step follows its turn (`trace_step_index`). Then
     candidate analysis, rule evaluations, claim construction, the proposal,
     validation and the final decision. Each event is one recorded object.
  8. **Errors.** One envelope, `{"error": {"code", "message", "fields"}}`.
     Validation errors name the field and rule, never echo the input.
     Unexpected exceptions become `internal_error`, with details only in the
     server log.
  9. **CORS and settings.** Settings come from `SENTINELOPS_*` variables
     validated by Pydantic. CORS origins and the Ollama URL must be
     `http://` loopback; `*` is refused. Methods GET/POST, header
     `Content-Type`, no credentials.
  10. **Dashboard.** Flutter Web in `frontend/`. Only `http` is added (no
      state-management or routing package): `ChangeNotifier` loaders and
      `Navigator` routes. The test fixtures are real API responses, and a
      Python test validates them against the response schemas.
- **Alternatives considered:**
  - Simulating inside the API (violates T1; would put `SimulationOutput`
    next to request handling).
  - An evaluation endpoint (no API-safe evaluation contract exists; GroundTruth
    stays out of the API).
  - A background job queue (no demonstrated need for one local user).
  - An ORM (one table).
  - Riverpod or go_router (not needed for three screens).
- **Consequences:**
  - The API serves only what the export script wrote. A new runnable
    scenario needs a re-export, and `--check` and a test catch stale
    fixtures.
  - A long AI run holds one HTTP request open (the client timeout is 20
    minutes; the server wall-clock bound is 15).
  - The incident `status` shown is the store's (`open`). The incident
    lifecycle is not advanced by runs; the latest run's verdict is shown
    beside it.

---

## ADR-018: Asynchronous investigation runs: SQLite lifecycle, in-process workers, polling (S10.1)

- **Status:** **Proposed** (2026-12-18). Implemented, not committed, pending
  developer review. Supersedes ADR-017 §3 (synchronous execution).
- **Context:** S10 ran each investigation inside the `POST` request. An AI
  run held the HTTP request for about 151 s. The S10.1 audit found six
  problems with that:
  - A client timeout or a closed tab lost the run ID; the client had none
    until the POST returned.
  - Nothing was persisted between start and end, so there was no progress
    and no partial trace.
  - An unexpected exception escaped `graph.invoke()`, and every recorded
    step was lost.
  - A browser refresh lost the open run, because the dashboard had no URL
    routes.
  - There was no idempotency, so a retried POST created a second run.
  - The SQLite database used the rollback journal, so readers and the
    writer blocked each other.
- **Decision:**
  1. **SQLite is the source of truth for run state.** The lifecycle is
     `queued → running → completed | error`. Every transition is one
     conditional `UPDATE … WHERE status IN (…)`; anything else raises
     `InvalidTransitionError` and changes nothing. `completed` is set only
     by the UPDATE that writes the result and the trace. CHECK constraints
     repeat these rules.
  2. **The POST only accepts.** It persists a `queued` run and returns 202
     at once. Daemon worker threads in the API process execute the run, and
     clients poll `GET /investigations/{run_id}` using `poll_after_ms`. The
     run view adds `terminal`, `created_at`, `updated_at`, `elapsed_ms`,
     `progress` and `trace_complete`, and `started_at` becomes nullable.
  3. **Partial traces.** `investigate_with_model` gained an optional
     `on_progress` callback. It streams the graph, the same execution that
     `invoke()` performs, and reports domain trace objects only: steps,
     model turns, candidate analysis, reviews and settings. A failing
     callback is logged and ignored. The API persists a `PartialTrace` after
     every graph step that recorded something new. An error run keeps it,
     and the trace endpoint serves it with `complete: false` and a closing
     `run_error` event.
  4. **Bounds.** One AI run at a time is reserved in memory before the row
     exists; a second request gets 409. Rules runs use 4 concurrent workers,
     and up to 32 may be queued or running. Rules runs never wait for AI.
  5. **Idempotency.** An optional `Idempotency-Key` header is stored as a
     `UNIQUE` column. A repeated key returns the original run (200); the
     same key for a different request gets 409. A process lock serialises
     the key check, the slot reservation and the insert, so racing requests
     with one key all receive the same run.
  6. **Shutdown and recovery.** The lifespan exit marks queued and running
     runs `error / interrupted`, partial traces kept, and refuses new runs
     (503). Startup does the same for a killed process. Workers are daemon
     threads, so they never delay process exit, and their late writes are
     refused.
  7. **SQLite settings.** WAL journal mode and `busy_timeout` = 10 s, with
     one connection per operation.
  8. **Migration.** Schema v2 adds `created_at`, `updated_at`,
     `request_key`, `outcome_reason`, `partial_json` and the progress
     counters. A v1 database is rebuilt in one transaction, runs kept.
  9. **Dashboard.**
     - Named routes put the run in the URL (`#/investigations/RUN-…`), so a
       refresh reopens it.
     - `RunMonitor` polls with the server's interval, backs off
       exponentially on network or 5xx errors (keeping the last run on
       screen), and stops at a terminal state or a 4xx.
     - The launcher sends one random key per click and reuses it only for a
       retry after a lost answer.
- **Recovery guarantees and limits:**
  - **Durable:**
    - accepted runs;
    - every transition;
    - results and traces;
    - partial traces, up to the last graph step.
  - **Not durable:** in-flight execution. A restart never resumes a run; it
    records the run as interrupted.
  - **No cancellation:** a running investigation cannot be cancelled, and
    the Ollama request is not aborted at shutdown; it ends with the process.
  - **Single process:** the concurrency bounds and the idempotency lock hold
    within one API process. Two API processes on one database are not
    supported, though the UNIQUE key still prevents duplicate rows.
- **Alternatives considered:**
  - **Keep synchronous with a longer timeout:** this fixes neither refresh
    nor crash safety.
  - **Server-sent events or WebSockets:** polling every 2 s is enough for
    one local user and needs no new protocol.
  - **A SQLite-polled job table with a separate worker process:** it is
    durable across API restarts, but it adds a second process to run and
    supervise, and resuming a half-finished LLM run is not meaningful.
    Recording it as interrupted is honest.
  - **Celery, Redis or RQ:** excluded by the constraints.
  - **`ThreadPoolExecutor`:** its threads are joined at interpreter exit, so
    a 150 s model call would block shutdown.
- **Consequences:**
  - `POST /investigations` changed from 201 with the finished run to 202
    with a queued run, and the API version moved to 0.2.0. The only client,
    the dashboard, was updated in the same change, and the fixtures were
    recaptured.
  - Run lists and run details now derive the verdict from the same columns
    (BUG-009).

## ADR-019: Multi-fault deterministic simulation and rule families R7–R22 (S11)

- **Status:** **Proposed** (2026-12-19). Implemented, not committed, pending
  developer review. Design document:
  `docs/architecture/MULTI_FAULT_SIMULATION.md`.
- **Context:** Only `redis_outage` could be simulated. The database fixture
  existed but was blocked by five layers: fault validation, propagation,
  health planning, log planning and the redis-only `PropagationRecord` and
  labelling. `rules-v1` abstained on every other category. The dashboard
  could show only one incident.
- **Decision:**
  1. **Leave the redis path alone.** `simulate_cache_outage`, its planners,
     its `PropagationRecord`, labelling and rules R1–R6 are unchanged. The
     store fingerprint `3dd2dd35…` and the GroundTruth fingerprint
     `aa377431…` are still pinned and pass. A new `simulate_scenario`
     dispatcher sends redis to the old path and everything else to
     `simulate_fault_scenario`.
  2. **Add one shared fault path for the other three categories.**
     - **Faults:** typed fault parameters, one per category, with disjoint
       fields: `DatabaseExhaustionFault`, `LatencyRegressionFault` and
       `PaymentFailureFault`.
     - **Propagation:** `fault_propagation.py` computes exact (`Fraction`)
       metric effects, log streams and a hidden record. Unsupported
       configurations are refused, never clamped: a leak that does not
       exhaust the pool, a regression that would reach a caller's timeout, a
       component of the wrong kind, or an effect off the sampling grid.
     - **Generators:** a stream log planner (`log_specs/streams.py`) and a
       health planner driven by observed values (`health_specs/observed.py`,
       named profile `health-profile-v1`) feed the existing generic
       generators.
  3. **Hidden records, one per category.** These are
     `DatabaseExhaustionRecord`, `LatencyRegressionRecord` and
     `PaymentFailureRecord`, each carrying per-service `impacts`.
     `GroundTruth` checks the record type against the category, the
     record's root against the root cause, and the propagated component
     roles against the keys of `impacts`.
  4. **Evidence roles** come from a policy of 8 rules in `fault_labelling.py`.
     Records are matched to the planned streams and effects, never to
     message text.
  5. **Rules R7–R22, three families:**
     - R7–R12: database (anchor R7, readiness repeatedly unhealthy);
     - R13–R17: payment (anchor R13, own `error_rate` ≥ 2× its first value
       in the window);
     - R18–R22: latency (anchor R18, own p99 ≥ 2× its first value in the
       window).

     They run only when no cache anchors. Arbitration: exactly one
     candidate the rules propose is validated and concluded; more than one
     means `contradictory_evidence`; none means abstaining. Each family has
     its own five signal groups. R1–R6, `rules.decide` and
     `rules.SIGNAL_GROUPS` are unchanged.
  6. **Validator.**
     - `application_latency_regression` now also needs a valid latency
       increase on the component (BUG-014).
     - `database_connection_exhaustion` needs the database's readiness, or
       a dependency check on the database, to be unhealthy.
     - `payment_service_failure` needs an own-failure claim (an error log
       without a `dependency` attribute, or an `error_rate` increase) plus
       healthy dependency checks.
     - A healthy readiness check or dependency check on the database
       contradicts an exhaustion diagnosis.
     - **Time-aware (audit, BUG-015).** Onsets come only from
       investigator-visible evidence, never labels. Payment and latency
       count healthy dependency checks only at or after the earliest
       observation among their own valid signal claims. For the database
       the onset is
       the earliest unhealthy readiness or dependency record in the sealed
       store, so omitting records cannot move it; a healthy database claim
       contradicts at or after it and stays valid before it. Redis is
       unchanged.
  7. **AI (`graph-v2`).**
     - **Candidates:** the bundles also list the anchored database, payment
       and latency candidates, only when no cache anchors.
     - **Competing:** "competing" means more than one anchored redis
       candidate, or more than one other candidate the rules propose. Those
       anchors also fire on components that only suffer the fault, so an
       anchor alone is not a tie.
     - **Prompt unchanged.** The guided prompt and task message are
       byte-identical to S9.2's. An experiment added the validator's public
       acceptance rule for each non-redis candidate category to the task
       message. It produced 0 accepted diagnoses in 12 runs, the same as
       without it, and on the latency incident it moved the failure from
       the validator to claim construction (the model asserted "healthy"
       for checks that read "degraded"). It was reverted. The record is
       `evaluation/reports/s11_policy_note_experiment.json`.
- **Alternatives considered:**
  - **Generalise the redis planners in place:** this risks the pinned redis
    bytes, and the redis log and health planners encode cache-specific
    semantics.
  - **Let R1–R6 assess every component:** the cache rules would then be
    forced onto unrelated categories, which the S11 brief forbids.
  - **Diagnose the first anchored candidate:** on the database store the
    latency and payment anchors fire too, and only corroboration tells them
    apart.
- **Consequences:**
  - The catalog has four incidents. The API needed no change beyond the
    rules description text, and Flutter none beyond its fixtures and tests.
  - The S11 rules and scenarios were designed together. The rules are
    therefore tuned to these four incidents, which is not evidence that
    they generalise.
  - **Deferred audit findings** (details in `MULTI_FAULT_SIMULATION.md` §8):
    - **M1, detection sensitivity:** anchors compare with the first value in
      the window at 2×, so small regressions on high-baseline services, and
      faults already present at the first sample, are abstained on (37
      probes: no wrong diagnosis). R20 relies on a change marker the
      simulator always emits. No held-out scenarios exist.
    - **M2, precision metric:** it counts required healthy checks and
      metric baselines as background, so it is not a correctness measure;
      exculpatory evidence needs its own measure.
    - **M4, API (S10.1):** a failed completion write leaves the run
      `running` until restart recovery.
  - The validator's acceptance of the S11 categories was not exercised by
    any AI run (0 of 12 accepted, none wrong proposed); its soundness rests
    on its unit and regression tests.
  - `scripts/s11_multi_fault_matrix.py` reproduces the rules-versus-AI
    comparison (`evaluation/reports/s11_multi_fault_matrix.json`).
