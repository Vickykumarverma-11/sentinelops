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

The latest verified test results, with dates, are in
`engineering/TEST_RESULTS.md`: 2201 tests passing at the M8.3 verification
(2026-12-12).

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
- `RootCause`, `InvestigationResult`, `InvestigationTrace`
- Sealed evidence store and canonical serialization / fingerprint
- Log and health-check specs for categories other than `redis_outage`; full
  `GroundTruth`, `SimulationOutput`
- Diagnostic tools, rules-based baseline and evidence validator
- LangGraph AI investigator
- Remediation, evaluation framework, API and UI

## Planned AI Investigator

Specified in `docs/architecture/AI_INVESTIGATOR.md` (ADR-012). Planned, not
implemented:

- One primary LangGraph investigator agent
- A locally hosted Ollama model, chosen after hardware benchmarking
- Six read-only diagnostic tools over simulated data
- Explicit state, conditional routing, bounded tool calls and iterations
- Structured diagnosis checked by a deterministic validator outside the LLM
- No access to hidden ground truth; evaluation compares results with it
