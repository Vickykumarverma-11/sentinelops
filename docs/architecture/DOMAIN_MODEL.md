# SentinelOps Domain Model — v0.3

> **Status:** ARCHITECTURE APPROVED (ADR-004, R1, R2 decided 2026-11-27).
> Partially implemented: the core domain models and their validation exist in
> `backend/src/sentinelops/` (see §0). The simulator, evidence store, diagnostics,
> investigator, remediation, evaluation and API are not implemented.
> **Date:** 2026-11-27 (contracts) · status updated 2026-12-02 (no contract changes)
> · metric contract amended 2026-12-04 by ADR-013 (§3.5, §5.6), including the
> pre-M4 decisions D10–D18. The metric code conforms to §5.6 after migration step
> M4 (2026-12-04); remaining TBD metadata is open for M5 (§0, R14).
> **Scope:** Domain design. The planned AI investigator is specified separately in
> [`AI_INVESTIGATOR.md`](AI_INVESTIGATOR.md).

## 0. Implementation status

This section reports what exists in code. It does not change any contract below.
Rows were verified against `backend/src/sentinelops/` and `backend/tests/` at
commit `13c5229` (2026-12-02, 554 tests passing) unless a row gives a later
date. The metric row reflects ADR-013 migration step M4 (2026-12-04); see
`engineering/TEST_RESULTS.md` for the test results of each step.

| Area | Spec | Status |
|---|---|---|
| `Service`, `Dependency`, `ServiceTopology` (validation, acyclicity, traversal, approved E1–E7 tested) | §5.1, §5.2 | **Implemented** |
| `Incident` with UTC window validation and lifecycle `transition_to()` | §5.3 | **Implemented** |
| `IncidentId`, `ServiceId`, `EvidenceId`, `UtcDatetime`, domain errors | §5.3, §5.5–5.7 | **Implemented** |
| Shared `Evidence` base (incident ownership + ID type segment) | §4, §5.5–5.7 | **Implemented** |
| `LogEvent` with deeply immutable `attributes` | §5.5, §6.3 | **Implemented** |
| `HealthCheckResult` | §5.7 | **Implemented** |
| Topology-aware health-check validation (`evidence/validation.py`) | §5.7 | **Implemented** |
| Static no-validation-bypass scan of production code | §6.3 | **Implemented** (test) |
| `MetricSnapshot`, `MetricName`, metric registry, topology-aware metric validation | §5.6 | **Implemented** (ADR-013 M2–M4, 2026-12-04). `domain/metric_snapshot.py` (`values: Mapping[MetricName, float]`, bounds, whole numbers, D6), `domain/metric_name.py`, `domain/metric_registry.py`, and `validate_metric_snapshot_topology()` in `evidence/validation.py`. TBD applicability, units and upper bounds remain open (Q-M1, Q-M3; M5). The old simulation registry, loader and JSON are unused and retired in M6. *(Row updated 2026-12-04; other rows not re-verified.)* |
| `RootCause`, `RootCauseCategory` | §5.4 | Not implemented |
| `InvestigationResult`, `InvestigationTrace` | §5.8, §5.9 | Not implemented |
| Sealed `EvidenceStore`, canonical serialization, fingerprint | §6.3, §6.5 | Not implemented |
| Simulator, scenarios, `GroundTruth`, T5–T7 | §3, §6.1, §6.4 | Not implemented |
| Diagnostic tools, rules engine, evidence validator (§5.4.1) | §2, §5.4.1 | Not implemented |
| LangGraph investigator | [`AI_INVESTIGATOR.md`](AI_INVESTIGATOR.md) | Not implemented (planned) |
| Remediation, evaluation, API | §2 | Not implemented |
| Isolation tests T1–T4, T8–T10 | §6.2 | Not implemented (need the modules they guard) |

## Amendment to v0.3: metric contract (ADR-013, 2026-12-04)

| Item | Change |
|---|---|
| D2 | `MetricName`, the metric registry (unit, bounds, applicable kinds) and `MetricSnapshot` live in `domain/` (§5.6). |
| D3 | `values: Mapping[MetricName, float]`. Float only, enum keys. |
| D4, D8 | No metrics outside §5.6 are part of the contract. `cpu_utilization` and `memory_utilization` are deferred from the MVP. |
| D5 | `cache_fallback_requests_per_s` applies to application services **with a `cache` dependency** (§3.5, §5.6). |
| D6 | Snapshots must be non-empty. Consistency rules within a snapshot are stated explicitly (§5.6). |
| D7 | Applicability is by service kind. Undocumented entries are marked TBD in §5.6 (open question Q-M1). |
| D10 | A snapshot holds exactly the metrics documented as applicable to its service. Missing and unexpected metrics are rejected; TBD counts as unexpected (§5.6). |
| D11 | All 12 metrics have validity minimum 0, recorded in the registry. No other metadata is inferred. |
| D12 | `int` and `float` accepted and stored as `float`; `bool`, `str`, `Decimal`, NaN and ±inf rejected. |
| D13 | `payment_failure_rate` is dropped; payment failures use `error_rate`. |
| D14 | Connection counts are whole numbers; `db_connections_max ≥ 1`; `0 ≤ active ≤ max`. |
| D15, D16 | Healthy baseline v2 (designed values, §5.6). A service with no applicable metric gets no snapshot. |
| D17 | Snapshot-only rules live in the model; topology-aware rules live in `evidence/validation.py`. |

No other section changes. Topology, propagation, root causes, isolation and
outcomes are unchanged.

## Changes from v0.2

| Review item | Change |
|---|---|
| ADR-004 approved | Topology E1–E7 is final. Clarified soft-dependency availability (§3.3), that dependency checks are independent of target liveness/readiness (§3.3, §5.7), and that all propagation parameters come from explicit scenario configuration (§3.2.1). |
| R1 approved | Fallback ceiling is a **per-scenario** setting, not a system rule. Fallback volume, added DB load and connection utilisation are recorded independently (§3.5). Added test T7. Cascading failure deferred to a separately labelled scenario. |
| R2 approved | Rejected diagnosis → `FAILED / validation_rejected`. The original proposal and rejection reasons are preserved in the execution trace. Validation rejection rate is tracked separately (§5.8, §5.9). |
| Evaluation reqs | Runtime isolation tests (T8–T10), positive type guards on entry points, and canonical serialization spec for fingerprints (§6.2–§6.5). |

## Changes from v0.1

| Review item | Change |
|---|---|
| Q1 | `api_latency_spike` removed as a root cause. Added `application_latency_regression`. Latency spike is now only an observable symptom. Added the **dependency-health verification rule** (§5.4.1). |
| Q2 | Code layout fixed: package in `backend/src/sentinelops/`, tests in `backend/tests/`, data-only top-level `simulation/` and `evaluation/` (§2.1). |
| Q3 | New immutable evidence type `HealthCheckResult` with `liveness` / `readiness` / `dependency` checks (§5.7). |
| Q4 | Exact edge table and per-edge propagation and fallback behaviour (§3). The topology is still **pending approval**. |
| Req. 1 | GroundTruth isolation: module boundaries and four enforcement tests (§6.2). |
| Req. 2 | Immutability now covers nested containers, plus a sealed, fingerprinted evidence store (§6.3). |
| Req. 3 | New `InvestigationResult` with outcome `DIAGNOSED` / `ABSTAINED` / `FAILED`, kept separate from `RootCause` (§5.8). |
| Req. 4 | Determinism rules now have static enforcement tests (§6.4). |

---

## 1. Vocabulary

| Term | Meaning | Example |
|---|---|---|
| **Root cause** | The single originating fault: a *category* located in one *component*. | `redis_outage` in `redis-cache` |
| **Affected component** | Any service whose observable behaviour changed because of the incident, **including** the root-cause component. | `redis-cache`, `inventory-service`, `order-service`, `database` |
| **Propagated failure / symptom** | Changed behaviour in a component caused by a fault elsewhere. Real, but **not** the cause. | `inventory-service` p99 latency ×3 due to cache fallback |
| **Evidence** | Immutable, ID-addressable observation: `LogEvent`, `MetricSnapshot` or `HealthCheckResult`. Raw fact, not interpretation. | `INC-7f3a2c-HC-0004`: `inventory-service` → `redis-cache` dependency check = unhealthy |
| **Misleading signal** | Real evidence that points at the wrong component. | `database` connection count rising during a Redis outage |
| **Investigation outcome** | Whether the investigation produced a validated diagnosis. **Not** a root cause. | `ABSTAINED` (insufficient evidence) |

**Direction convention.** Edges point **caller → callee** ("source depends on target").
Faults propagate **against** edge direction, to *dependents*. Code uses
`dependencies_of()` / `dependents_of()`. It never uses "upstream/downstream".

---

## 2. System Architecture

```mermaid
flowchart LR
    subgraph API["api/ (FastAPI) — later"]
        R[Routes / Schemas]
    end

    subgraph DOMAIN["domain/ — observable models only"]
        TOP[ServiceTopology<br/>Service · Dependency]
        INC[Incident]
        EV[Evidence<br/>LogEvent · MetricSnapshot · HealthCheckResult]
        RC[RootCause]
        IR[InvestigationResult]
    end

    subgraph EVSTORE["evidence/"]
        STORE[(Sealed EvidenceStore<br/>read-only after seal)]
    end

    subgraph SIM["simulation/"]
        SC[Scenario + seed] --> GEN[Generator]
        GT[(GroundTruth<br/>HIDDEN)]
        GEN --> GT
    end

    subgraph INVESTIGATE["diagnostics/ + investigation/"]
        TOOLS[Diagnostic tools]
        RULES[Rules engine]
        AGENT[LangGraph investigator — later]
        VAL[Evidence validator]
    end

    EVAL[evaluation/]

    GEN -->|observable data only| STORE
    TOOLS -->|read| STORE
    RULES & AGENT --> TOOLS
    RULES & AGENT -->|produce| IR
    VAL -->|checks IR against| STORE
    EVAL -->|compares IR with| GT
    R --> RULES & AGENT & EVAL

    classDef hidden fill:#fde2e2,stroke:#c0392b,color:#000;
    class GT hidden;
```

The LangGraph investigator's planned internals (state, six diagnostic tools,
routing, bounds and the validation step) are documented in
[`AI_INVESTIGATOR.md`](AI_INVESTIGATOR.md). It uses the contracts in this
document unchanged.

### 2.1 Repository and package layout (approved, Q2)

```text
backend/
├── pyproject.toml            # single project definition (created in next milestone)
├── src/sentinelops/
│   ├── domain/               # observable models; imports nothing else from sentinelops
│   ├── evidence/             # sealed evidence store + read-only query interface
│   ├── simulation/           # generator, scenario loading, ground_truth.py
│   ├── diagnostics/          # tools, rules engine, evidence validator
│   ├── investigation/        # LangGraph workflow (later)
│   ├── remediation/          # allowlist + approval (later)
│   ├── evaluation/           # metrics, benchmark runner — sole reader of GroundTruth
│   └── api/                  # FastAPI (later)
└── tests/
simulation/{scenarios,fixtures}/        # scenario definitions & fixtures (data only)
evaluation/{datasets,benchmarks,reports}/  # datasets & generated reports (data only)
```

### 2.2 Allowed imports (enforced by test, §6.2)

| Module | May import | Must NOT import |
|---|---|---|
| `domain` | stdlib, pydantic | any other `sentinelops.*` |
| `evidence` | `domain` | `simulation`, `evaluation` |
| `diagnostics`, `investigation`, `remediation` | `domain`, `evidence` | **`simulation`, `evaluation`** |
| `simulation` | `domain`, `evidence` | `diagnostics`, `investigation`, `evaluation` |
| `evaluation` | everything | — |
| `api` | everything **except** `simulation.ground_truth` outside evaluation endpoints | — |

---

## 3. Topology and Failure Propagation (ADR-004 — Accepted)

### 3.1 Dependency graph

```mermaid
flowchart TD
    O[order-service<br/>application]
    P[payment-service<br/>application]
    I[inventory-service<br/>application]
    D[(database<br/>database)]
    C[(redis-cache<br/>cache)]

    O -->|E1 sync_rpc · HARD| P
    O -->|E2 sync_rpc · HARD| I
    O -->|E3 database · HARD| D
    P -->|E4 database · HARD| D
    I -->|E5 database · HARD| D
    I -.->|E6 cache · SOFT<br/>fallback → E5| C
    O -.->|E7 cache · SOFT<br/>fallback → E3| C
```

The graph is acyclic. `database` and `redis-cache` have no outgoing edges.
`order-service` has no dependents. It's the user-facing entry point, which is
where most alerts fire.

### 3.2 Edge specification

**Request share** is the fraction of the *caller's* requests that use this edge.
It controls how strongly a callee failure shows up in the caller.
The values below are the **defaults of the baseline scenario configuration**.
They aren't constants in code (§3.2.1).

| Edge | Caller → Callee | Kind | Crit. | Purpose | Default request share | Default caller timeout |
|---|---|---|---|---|---|---|
| E1 | order → payment | sync_rpc | hard | charge at checkout | 0.30 (checkout only) | 2000 ms |
| E2 | order → inventory | sync_rpc | hard | reserve stock at checkout; stock lookups on browse | 0.60 | 1000 ms |
| E3 | order → database | database | hard | read/write orders | 1.00 | 500 ms (conn. acquire) |
| E4 | payment → database | database | hard | persist payment records | 1.00 | 500 ms |
| E5 | inventory → database | database | hard | stock records; **also the cache-miss fallback path** | 1.00 | 500 ms |
| E6 | inventory → redis | cache | soft | read-through cache of stock levels (baseline hit ratio ≈ 0.90) | 0.90 | 50 ms |
| E7 | order → redis | cache | soft | read cache for order summaries (baseline hit ratio ≈ 0.70) | 0.40 | 50 ms |

#### 3.2.1 Explicit scenario configuration

Every number that shapes propagation comes from the scenario definition. The
simulator code holds **no** numeric propagation constants. Where a value is
omitted, it falls back to a named, documented **baseline profile**, and the
fully resolved configuration is recorded in `GroundTruth`. That way every run
states exactly which parameters produced it.

Illustrative structure. The file format is decided in the simulator milestone;
JSON is preferred because it needs no extra dependency.

```json
{
  "scenario_id": "redis-outage-protected-fallback-01",
  "category": "redis_outage",
  "component_id": "redis-cache",
  "seed": 1042,
  "baseline_profile": "baseline-v1",
  "edges": {
    "E6": { "request_share": 0.90, "timeout_ms": 50, "baseline_cache_hit_ratio": 0.90 },
    "E7": { "request_share": 0.40, "timeout_ms": 50, "baseline_cache_hit_ratio": 0.70 }
  },
  "resource_thresholds": {
    "database": { "db_connections_max": 100 }
  },
  "health_thresholds": {
    "unhealthy_error_rate": 0.50,
    "degraded_error_rate": 0.05,
    "degraded_p99_multiplier": 2.0
  },
  "fallback_protection": {
    "enabled": true,
    "db_connection_utilisation_ceiling": 0.85
  }
}
```

The scenario loader validates this with Pydantic: shares are in [0, 1],
timeouts are > 0, and the ceiling is in (0, 1). An unknown key is an error,
not silently ignored.

### 3.3 Propagation semantics

**Hard edge, callee failing** (errors, refused connections, unreachable):

- The caller's requests that use the edge fail.
  Caller `error_rate ≈ request_share × callee failure fraction`.
- If failures are timeouts, caller latency for those requests ≈ caller timeout.
- Caller logs: `ERROR` with a specific `error_type` (`DependencyUnavailableError`,
  `DependencyTimeoutError`, `PoolTimeoutError` for E3–E5) and an attribute
  `dependency=<callee>`.
- Caller **dependency** health check for that callee → `unhealthy`.
  Caller **liveness** stays `healthy`, because the process is fine.
  Caller **readiness** stays `healthy`, because readiness checks only the
  caller's own resources (see §5.7). This mismatch is deliberate and realistic.

**Hard edge, callee slow** (latency up, still succeeding):

- Caller latency rises by about `request_share × callee latency increase`, capped at the caller timeout.
- Requests that exceed the caller timeout become `DependencyTimeoutError`s. So a
  slow callee can *create* errors in its caller even when the callee reports none.
- Caller dependency check → `degraded`.

**Soft edge, callee failing** (E6, E7). **The caller stays available but
degrades:**

- The caller catches the error and **falls back to `database`**. No user-facing
  errors are attributable to the cache. Liveness and readiness stay `healthy`,
  and error_rate does not rise because of the cache.
- What does degrade is **latency** and **resource consumption**. CPU rises a
  little from the extra DB round-trips, more DB connections are held, and query
  volume rises. The health classification below may therefore mark the caller
  `degraded` (because of p99) while it is still fully available.
- Caller logs: `WARNING` `CacheUnavailableError` with `fallback=database`.
  After the first N occurrences the caller logs a periodic summary instead,
  like a circuit breaker opening. N is a scenario parameter.
- Caller latency rises by the fallback cost: cache hit ratio × (DB read latency − cache latency).
- **Fallback load is transferred to `database`.** Active connections and query
  rate rise in proportion to the lost hit ratio. This is the main source of
  misleading DB evidence. How much load is allowed is governed per scenario (§3.5).
- Caller dependency check for redis → `unhealthy`. Caller readiness → `healthy`.

**Soft edge, callee slow:** the cache call times out at the configured E6/E7
timeout, then follows the same fallback path.

**Dependency checks are independent of the target's own checks.** A
`dependency` check records *this caller's* ability to reach and use a specific
target. It is a separate observation from the target's own `liveness` and
`readiness`. The simulator derives each one from its own model, so they can
legitimately disagree. For example, during DB connection exhaustion the database
is *live* while callers' dependency checks are `unhealthy`. An investigator must
not treat one as a substitute for the other, and the evidence validator (§5.4.1)
names which kind it accepts.

**Caller health classification.** The simulator applies the same documented
thresholds everywhere, configurable per scenario:

- `unhealthy`: error_rate ≥ 0.50, or liveness check fails
- `degraded`: error_rate ≥ 0.05, or p99 ≥ 2 × baseline p99
- `healthy`: otherwise

**Transitive effects.** A `database` fault reaches `order-service` twice: directly
(E3) and through `payment-service` / `inventory-service` (E1, E2). The simulator
computes effects in reverse topological order (callees first). This is
deterministic and well-defined because the graph is a DAG.

### 3.4 Expected propagation per root-cause category

| Category (component) | Root-cause signals | Propagated components | Misleading signals | Unaffected |
|---|---|---|---|---|
| `database_connection_exhaustion` (`database`) | `db_connections_active == db_connections_max`; `db_connection_wait_ms` high; DB readiness `unhealthy`; DB liveness `healthy` | order, payment, inventory: `PoolTimeoutError`, error_rate up; dep checks → database `unhealthy` | order shows the *most* errors (E3 + E1 + E2) and is where the alert fires | redis-cache |
| `redis_outage` (`redis-cache`) | redis liveness `unhealthy`; `cache_connection_errors_per_s` high | inventory, order: latency up, `cache_fallback_requests_per_s` up, `WARNING CacheUnavailableError`; **database: query rate, connections and latency up from fallback load** | DB metrics rising. In the protected-fallback scenario the DB stays below its configured ceiling (§3.5) | payment |
| `payment_service_failure` (`payment-service`) | payment error_rate high with **its own** `error_type` (e.g. `PaymentProcessingError`); payment dep check → database `healthy` | order: checkout errors with `DependencyUnavailableError dependency=payment-service` | — | inventory, database, redis |
| `application_latency_regression` (X ∈ {order, payment, inventory}) | X p99 ≥ 2× baseline; X error_rate low; **all of X's dependency checks `healthy`**; deployment marker log on X shortly before onset | Dependents of X: latency up, possibly `DependencyTimeoutError` | Dependents may show *errors* while X shows only latency | Everything X doesn't call or isn't called by |

**Why `payment_service_failure` and `application_latency_regression` on payment are different:**
the first is about errors that payment-service produces itself. The second is
about slowness while payment-service still succeeds. They can overlap at the
caller (§3.3: slow callee → caller timeouts), which is risk R5.

### 3.5 Redis fallback protection (R1 — Accepted)

**Goal:** in the initial MVP, a Redis outage must raise database load without
exhausting the database. Otherwise the evidence becomes indistinguishable from
`database_connection_exhaustion`.

**The ceiling is a scenario setting, not a system rule.** It applies only when
a scenario sets `fallback_protection.enabled = true`. The value comes from
`db_connection_utilisation_ceiling` in that scenario (0.85 in the protected
fallback scenario). No other scenario is constrained by it, and no code path
hard-codes 0.85.

**Enforcement: reject, don't clamp.** When the scenario is loaded, the simulator
computes the peak fallback demand implied by its parameters. If peak utilisation
would exceed the ceiling, generation fails with `ScenarioConfigurationError`.
It does **not** silently clip the numbers, because clipping would invent a
protection mechanism that the simulated system doesn't have. It would also make
the metrics internally inconsistent: higher fallback volume with less DB load
than it implies.

**Three quantities, recorded independently:**

| Quantity | Observable evidence (visible to tools) | Causal record (hidden, `GroundTruth.propagation`) |
|---|---|---|
| Fallback request volume | caller `MetricSnapshot`: `cache_fallback_requests_per_s` (new metric; application services with a `cache` dependency, i.e. order-service and inventory-service; ADR-013 D5) | per edge E6/E7: fallback request rate per sample |
| Additional database load | database `MetricSnapshot`: `db_queries_per_s` (new metric, database kind) | added queries/s and added active connections attributable to E6/E7 versus baseline |
| Connection utilisation | database `MetricSnapshot`: `db_connection_utilisation` (new metric, ratio). Must equal `active / max` within 1e-9 | peak utilisation over the window, plus the configured ceiling |

Why record the causal record separately from observable metrics: an observer
can only see *total* DB query rate. The portion **caused by** the fallback is
ground truth, which is useful for evaluation and for asserting the simulator's
own causal correctness, but never shown to the investigator.

**Test T7 (protected fallback):** generate the protected-fallback Redis scenario and assert:

1. DB `db_queries_per_s` and `db_connections_active` during the outage are higher than the pre-incident baseline samples.
2. Every DB `db_connection_utilisation` sample is ≤ the configured ceiling (0.85) and < 1.0.
3. No `PoolTimeoutError` log events. DB readiness is never `unhealthy`.
4. Callers' `cache_fallback_requests_per_s` > 0 during the outage.
5. Hidden propagation record: added DB load > 0 and peak utilisation ≤ ceiling.
6. A config that would breach the ceiling raises `ScenarioConfigurationError`.

**Future (not MVP): cascading failure scenario.** This is a separately labelled
scenario family (`redis_outage_cascade`) where protection is disabled and the
fallback load *does* exhaust the database. Its ground truth must carry an
explicit **causal chain** (`redis-cache` outage → E6/E7 fallback → database
exhaustion → dependent errors), with `root_cause = redis_outage @ redis-cache`
and `database` marked `propagated`. That needs a `causal_chain` field in
`GroundTruth`, which gets designed when that scenario is introduced.

---

## 4. Domain Model Overview

```mermaid
classDiagram
    direction LR

    class ServiceTopology {
        services: tuple~Service~
        dependencies: tuple~Dependency~
        dependencies_of(id) tuple
        dependents_of(id) tuple
        transitive_dependents(id) frozenset
    }
    class Service {
        id: ServiceId
        display_name: str
        kind: ServiceKind
    }
    class Dependency {
        source_id: ServiceId «caller»
        target_id: ServiceId «callee»
        kind: DependencyKind
        criticality: Criticality
    }
    class Incident {
        id: IncidentId
        title: str
        severity: Severity
        status: IncidentStatus
        reported_service_id: ServiceId
        detected_at, window_start, window_end
        transition_to(status)
    }
    class Evidence {
        «common fields»
        id: EvidenceId
        incident_id: IncidentId
        service_id: ServiceId
        timestamp: datetime
    }
    class LogEvent {
        level: LogLevel
        message: str «UNTRUSTED»
        error_type: str?
        trace_id: str?
        attributes: Mapping «read-only»
    }
    class MetricSnapshot {
        values: Mapping~MetricName,float~ «read-only»
    }
    class HealthCheckResult {
        check_type: HealthCheckType
        status: HealthStatus
        target_service_id: ServiceId?
        response_time_ms: float?
        detail: str? «UNTRUSTED»
    }
    class RootCause {
        category: RootCauseCategory
        component_id: ServiceId
    }
    class InvestigationResult {
        incident_id: IncidentId
        outcome: InvestigationOutcome
        root_cause: RootCause?
        abstention_reason: AbstentionReason?
        failure_reason: FailureReason?
    }
    class GroundTruth {
        «simulation/ — evaluation-only»
        incident_id, scenario_id, seed
        root_cause: RootCause
        expected_outcome: ExpectedOutcome
        component_roles: Mapping
        evidence_roles: Mapping
        resolved_config: ScenarioConfig
        propagation: PropagationRecord
    }
    class InvestigationTrace {
        «observable data + investigator output only»
        steps: tuple~TraceStep~
        proposed_diagnosis: ProposedDiagnosis?
        validation: ValidationReport?
        final_outcome: InvestigationOutcome
    }

    ServiceTopology *-- Service
    ServiceTopology *-- Dependency
    Evidence <|-- LogEvent
    Evidence <|-- MetricSnapshot
    Evidence <|-- HealthCheckResult
    Evidence --> Incident
    Evidence --> Service
    Incident --> Service : reported_service_id
    InvestigationResult --> Incident
    InvestigationResult o-- RootCause : 0..1
    InvestigationTrace ..> InvestigationResult : final_outcome matches
    GroundTruth *-- RootCause
    GroundTruth ..> Incident
```

`Evidence` is a shared base model for the four common fields. It's justified
because all three evidence types need the same ID/incident/time validation.
Without it, that validation would be written three times.

---

## 5. Model Specifications

**Conventions:**

- Pydantic v2, `extra="forbid"`.
- Evidence and value objects are `frozen=True`, with **deeply** immutable
  containers (§6.3).
- Enums are `StrEnum`.
- All datetimes are timezone-aware UTC.
- Field-level rules live in models. Cross-object rules (topology membership,
  time window, metric applicability) live in validator functions that receive
  the needed context.

### 5.1 Service

| Field | Type | Validation |
|---|---|---|
| `id` | `ServiceId` | `^[a-z][a-z0-9-]{1,39}$` |
| `display_name` | `str` | 1–80 chars |
| `kind` | `ServiceKind` | `application` \| `database` \| `cache` |

It's a static definition with no runtime health. Health is *observed*, through
`HealthCheckResult` and metrics.

### 5.2 Dependency and ServiceTopology

| Field | Type | Validation |
|---|---|---|
| `source_id`, `target_id` | `ServiceId` | both exist in topology; `source_id != target_id` |
| `kind` | `DependencyKind` | `sync_rpc`→application, `database`→database, `cache`→cache target |
| `criticality` | `Criticality` | `hard` \| `soft` |

`ServiceTopology` invariants: unique service IDs, no duplicate edges, no
self-loops, **acyclic**, and kind ↔ target consistency. Propagation parameters
(request share, timeouts) are **not** domain fields. They are simulation
parameters (§3.2).

### 5.3 Incident

| Field | Type | Validation |
|---|---|---|
| `id` | `IncidentId` | `INC-` + 6 hex, a deterministic hash of `(scenario_id, seed)` |
| `title` | `str` | 1–200 chars (alert text) |
| `severity` | `Severity` | `sev1`..`sev4` |
| `status` | `IncidentStatus` | transitions per lifecycle table |
| `reported_service_id` | `ServiceId` | where the alert fired; not necessarily the root cause |
| `detected_at`, `window_start`, `window_end` | UTC `datetime` | `start ≤ detected ≤ end`; `start < end`; duration ≤ 6h |

It contains no scenario id, category or answer.

```mermaid
stateDiagram-v2
    [*] --> open: simulator creates
    open --> investigating
    investigating --> diagnosed: outcome DIAGNOSED
    investigating --> inconclusive: outcome ABSTAINED
    investigating --> open: outcome FAILED (retry allowed)
    inconclusive --> investigating: re-run
    diagnosed --> resolved
    inconclusive --> resolved: manual
    resolved --> [*]
```

### 5.4 RootCause

| Field | Type | Validation |
|---|---|---|
| `category` | `RootCauseCategory` | closed enum, **no `unknown`/`abstain` member** |
| `component_id` | `ServiceId` | compatible with category (table below, checked with topology) |

| Category | Permitted component |
|---|---|
| `database_connection_exhaustion` | kind `database` |
| `redis_outage` | kind `cache` |
| `payment_service_failure` | `payment-service` |
| `application_latency_regression` | kind `application` |

"Latency spike" appears **only** as a symptom: metric values and log messages,
never in this enum.

#### 5.4.1 Dependency-health verification rule (Q1)

An `InvestigationResult` claiming `application_latency_regression` on component X
is **rejected by the evidence validator** unless it cites, for **every direct
dependency** of X (hard *and* soft), at least one piece of evidence from the
incident window showing that dependency is healthy. That evidence can be a
`dependency` health check from X with status `healthy`, or the dependency's own
`MetricSnapshot` within normal bounds.

Why soft dependencies are included: a Redis outage also makes
`inventory-service` slow. Without the soft edges, a cache outage would be
misdiagnosed as a regression.

Why only *direct* dependencies: if `inventory-service` is slow because the
database is slow, `inventory-service` itself shows non-healthy latency, so it
fails the check for its dependent `order-service`.

This rule is specified here and implemented in the evidence-validation
milestone.

### 5.5 LogEvent (evidence)

| Field | Type | Validation |
|---|---|---|
| *common* | `id` = `{incident_id}-LOG-{nnnn}` | ID prefix must equal `incident_id` |
| `level` | `LogLevel` | `debug`..`critical` |
| `message` | `str` | 1–2000 chars. **UNTRUSTED**, stored verbatim, never interpreted |
| `error_type` | `str \| None` | ≤ 100 chars, `^[A-Za-z][A-Za-z0-9_.]*$` |
| `trace_id` | `str \| None` | hex, ≤ 32 chars |
| `attributes` | read-only `Mapping[str, str\|int\|float\|bool]` | ≤ 20 keys; key ≤ 64; str value ≤ 256 |

### 5.6 MetricSnapshot (evidence) — amended by ADR-013

> This is the **approved contract** (ADR-013, 2026-12-04, D1–D18). It is
> implemented by migration step M4 (§0). Entries marked TBD are still open for M5.

**Location (ADR-013 D2):** `MetricSnapshot` lives in `domain/metric_snapshot.py`.
`MetricName` and the metric registry (unit, bounds, applicable kinds) also live
in `domain/`. All of them can be imported without importing `simulation`, as
§2.2 requires for `diagnostics`.

| Field | Type | Validation |
|---|---|---|
| *common* | `id` = `{incident_id}-MET-{nnnn}` | |
| `values` | read-only `Mapping[MetricName, float]` | non-empty; `MetricName` keys only; values as below; within each metric's validity bounds; whole numbers where required; consistency rules below |

**Values (ADR-013 D12).** `int` and `float` are accepted and stored as `float`.
`bool`, `str`, `Decimal`, NaN, +inf and −inf are rejected. Keys are
`MetricName` members or their exact string values (JSON input).

**Validity bounds and counts (ADR-013 D11, D14).** Every metric has minimum 0,
recorded in the registry. `db_connections_active` and `db_connections_max` are
whole numbers, and `db_connections_max ≥ 1` (whole and > 0). Validity bounds say
what a value can be at all. They are **not** healthy ranges (Q-M7).

**Consistency rules within one snapshot (ADR-013 D6):**

- `latency_p50_ms ≤ latency_p99_ms` when both are present.
- `db_connections_active ≤ db_connections_max` when both are present.
- `|db_connection_utilisation − db_connections_active / db_connections_max| ≤ 1e-9`
  when all three are present (R1, R12).

These rules, the bounds and the value rules need only the snapshot, so the
model enforces them.

**Applicability and completeness (ADR-013 D5, D7, D10, D17):**

- Metrics apply by **service kind**, not by service ID.
- `cache_fallback_requests_per_s` additionally requires the service to have at
  least one `cache` dependency.
- A snapshot must contain **exactly** the metrics documented as applicable to
  its service: missing applicable metrics and unexpected metrics are rejected.
  A metric whose cell is TBD for the service's kind is unexpected.
- These are cross-object rules. They are checked by a validator in
  `evidence/validation.py` that receives the topology (§5 conventions), not by
  the model.
- A service with no applicable metric gets **no** snapshot (D16). In the approved
  topology that is `redis-cache`, whose health remains observable through
  `HealthCheckResult` (§3.4).

**`MetricName` MVP set.**

- **TBD** means the approved documents do not decide the entry. It does **not**
  mean "not applicable", but until decided it may not appear in a snapshot.
  These entries are open question Q-M1 in ADR-013 (M5).
- Units and upper bounds for metrics not from R1 are still open (rest of Q-M3, M5).

| `MetricName` | Unit | Validity bounds | application | database | cache |
|---|---|---|---|---|---|
| `request_rate_rps` | TBD | ≥ 0 | TBD | TBD | TBD |
| `error_rate` | TBD | ≥ 0 | yes (§3.3, §3.4) | TBD | TBD |
| `latency_p50_ms` | TBD | ≥ 0 | TBD | TBD | TBD |
| `latency_p99_ms` | TBD | ≥ 0 | yes (§3.3, §3.4) | TBD | TBD |
| `db_connections_active` | TBD | ≥ 0, whole | TBD | yes (§3.4, §3.5, T7) | TBD |
| `db_connections_max` | TBD | ≥ 1, whole | TBD | yes (§3.4, §3.5) | TBD |
| `db_connection_wait_ms` | TBD | ≥ 0 | TBD | yes (§3.4) | TBD |
| `db_connection_utilisation` | ratio | 0–1 | no | yes | no |
| `db_queries_per_s` | queries/s | ≥ 0 | no | yes | no |
| `cache_hit_ratio` | TBD | ≥ 0 | TBD | TBD | TBD |
| `cache_connection_errors_per_s` | TBD | ≥ 0 | TBD | TBD | TBD |
| `cache_fallback_requests_per_s` | req/s | ≥ 0 | yes, only with a `cache` dependency | no | no |

**Deferred from the MVP (ADR-013 D8):** `cpu_utilization`, `memory_utilization`.

**Not part of the contract:** `pool_timeout_count`, `query_latency_ms`, and the
cache `availability` and `latency_ms` metrics (ADR-013 D4); `payment_failure_rate`
(D13: payment failures use `error_rate`).

**Healthy baseline `healthy-baseline-v2` (ADR-013 D15).** These are **designed
simulation values, not measured production values**. They are synthetic
assumptions chosen to be internally consistent with the approved topology and
default edge configuration (§3.2).

| Service | Metric | Value | Basis |
|---|---|---|---|
| order-service | `error_rate` | 0.002 | unchanged from v1 |
| | `latency_p99_ms` | 450.0 | new; v1's p95 cannot be converted to p99 |
| | `cache_fallback_requests_per_s` | 0.0 | v1 `fallback_request_rate`, moved to the caller (D5, E7) |
| payment-service | `error_rate` | 0.001 | v1 `payment_failure_rate` (D13) |
| | `latency_p99_ms` | 400.0 | new; 2× = 800 ms stays below the 2000 ms E1 timeout (R5) |
| inventory-service | `error_rate` | 0.002 | unchanged from v1 |
| | `latency_p99_ms` | 150.0 | new; 2× = 300 ms stays below the 1000 ms E2 timeout |
| | `cache_fallback_requests_per_s` | 0.0 | D5 (E6) |
| database | `db_connections_active` | 35.0 | unchanged from v1 |
| | `db_connections_max` | 100.0 | implied by v1's 0.35 utilisation at 35 connections |
| | `db_connection_utilisation` | 0.35 | unchanged; equals 35 / 100 |
| | `db_connection_wait_ms` | 1.0 | new; near-zero wait at 35% pool use |
| | `db_queries_per_s` | 163.2 | new; one query per DB request: order 120 + payment 36 (0.30 × 120) + inventory cache misses 7.2 (72 × 0.10) |
| redis-cache | — | — | no applicable metric (D16) |

### 5.7 HealthCheckResult (evidence, new — Q3)

| Field | Type | Validation |
|---|---|---|
| *common* | `id` = `{incident_id}-HC-{nnnn}`; `service_id` = the service **performing** the check | |
| `check_type` | `HealthCheckType` | `liveness` \| `readiness` \| `dependency` |
| `status` | `HealthStatus` | `healthy` \| `degraded` \| `unhealthy` \| `unknown` |
| `target_service_id` | `ServiceId \| None` | **required iff** `check_type == dependency`; must be a real edge `service_id → target` (cross-object check) |
| `response_time_ms` | `float \| None` | ≥ 0; `None` when status is `unknown` (check timed out) |
| `detail` | `str \| None` | ≤ 500 chars, **UNTRUSTED** |

| Check type | Question it answers | Includes dependencies? | Applies to |
|---|---|---|---|
| `liveness` | Is the process up and responsive? | No | all kinds |
| `readiness` | Can it serve traffic **with its own resources** (threads, memory, DB: accepting connections)? | **No**. Including shared dependencies in readiness causes cascading removal in real systems, so we don't. | all kinds |
| `dependency` | Can *this caller* reach and use dependency T right now? | Yes, one target per result | application services only |

A `dependency` check is the **caller's** view of a specific target. It is not
a proxy for the target's own liveness or readiness, and it may disagree with
them (§3.3).

That gives three independent signals, which is what makes realistic
contradictions possible. "Liveness healthy, readiness healthy, dependency →
database unhealthy" is the normal signature of a *propagated* failure.
"Readiness unhealthy" on the database itself is a *root-cause* signal.
`unknown` means "couldn't observe". It is not evidence of health.

No probe intervals, restart policies or orchestration semantics are modelled.

### 5.8 InvestigationResult (new — Req. 3)

| Field | Type | Validation |
|---|---|---|
| `incident_id` | `IncidentId` | |
| `outcome` | `InvestigationOutcome` | `DIAGNOSED` \| `ABSTAINED` \| `FAILED` |
| `root_cause` | `RootCause \| None` | **present iff `DIAGNOSED`** |
| `abstention_reason` | `AbstentionReason \| None` | present iff `ABSTAINED`: `insufficient_evidence` \| `contradictory_evidence` |
| `failure_reason` | `FailureReason \| None` | present iff `FAILED`: `step_limit_exceeded` \| `tool_error` \| `invalid_model_output` \| `validation_rejected` \| `timeout` |

- **`ABSTAINED` is a deliberate, valid answer.** The investigator concluded that
  the evidence doesn't support a diagnosis.
- **`FAILED` means the process broke.** It is never counted as a correct
  abstention, even when the expected outcome was to abstain. Otherwise a crashing
  investigator would score well on abstention.
- **R2 (Accepted):** a proposed diagnosis that the evidence validator rejects is
  recorded as `outcome = FAILED`, `failure_reason = validation_rejected`.
  `root_cause` is then `None`. It is **never** counted as `ABSTAINED`. The
  rejected proposal isn't lost: it's preserved in the execution trace (§5.9).
- Supporting/contradicting evidence IDs and confidence get added to this model in
  the evidence-validation milestone. The outcome invariants above are fixed now.

`GroundTruth.expected_outcome` uses a separate two-value enum,
`ExpectedOutcome = diagnose | abstain`. A scenario can never "expect" failure.

**Evaluation metrics derived from outcomes.** Each is reported separately and
never merged:

| Metric | Definition |
|---|---|
| Root-cause top-1 accuracy | `DIAGNOSED` with `root_cause == truth` ÷ scenarios expecting `diagnose` |
| Correct abstention rate | `ABSTAINED` ÷ scenarios expecting `abstain` |
| Failure rate | `FAILED` (any reason) ÷ all investigations |
| **Validation rejection rate** | `FAILED / validation_rejected` ÷ all investigations. Also reported as ÷ investigations that proposed a diagnosis. |

### 5.9 Investigation trace (shape fixed now, built with the investigator)

This is an append-only record of one investigation run, kept alongside the
`InvestigationResult`. It contains only observable data and investigator
output, **never** ground truth (verified by T9).

| Field | Purpose |
|---|---|
| `incident_id`, `investigator` (e.g. `rules-v1`, `ollama:<model>`) | identity |
| `steps: tuple[TraceStep, ...]` | each tool call: tool name, validated input, bounded output summary, evidence IDs returned, duration, error |
| `proposed_diagnosis: ProposedDiagnosis \| None` | the investigator's claim (`root_cause` + cited evidence IDs) **as proposed, before validation** |
| `validation: ValidationReport \| None` | validator verdict: `accepted` / `rejected`, plus `rejections: tuple[ValidationRejection, ...]` each with a `code` (e.g. `unknown_evidence_id`, `foreign_incident_evidence`, `incompatible_component`, `missing_dependency_health_evidence`), message and the evidence IDs involved |
| `final_outcome` | must equal `InvestigationResult.outcome` |

Invariant: if `final_outcome == FAILED` with reason `validation_rejected`, then
`proposed_diagnosis` is present and `validation.verdict == rejected` with at least
one rejection. This keeps every rejected diagnosis auditable.

---

## 6. Simulator Relationship and Enforced Guarantees

### 6.1 Generation flow

```mermaid
sequenceDiagram
    participant S as Scenario (YAML/JSON in /simulation/scenarios)
    participant G as Generator
    participant Store as EvidenceStore
    participant GT as GroundTruth
    participant T as Diagnostic tools

    S->>G: category, component, params, noise, seed
    G->>G: rng = random.Random(seed); clock = SimulatedClock(base_time)
    G->>Store: add Incident + evidence (unlabelled)
    G->>Store: seal() → fingerprint (SHA-256)
    G-->>GT: returned separately to caller (evaluation)
    T->>Store: read-only queries
    Note over T,GT: diagnostics/investigation cannot import simulation/ or evaluation/
```

The generator returns `SimulationOutput(store: SealedEvidenceStore, ground_truth: GroundTruth)`.
Only the store is handed to diagnostics. The ground truth stays with whoever
ran the simulation, which is evaluation code or tests.

`GroundTruth` fields:

- `root_cause`
- `expected_outcome`
- `component_roles: Mapping[ServiceId, ComponentRole]` (`root_cause` | `propagated` | `unaffected`)
- `evidence_roles: Mapping[EvidenceId, EvidenceRole]` (`root_cause_signal` | `propagated_symptom` | `background_noise` | `misleading` | `adversarial`)
- `resolved_config`: the fully resolved scenario configuration (§3.2.1)
- `propagation`: the hidden causal record (§3.5), e.g. per-edge fallback volume,
  added DB load, and peak utilisation versus the ceiling

### 6.2 GroundTruth isolation (Req. 1) — enforcement

Python can't truly sandbox in-process code, so isolation is enforced
**architecturally and by tests**, both static and **runtime**. The boundary that
matters most is what reaches the LLM: tool outputs and investigation traces.

**Positive type guards on entry points.** Every tool and investigator entry
point accepts only an allow-listed set of types (`SealedEvidenceStore`,
`ServiceTopology`, `IncidentId`, typed tool inputs) and checks them at runtime
with `isinstance`. Anything else raises `TypeError`. The guard is *positive*
(allow-list) rather than "reject GroundTruth", because the investigation package
isn't allowed to import `GroundTruth` in the first place. The allow-list stays
correct as new hidden types are added.

#### Static tests

| # | Test | Catches |
|---|---|---|
| T1 | **Import-boundary test**: parse every module in `diagnostics/`, `investigation/`, `remediation/`, `evidence/`, `domain/` with stdlib `ast` and fail on any import of `sentinelops.simulation` or `sentinelops.evaluation` (and on the §2.2 table in general). No extra dependency is needed. | A developer importing ground truth into the investigator |
| T2 | **Schema test**: tool output models and domain evidence JSON schemas contain none of the label field names (`scenario_id`, `seed`, `expected_outcome`, `component_roles`, `evidence_roles`, `role`). | Labels leaking through a tool response shape |
| T3 | **Serialized data leak test**: for every scenario, serialize the sealed store and assert it contains no `scenario_id`, no root-cause category string and no evidence-role value. | Labels leaking through generated *content*, e.g. a log template that says "redis_outage" |
| T4 | **Signature test**: inspecting type hints of every tool and investigator entry point, all parameter types are in the allow-list. None is `GroundTruth`, `SimulationOutput` or `Any`. | Entry point *declared* to accept hidden data |

#### Runtime tests

| # | Test | Catches |
|---|---|---|
| T8 | **Entry-point rejection**: call every tool and investigator entry point with a `GroundTruth`, a `SimulationOutput`, and a `SimpleNamespace` duck-typed to look like a store. Each must raise `TypeError` before doing any work. | Hidden data passed in despite type hints (hints aren't enforced by Python) |
| T9 | **Canary labels**: generate scenarios whose `GroundTruth` carries unique canary strings derived from the seed (e.g. `scenario_id = "CANARY-<hex>"`, and evidence roles keyed under canary IDs where applicable). Run the rules engine (later, the agent with a stub model) end to end. Serialize **every tool output, the full `InvestigationTrace` and the `InvestigationResult`**, and assert that no canary and no role/category label string appears. | Labels leaking at runtime into outputs or traces, through any path |
| T10 | **Module-load isolation**: in a fresh subprocess, load a sealed store from a serialized fixture (not via the generator), run an investigation, then assert `sentinelops.simulation` and `sentinelops.evaluation` are **absent from `sys.modules`**. | Indirect or lazy imports of hidden modules that the static AST scan misses (e.g. `importlib`, transitive imports) |

### 6.3 Evidence immutability (Req. 2)

`frozen=True` alone is **not enough**. It blocks `event.message = "x"` but not
`event.attributes["k"] = "x"`, because the dict inside is still mutable.
That's a common Pydantic pitfall. Proposed measures:

1. Mapping fields are converted to `types.MappingProxyType` (a read-only view of
   a dict) after validation. Sequences are `tuple`, never `list`.
2. `EvidenceStore` has a two-phase lifecycle. During generation it only accepts
   appends. `seal()` computes a SHA-256 fingerprint over the canonical
   serialization (§6.5). After sealing, any `add` raises
   `EvidenceStoreSealedError`. There are no update or delete methods at all.
3. Evaluation re-computes the fingerprint after an investigation and fails the
   run if it changed (tamper-evident).

Tests: attribute assignment raises; nested mapping assignment raises
`TypeError`; adding after seal raises; the fingerprint is stable across two
generations with the same seed.

### 6.4 Determinism (Req. 4)

- `random.Random(seed)` instance, passed explicitly. A `SimulatedClock(base_time)`
  advances only when the generator tells it to.
- **T5 static test:** AST scan of `simulation/` fails on module-level `random.*`
  calls (anything other than constructing `random.Random`), `datetime.now`,
  `datetime.utcnow`, `date.today`, `time.time`, `uuid.uuid4`, and `secrets`/`os.urandom`.
- **T6 reproducibility test:** same `(scenario, seed)` gives a byte-identical
  canonical serialization and the same fingerprint. A different seed gives
  different output. The test runs generation in **two subprocesses with
  different `PYTHONHASHSEED` values**. Python randomizes `str` hashing per
  process, so any accidental iteration over a `set` in the generator would change
  the output between runs. A single-process test would never catch that.

### 6.5 Canonical serialization (fingerprints)

The fingerprint is only meaningful if serialization is fully deterministic.
Rules:

| Aspect | Rule |
|---|---|
| Format | JSON, UTF-8, `sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`, `allow_nan=False` |
| Envelope | `{"schema_version": 1, "incident": {...}, "evidence": [...]}`. Bump the version on any model change. |
| Evidence order | sorted by `id`, **not** insertion order |
| Mappings | keys sorted (enum keys serialized by value) |
| Datetimes | UTC, ISO 8601, always 6-digit microseconds, `Z` suffix (e.g. `2026-01-01T10:00:00.000000Z`) |
| Floats | Python's shortest round-trip `repr`. NaN/±inf are already rejected by validation. `-0.0` is normalized to `0.0`. |
| Enums | serialized as their string value |
| `None` | emitted explicitly as `null`, never omitted, so adding an optional field changes the hash visibly |
| Hash | `sha256(canonical_bytes).hexdigest()` |

Tests: the fingerprint doesn't depend on insertion order; it's stable across
`PYTHONHASHSEED` values (T6); and it changes when any single evidence field changes.

**Negative zero (2026-12-04, M4 audit finding M2).** Evidence models keep `-0.0`
as given; for example, a `MetricSnapshot` value of `-0.0` passes the minimum-0
bound and compares equal to `0.0`. Normalising it to `0.0` is this section's
job, not the models'. The test that canonical serialization turns `-0.0` into
`0.0` is **deferred** until canonical serialization is implemented (sealed
`EvidenceStore` milestone).

---

## 7. Remaining Design Risks

| # | Risk | Proposed handling | Needs decision? |
|---|---|---|---|
| R1 | Redis fallback cascade could exhaust the DB pool. | **RESOLVED (Accepted):** per-scenario configurable ceiling (0.85 in the protected scenario), reject-don't-clamp, independent recording of the three quantities, test T7. Cascade deferred to a labelled future scenario (§3.5). | No |
| R2 | Rejected diagnosis: `FAILED` or `ABSTAINED`? | **RESOLVED (Accepted):** `FAILED / validation_rejected`. Proposal and rejections preserved in the trace. Rejection rate tracked separately (§5.8–5.9). | No |
| R3 | Isolation is architectural, not a security sandbox. Determined in-process code can still reach anything. | Acceptable. The LLM only sees tool outputs, and T1–T4 guard the code paths. Documented as a limitation. | No |
| R4 | The §5.4.1 rule requires dependency-health evidence to *exist*. Insufficient-evidence variants of the regression scenario deliberately omit it, so the expected outcome is `abstain`. | Scenario authoring rule: every `application_latency_regression` scenario with `expected_outcome=diagnose` must emit a dependency check per direct dependency. Enforced by a scenario-validation test. | No |
| R5 | A severe latency regression in payment-service causes `DependencyTimeoutError`s in order-service, so it looks like `payment_service_failure` from the caller's side. | The discriminator is payment-service's **own** error_rate and error types (low for a regression). Scenarios keep the regression below the caller timeout by default; harder variants go in the held-out set. | No |
| R6 | Propagation parameters (request shares, timeouts, thresholds) are invented numbers. | They live in scenario config with documented defaults. They aren't constants in code, and they're never presented as real-world measurements. | No |
| R7 | Not modelled: retry storms, circuit-breaker state machines, replicas, cyclic dependencies, concurrent incidents. | Documented MVP limitations. | No |
| R8 | `MappingProxyType` inside Pydantic needs a custom serializer and may complicate JSON round-trips. | Spike it first in the next milestone. Fallback: store as `tuple[tuple[key, value], ...]`. | No |
| R9 | Rules-engine circularity: the same author writes the templates and the rules. | Rules rely mainly on metrics, health checks and `error_type`; templates are varied; held-out scenarios are written after the rules. | No |
| R10 | The 6-hex opaque incident ID could be brute-forced against a known scenario list. | Irrelevant for an LLM that only sees tool output. Accepted. | No |
| R11 | **Reject-don't-clamp (§3.5)** means a badly tuned protected scenario fails to generate rather than producing data. | Intended: it surfaces bad configuration loudly. The error message reports the computed peak utilisation so the author can retune. | No, but noted for review |
| R12 | `db_connection_utilisation` duplicates information in `active / max`. | Kept deliberately (R1 requires independent recording), with a consistency check (1e-9 tolerance) so the two can't drift. | No |
| R13 | T9 canary test and the trace model can only fully run once the investigator exists. | Rules-engine version is in the rules milestone; the agent version (with a stubbed model, no Ollama needed) is in the investigator milestone. | No |
| R14 | Metric code diverged from §5.6 until ADR-013 step M4. **Mostly resolved by M4 (2026-12-04).** Remaining: TBD applicability, units and upper bounds (Q-M1, Q-M3) and "normal bounds" (Q-M7). The unused simulation registry, loader and JSON copies are still in the tree until M6. | Finish M5 (metadata) and M6 (retirement) before the sealed `EvidenceStore` and canonical serialization (§6.3, §6.5), so any rename or metadata change needs no `schema_version` bump. | Yes: ADR-013 Q-M1, Q-M3, Q-M7 |
