# SentinelOps AI Lab

## Project Vision

Build an AI-powered Autonomous Production Reliability
Engineer that investigates simulated production incidents.

## Primary Objective

Demonstrate practical Applied AI Engineering through
evidence-based investigation, controlled tool execution,
root-cause analysis and measurable evaluation.

## Core Capabilities

- Distributed microservices simulation
- Incident detection
- Deterministic diagnostic baseline
- LangGraph-based AI investigation
- Diagnostic tool calling
- Evidence validation
- Human-approved remediation
- Prompt injection protection
- AI evaluation framework
- Execution tracing

## Technology Stack

- Python 3.13
- FastAPI
- LangGraph
- Ollama
- SQLite
- Flutter Web
- Pydantic
- Pytest
- Git

## Budget

Strictly ₹0.

All development and execution must use free local
tools and open-source technologies.

## Development Strategy

Build the deterministic simulator and rules-based
baseline before introducing an LLM.

## Development Target

15-day MVP development target.

## Current Status

Phase 1 (architecture and domain contracts) is approved. See
`docs/architecture/DOMAIN_MODEL.md` v0.3 and ADR-001 to ADR-013. Implementation
is part-way through the ADR-013 migration:

- M1–M6 are implemented and committed.
- M7 (scenario fault parameters) is complete (2026-12-06), with test T7.3
  explicitly deferred under ADR-013 D31. Stages 2, 3 and 4 are implemented but
  not yet committed. Stage 4 awaits developer review.
- M8.1 (generic deterministic log evidence generator) is implemented
  (2026-12-07), not yet committed, and awaits developer review.
- M8.2 (redis outage log planning, observable evidence bundle and end-to-end
  run, ADR-014) is implemented (2026-12-12), not yet committed, and awaits
  developer review.
- M8.3 (health-check evidence for a full redis outage, ADR-015) is
  implemented (2026-12-12), not yet committed, and awaits developer review.
  It completes test T7.3.

- S1–S6.1 (`RootCause`, canonical serialisation, the sealed evidence store
  and its loader, `GroundTruth`, scenario metadata, evidence labelling and
  `SimulationOutput`, import-boundary tests) are committed (`76d79d5`).
- S7 (diagnostic tools), S8 (evidence validator and the rules-based
  investigator `rules-v1`), S9 (LangGraph AI investigator with a local
  Ollama model, `graph-v1`), S9.1 (evidence-grounded claim construction,
  `graph-v1.1`) and S9.2 (rules-guided AI investigation, `graph-v2`,
  ADR-016) are committed (`9f5a65c`, verified 2026-12-18 at the start of S10).
- S10 (first working product: FastAPI backend, SQLite persistence and the
  Flutter Web dashboard, ADR-017) is committed (`9d59cdf`).
- S10.1 (asynchronous runs with polling, partial traces, idempotent
  submission, shutdown and restart recovery, and a real-browser E2E,
  ADR-018) is implemented (2026-12-18), not committed, and awaits review. Local setup:
  `docs/LOCAL_DEVELOPMENT.md`.
- S11 (multi-fault deterministic simulation, ADR-019) is implemented
  (2026-12-19), not committed, and awaits review. All four root-cause
  categories are simulated, exported and diagnosed by `rules-v1`. The
  rules-guided AI with qwen2.5:3b had 0 of 12 diagnoses accepted (and 0
  wrong). See `docs/architecture/MULTI_FAULT_SIMULATION.md` §9.

The latest verified test results, with dates, are in
`engineering/TEST_RESULTS.md`. The M8.3 verification (2026-12-12) passed
2201 tests; later counts are recorded there per milestone.

**Why the AI investigator's role changed (S9.2, ADR-016).**
- In S9 and S9.1 the local 3B model explored the evidence and wrote its own
  diagnosis. On the redis scenario it never produced an accepted diagnosis.
  It misread healthy pre-outage records and made up IDs.
- In S9.2 the deterministic rules engine selects the evidence and proposes
  candidate root causes. The model reviews them: it agrees, disagrees or
  calls the evidence insufficient, points out contradictions, and may request
  a bounded number of extra observations.
- The model never names a root cause. Its claims are built from the stored
  records and judged by the unchanged validator.
- Results are in `engineering/AI_EXPERIMENTS.md`. They come from one
  scenario that was also used for tuning, so they are not a benchmark.

**Implemented and tested** (`backend/src/sentinelops/`):

- `Service`, `Dependency`, `ServiceTopology` (approved E1–E7 topology)
- `Incident` with UTC window validation and lifecycle transitions
- Identifier and datetime types; domain errors
- Evidence: shared `Evidence` base, `LogEvent`, `HealthCheckResult`,
  `MetricSnapshot` (`values: Mapping[MetricName, float]`)
- `MetricName` and the domain metric registry: units, validity bounds and
  applicability by service kind, all decided (ADR-013 D19–D21). This is the
  only metric contract: the old simulation metric definitions, registry and
  JSON loader were retired in M6
- Topology-aware validation of health checks and of metric snapshots
  (applicability, cache-dependency rule, missing and unexpected metrics)
- Scenario definitions, scenario registry and deterministic fixture loading
  (duplicate JSON keys rejected)
- Deterministic metric snapshot generation from a designed healthy baseline
  (`healthy-baseline-v3`) and generic metric effects
- Scenario configuration (ADR-013 D27, M7 Stage 2): strict optional
  overrides for edges, resources, fallback protection and fault timing, on top
  of the named `propagation-profile-v1`, and a resolver that records the fully
  resolved configuration
- Redis outage metric propagation (ADR-013 D26, G1–G7, M7 Stage 3):
  - Fallback load and added database queries per cache edge.
  - Little's-law connection count, using exact `Fraction` arithmetic.
  - Rejects a baseline that doesn't match the configuration, a pool at its
    limit, or a breached fallback ceiling.
  - Records the hidden `PropagationRecord`.
  - Comes with the protected fixture `redis-outage-protected-fallback-01`.
  - Covers metrics only, for `redis_outage` only.
- Protected-fallback acceptance test T7 (M7 Stage 4): T7.1, T7.2 and T7.4–T7.6,
  with record-versus-observation consistency and a narrow content-leakage check
  on the observable snapshots; T7.3 completed by M8.2 (no `PoolTimeoutError`
  logs) and M8.3 (database readiness never unhealthy)
- Generic deterministic log evidence generation (M8.1): `LogEventSpec` and
  `generate_log_events`. They turn observable log specs into `LogEvent`
  evidence with `LOG` IDs and a content-based order. The generator has no
  scenario or fault logic
- Redis outage log planning (M8.2, ADR-014): `log-profile-v1` (first 10
  occurrences individual, then periodic summaries with exact counts),
  deterministic trace IDs, recovery lines and background request summaries
  with aggregate request and error counts, all from observable inputs only
- End-to-end `run_cache_outage` (M8.2): returns a `SimulationRun` whose
  `observable` is a frozen `ObservableEvidence` bundle (metric snapshots and
  log events); the resolved configuration, propagation record and log profile
  stay on its hidden side, and the run cannot be serialised as a whole
- Health-check evidence (M8.3, ADR-015): a generic `generate_health_checks`
  and a redis outage planner. One round of 17 checks (liveness and readiness
  for all five services, a dependency check on every edge E1–E7) at every
  metric sampling time; during a full outage redis liveness and readiness and
  both callers' dependency checks on redis are `unhealthy`; database readiness
  is derived from observable connection utilisation. Response times and
  details are `None`. The run's bundle now includes the health checks
- Import-boundary test (T1) for the DOMAIN_MODEL §2.2 layer rules
- Schema leakage test (T2) for evidence and observable models
- `RootCause`, canonical evidence serialisation and fingerprint, the sealed
  evidence store and loader, `GroundTruth`, `SimulationOutput` (S1–S6.1)
- Six read-only diagnostic tools over the sealed store (S7)
- Evidence validator and the deterministic rules-based investigator
  `rules-v1` (S8)
- LangGraph AI investigator on a local Ollama model (S9–S9.2): exploratory
  baselines `graph-v1` (restated claims) and `graph-v1.1` (grounded claims),
  and the rules-guided default `graph-v2` (candidate bundles, model review,
  bounded evidence requests, grounded claims, the unchanged validator)
- T9 canary tests: hidden labels never reach the state, prompts, trace or
  record

**Not implemented yet:**

- Health checks for a partial cache outage (rejected; deferred by ADR-015),
  `degraded`/`unknown` statuses, health-check response times and caller
  health classification
- M8.2 audit follow-ups (ADR-015 consequences): mutation-scan gaps,
  `SimulationRun.__getstate__`, the leakage-label pin test, the API denylist
  for `propagation`/`resolver`
- Topology criticality validation (deferred by ADR-014); end-to-end trace
  correlation between caller and callee logs; a scenario override for the
  log profile's N (documented deviation from DOMAIN_MODEL §3.3)
- Extending the T5 static determinism scan to `propagation.py` and the rest of
  `simulation/` (follow-up; the metric-generation and M8.2 `log_specs`
  modules are covered)
- Fault parameters and propagation for categories other than `redis_outage`;
  latency effects during an outage (D31); the cascade scenario
- Healthy ranges for metrics (Q-M7, deferred to evidence validation)
- Log and health-check specs for categories other than `redis_outage`; a
  runnable simulator for any scenario other than the redis outage (the
  `database_connection_exhaustion` scenario has only its `scenario.json`)
- Rules and AI candidates for categories other than `redis_outage`
- A runnable scenario whose expected outcome is an abstention, so a correct
  abstention rate cannot be measured yet
- Remediation and a general evaluation framework (the API and dashboard
  exist since S10; an evaluation API does not, because there is no
  evaluation contract to serve)

## AI Investigator

Specified in `docs/architecture/AI_INVESTIGATOR.md` (ADR-012). It is
implemented as S9 to S9.2, not committed and pending review; ADR-016
describes the rules-guided default (`graph-v2`). The original plan:

- One primary LangGraph investigator agent
- A locally hosted Ollama model, chosen after hardware benchmarking
- Six read-only diagnostic tools over simulated data
- Explicit state, conditional routing, bounded tool calls and iterations
- Structured diagnosis checked by a deterministic validator outside the LLM
- No access to hidden ground truth; evaluation compares results with it

## Product (S10)

A locally runnable vertical slice (ADR-017):

- **Backend** (`backend/src/sentinelops/api`, FastAPI): health, incidents,
  incident detail, investigations (start, get, list) and their traces under
  `/api/v1`. The API loads exported sealed stores from
  `simulation/fixtures/incidents` and imports no simulation code.
- **Persistence**: one SQLite table of investigation runs, holding the domain
  `InvestigationResult` and `InvestigationTrace` as JSON. Records are
  re-validated against the domain invariants on every read.
- **Dashboard** (`frontend/`, Flutter Web): incident list, incident details
  with the evidence summary, investigator selection and launch, the result
  (diagnosed, abstained, failed or model unavailable) and the agent trace.
- **Scope**: one runnable incident (the redis outage). `rules-v1` diagnoses
  it. `graph-v2` with `qwen2.5:3b` abstained in the one live S10 run, as it
  did in S9.2.
