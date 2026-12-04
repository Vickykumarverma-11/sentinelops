# Daily Development Progress

## Day 1 — Foundation

### Completed

- Created SentinelOps repository.
- Initialized Git.
- Selected Python 3.13.18.
- Created isolated virtual environment using uv.
- Created initial repository directories.
- Initialized engineering journal.
- Added repository hygiene configuration.

### Pending

- Architecture design.
- Domain model design.
- Incident scenario definitions.
- Diagnostic tool contracts.
- Incident simulator implementation.
- Rules-based diagnostic baseline.

### Current Status

Foundation setup completed.

### Next Milestone

Design the simulated microservices architecture
and incident domain models.

## Day 1 (continued) — Domain Design Proposal

### Completed

- Inspected the repository: no code or dependencies yet; Python 3.13.18 in `.venv`.
- Drafted the domain model proposal: `docs/architecture/DOMAIN_MODEL.md`.
- Recorded ADR-001 to ADR-009 (status: Proposed) in `ARCHITECTURE_DECISIONS.md`.
- Created architecture, topology, class, lifecycle and simulator data-flow diagrams (Mermaid).

### Pending Developer Review

- Q1: Replace `api_latency_spike` (a symptom) with a mechanism-based category?
- Q2: Code layout under `backend/src/sentinelops/`?
- Q3: `HealthCheckResult` evidence type in Milestone 2?
- Q4: Accept the proposed 5-service topology?

### Next Milestone (after approval)

Project tooling (`pyproject.toml`, pytest, ruff) and implementation of the
domain models with unit tests.

## Day 1 (continued) — Domain Design v0.2

### Completed

- Applied review decisions Q1–Q3 and the mandatory requirements to the domain design.
- Specified the exact dependency edges and failure propagation (pending approval).
- Added ADR-010 (HealthCheckResult) and ADR-011 (InvestigationOutcome); revised ADR-001/003/004/005/006/007.

### Pending Developer Review

- Approve topology and propagation semantics (ADR-004).
- R1: cap Redis fallback load so the database stays below exhaustion?
- R2: treat a validator-rejected diagnosis as `FAILED / validation_rejected`?

## Day 1 (continued) — Domain Design v0.3 (architecture approved)

### Completed

- ADR-004 (topology E1–E7, propagation, fallback protection) accepted and documented.
- R1 (configurable per-scenario DB utilisation ceiling) and R2 (rejected diagnosis → FAILED / validation_rejected) documented.
- Added runtime GroundTruth isolation tests (T8–T10), the protected-fallback test (T7) and the canonical serialization spec to the design.

### Pending

- Final documentation review by developer, then the first commit of design docs.

### Next Milestone (after review)

Project tooling (`backend/pyproject.toml`, pytest, ruff), then domain models with
unit tests, starting with the MappingProxyType serialization test (risk R8).

## Day 1 (continued) — Incident Domain Model

### Completed

- Implemented `Incident` with UTC/window validation and the §5.3 lifecycle via `transition_to()`.
- Added `IncidentId`, `ServiceId`, `UtcDatetime` types and domain errors.
- Moved pydantic to runtime dependencies.
- 98 tests passing; Ruff lint and format clean.
- Added standalone TypeAdapter tests for IncidentId/ServiceId; found and fixed BUG-001 (bytes accepted).
- Final: 158 tests passing; Ruff lint and format clean.

### Pending

- Developer review, then commit.

## Day 1 (continued) — Service and Dependency Domain Models

### Completed

- Implemented immutable `Service` and `Dependency` Pydantic models.
- Added `ServiceKind`, `DependencyKind`, and `Criticality` enums.
- Implemented immutable `ServiceTopology` with service and dependency validation.
- Added duplicate ID/edge, unknown endpoint, dependency target-kind, and cycle validation.
- Implemented `dependencies_of()`, `dependents_of()`, and `transitive_dependents()`.
- Added tests for direct and indirect dependency traversal and the approved E1–E7 topology.
- Full backend suite: 200 tests passed.
- Ruff lint and format checks passed.

### Next Milestone

Review and commit the Service, Dependency, and ServiceTopology domain implementation.

## Day 1 (continued) — LogEvent Evidence Model

### Completed

- Implemented `LogEvent` with deeply immutable `attributes` (MappingProxyType + serializer).
- Added `LogLevel` enum.
- Found and fixed BUG-002 (Decimal accepted as float attribute).
- 435 tests passing; Ruff lint and format clean.

### Pending

- Developer review, then commit.

## Day 2 (2026-11-28) — Evidence Domain Models Milestone Cleanup

### Completed

- Inspected the uncommitted Evidence milestone against DOMAIN_MODEL.md §5.5, §5.7 and §6.3.
- Confirmed the shared `Evidence` base now checks the ID type segment
  (`EVIDENCE_TYPE` ClassVar: `LOG`, `HC`) as well as incident ownership.
- Confirmed the topology fixture uses the approved `redis-cache` service ID.
  Renamed `test_transitive_dependents_of_redis` → `test_transitive_dependents_of_redis_cache`.
- Documented `HealthCheckResult`, topology-aware health-check validation,
  serialization round trips, MappingProxyType limitations and the
  `model_copy(update=...)` no-mutation policy in `IMPLEMENTATION_LOG.md`.
- Corrected the outdated `LogEvent` type-check explanation in `IMPLEMENTATION_LOG.md`.
- Logged BUG-003 (Open): `HealthCheckResult.response_time_ms` accepts `inf`,
  strings and bools; `detail` accepts bytes.
- 437 tests passing; Ruff lint passed; 28 files already formatted.
- No production code changed.

### Pending

- Developer decision on BUG-003 and on strictness for `Service.display_name` / `Incident.title`.
- Developer review, then commit of the Evidence milestone.

### Next Milestone

`MetricSnapshot` evidence model (§5.6), then the sealed `EvidenceStore` (§6.3).

## Day 2 (continued) — BUG-003 Fix

### Completed

- Fixed BUG-003: `HealthCheckResult.response_time_ms` is now strict and finite
  (NaN, ±inf, str, bool rejected; ≥ 0 kept). `detail` is now strict str (bytes rejected).
- 36 regression tests added. Before the fix: 12 failed. After: all pass.
- 473 tests passing; Ruff lint passed; 28 files already formatted; `git diff --check` clean.

### Pending

- Decision: reject finite `Decimal` for `response_time_ms` (BUG-002-style check)?
- Remaining open items from the cleanup entry; developer review, then commit.

## Day 2 (continued) — BUG-003 Refinement

### Completed

- `HealthCheckResult.response_time_ms` now rejects `Decimal` (finite and non-finite).
  int/float are still accepted and stored as float.
- 6 regression tests added (3 failed before the fix).
- 479 tests passing; Ruff lint passed; 28 files already formatted; `git diff --check` clean.

## Day 2 (continued) — Strict Text Validation Policy

### Completed

- `Service.display_name` and `Incident.title` are now strict `str`; bytes and bytearray are rejected. Bounds are unchanged.
- Verified that `HealthCheckResult.detail`, `LogEvent.message` and `LogEvent.error_type` were already strict; no production change.
- 36 regression tests added (4 failed before the fix).
- 515 tests passing; Ruff lint passed; 28 files already formatted; `git diff --check` clean.

### Pending

- Remaining open items: `ValueError` vs `DomainError` in `validate_health_check_topology`; no enforcement test for the no-`model_copy(update=...)` policy; outdated `DOMAIN_MODEL.md` header.
- Developer review, then commit.

## Day 2 (continued) — Domain Error Consistency

### Completed

- `validate_health_check_topology()` now raises `DomainError` subclasses
  (`UnknownHealthCheckServiceError`, `InvalidDependencyCheckCallerError`,
  `UnknownDependencyEdgeError`, base `HealthCheckTopologyError`) instead of `ValueError`.
  Conditions and messages unchanged.
- 18 tests added; 4 existing tests updated to expect the specific types.
- 533 tests passing; Ruff lint passed; 28 files already formatted; `git diff --check` clean.

### Pending

- Remaining open items: no enforcement test for the no-`model_copy(update=...)` policy; outdated `DOMAIN_MODEL.md` header.
- Developer review, then commit.

## Day 2 (continued) — Evidence Mutation Safety Review

### Completed

- Repository search: no production code uses `model_copy`, `model_construct`,
  `object.__setattr__` or other validation-bypassing operations.
  `Incident.transition_to()` uses a validated path.
- Confirmed frozen behaviour, deep immutability of `LogEvent.attributes`, ID
  ownership/type validation and JSON/Python round trips for both evidence types.
- Confirmed MappingProxyType limits (`LogEvent`: no hash/pickle/deepcopy). Not needed by the current architecture.
- Added `tests/test_evidence_mutation_safety.py` (21 tests): static no-bypass
  scan of production code, JSON-path identity enforcement, deep immutability.
- No production code changed. 554 tests passing; Ruff lint passed; 29 files already formatted; `git diff --check` clean.

### Pending

- At the investigator milestone: verify LangGraph state handling with `LogEvent`, or carry evidence IDs/JSON only.
- Outdated `DOMAIN_MODEL.md` header. Developer review, then commit.

## 2026-12-02 — Phase 1 Documentation Cleanup

### Completed

- Verified implementation status against code: core domain models, evidence
  models and health-check topology validation are implemented (554 tests);
  simulator, evidence store, diagnostics, investigator, remediation, evaluation
  and API are not.
- Corrected the outdated "Nothing here is implemented yet" header in
  `DOMAIN_MODEL.md` and added an implementation status table (§0).
- Documented the planned LangGraph AI investigator in
  `docs/architecture/AI_INVESTIGATOR.md` and recorded ADR-012.
- Added current status and planned investigator sections to `PROJECT_OVERVIEW.md`.
- No production code or tests changed. 554 tests passing; Ruff lint passed;
  29 files already formatted; `git diff --check` clean.

### Pending

- Developer review of `AI_INVESTIGATOR.md` and ADR-012, including open
  questions Q1–Q8 (retry after rejection, abstain after rejection, step-limit
  behaviour, tool-error policy, tool schemas, numeric limits, error-pattern
  scope, checkpointing).
- Commit after review.

### Next Milestone

`MetricSnapshot` evidence model (§5.6), then the sealed `EvidenceStore` (§6.3).

## 2026-12-03 — Investigator Workflow Defaults

### Completed

- Recorded the developer's MVP workflow defaults in `AI_INVESTIGATOR.md` §3.3:
  rejection, tool exceptions and step limits are terminal; invalid tool
  requests count against budgets; only an unparseable diagnosis gets a bounded
  formatting retry.
- Closed open questions Q1–Q4; Q5–Q8 remain open (tool schemas, numeric limits,
  `analyse_error_patterns()` scope, checkpoint persistence).
- ADR-012 status split: direction Accepted, workflow defaults Accepted,
  detailed design Proposed, implementation not started.
- No production code or tests changed. 554 tests passing; Ruff lint passed;
  29 files already formatted; `git diff --check` clean.

### Pending

- Developer review, then commit of the Phase 1 documentation changes.

## 2026-12-03 — Scenario Fixture Loading

### Completed
- Implemented FaultCategory with four supported incident categories.
- Implemented immutable ScenarioDefinition with strict validation.
- Implemented ScenarioRegistry with duplicate detection, deterministic ordering and sealing.
- Added JSON scenario fixture for database connection exhaustion.
- Implemented recursive, deterministic scenario fixture discovery.
- Added atomic batch registration through register_many().
- Added failure handling for malformed fixtures, invalid metadata, duplicate IDs and sealed registries.

### Verification
- Full test suite: 601 passed.
- Ruff lint: passed.
- Ruff formatting: passed.
- Git diff check: passed.

### Next
Implement deterministic simulation generation using scenario seeds.

## 2026-12-04 — Deterministic Simulation Metric Generation

### Completed

- `simulation/metrics/baseline.py`: immutable `HealthyBaseline` with the approved
  synthetic healthy values (`healthy-baseline-v1`), validated against `MetricRegistry`.
- `simulation/metrics/effects.py`: generic `MetricEffect` (fixed value over
  `[start_at, end_at)`), overlap rejection, separate application step. No
  category-specific values.
- `simulation/metrics/generator.py`: deterministic `MetricSnapshot` generation.
  - 5-minute default interval, grid-only timestamps.
  - Sorted services, one MET counter per incident.
  - The 9,999 ID limit is checked before generation.
  - Every snapshot is validated against the registry.
- Cache service ID corrected from `redis` to `redis-cache` in both
  `metric_definitions.json` copies and 2 registry test lines.
- `ruff format` on 4 previously unformatted files.
- 163 new tests. 851 passed; Ruff lint and format clean; `git diff --check` clean.

### Pending (separate decisions)

- Move `MetricSnapshot` out of `simulation/` (T1 / §2.2 conflict).
- Reconcile metric names and schema with DOMAIN_MODEL §5.6 / ADR-008.
- Choose the canonical `metric_definitions.json` copy.
- Scenario-specific fault parameters and onset (next milestone).
- Developer review, then commit.

## 2026-12-04 — M0: ADR-013 Metric Contract Reconciliation

### Completed

- ADR-013 recorded: D1–D9 Accepted (domain registry, float `values` with
  `MetricName` keys, extra metrics removed, fallback metric on application services
  with a cache dependency, snapshot consistency rules, applicability by kind,
  CPU/memory deferred, top-level `simulation/` as canonical data).
- DOMAIN_MODEL §0, §3.5, §5.6 and §7 (R14) updated. Documentation only.

### Pending

- Q-M1 to Q-M8 (applicability TBDs, completeness, units and bounds, int input,
  `payment_failure_rate`, connection-count rules, "normal bounds", new baseline values).
- Developer approval to start M1 (T1 import-boundary test).

## 2026-12-04 — M1: T1 Import-Boundary Test

### Completed

- `tests/test_import_boundaries.py`: AST analyser plus the T1 test, enforcing the
  DOMAIN_MODEL §2.2 allow-lists (relative imports resolved; unclassified modules fail).
- Production code: 0 violations. 934 passed; Ruff lint and format clean; `git diff --check` clean.

### Pending

- The api evaluation-endpoint exemption for `simulation.ground_truth` is undefined (no API yet).
- Decision needed later: investigation → diagnostics import (AI_INVESTIGATOR §2 vs §2.2).
- Developer approval to start M2.

## 2026-12-04 — M2: MetricSnapshot Moved to Domain

### Completed

- `MetricSnapshot` (with `MetricValues`, `validate_metric_values`) moved
  unchanged to `domain/metric_snapshot.py`. No re-export. 6 imports updated.
- Evidence identity and deep-immutability tests extend to MET (+13 tests).
- Behaviour fingerprint identical before and after. 947 passed. T1: 0 violations.
  Ruff and diff check clean.

### Pending

- Unresolved: investigation → diagnostics import (AI_INVESTIGATOR §2 vs §2.2/T1).
- DOMAIN_MODEL §0 still names the old path (doc edit not in M2 scope).
- Developer approval to start M3.

## 2026-12-04 — M3: Domain MetricName and Registry

### Completed

- `domain/metric_name.py` (12 approved names) and `domain/metric_registry.py`
  (`MetricSpec`, `MetricBounds`, `Applicability`, `MetricSpecRegistry`,
  `METRIC_REGISTRY`).
- TBD kept explicit: `unit=None`, `bounds=None`, `Applicability.TBD`.
- 87 new tests; 4 metadata mutations all caught. 1034 passed; T1 0 violations;
  Ruff and diff check clean. Snapshot/generator fingerprint unchanged.

### Pending

- Before M4: Q-M2, Q-M3, Q-M4, Q-M6, Q-M8 (completeness, units/bounds, int
  input, connection counts, new baseline values). Before M5: Q-M1.
- Still open: investigation → diagnostics import; DOMAIN_MODEL §0 old path.
- Developer approval to start M4.

## 2026-12-04 — M4: Metric Validation and Registry Integration

### Completed

- Recorded the approved decisions in ADR-013 (D10–D18, Q-M7 direction) and
  DOMAIN_MODEL §5.6, including `healthy-baseline-v2`, before implementation.
- `MetricSnapshot.values: Mapping[MetricName, float]`:
  - non-empty, finite, int stored as float;
  - bool, str and Decimal rejected;
  - registry bounds (minimum 0 for all 12 metrics), whole-number connection
    counts, and the D6 consistency rules.
- New topology-aware validation in `evidence/validation.py`: applicability by
  kind, the D5 cache-dependency rule, missing and unexpected metrics.
- Generator and baseline migrated to the domain contract. `redis-cache` gets no
  snapshots (D16). Removed the simulation registry's `validate_snapshot`.
- Tests written first (137 failed before). Mutation checks: all 8 were caught.
- 1205 passed; T1 has 0 violations; Ruff and format clean; `git diff --check` clean.
- Generator output changed as intended: 100 snapshots instead of 125; the new
  fingerprint is recorded in TEST_RESULTS.

### Pending

- Developer review of M4, then commit (not committed or pushed).
- M5 proposal (TBD applicability, units, upper bounds, healthy ranges, T2) for review.
- Still open: investigation → diagnostics import decision; PROJECT_OVERVIEW status is out of date.

### Next Milestone

M5, after the developer approves the proposal.

## 2026-12-04 — M4 Audit Fixes

### Completed

- Independent read-only audit of M4: no critical findings.
- Approved fixes applied:
  - M1: huge-int effect value now raises a `ValidationError`;
  - L5: type guards in the metric validator;
  - L6: baseline rejects unknown service IDs again;
  - L4: generator docstring corrected;
  - L2 and L3: stale comments and docs;
  - L1: "uncommitted" wording removed;
  - L8: baseline test derives its expected set from the topology.
- M2: by decision, the model keeps `-0.0`. The canonical-serialization test is
  deferred and recorded in DOMAIN_MODEL §6.5.
- PROJECT_OVERVIEW status brought up to date.
- Tests first (12 failed before the fixes). 1226 passed; T1 has 0 violations;
  generator fingerprint unchanged; Ruff, format and diff check clean.

### Pending

- Developer review, then the M4 commit (not committed or pushed).
- M5 proposal review.
- Deferred: duplicated numeric validation; simulation `MetricRegistry.validate()` (M6); `-0.0` serialization test.

## 2026-12-05 — M5: Final Metric Semantics and T2

### Completed

- **D15 reconciliation.** The v2 query rate 163.2 was shown to be inconsistent.
  The developer approved the cache-path read rule (D22), which gives 248.88 queries/s.
- **D19–D25** recorded in ADR-013 and DOMAIN_MODEL, reviewed, and six wording
  corrections applied.
- **Stage 1, registry:**
  - units for all 12 metrics;
  - maximum 1 for `error_rate` and `cache_hit_ratio`;
  - all "not applicable" cells.
- **Stage 2:**
  - the seven new applicable cells, with the cache-dependency rule for the two
    cache metrics;
  - `healthy-baseline-v3`;
  - completeness tests per service;
  - `redis-cache` still has no snapshot.
- **T2 schema leakage test:** 91 tests, including leaky-model self-tests,
  negative controls and a mutation check.
- **Results:**
  - Tests first at each stage.
  - 1372 passed; T1 has 0 violations; Ruff and format clean.
  - New fingerprint `6d1b1f26…`, stable across hash seeds, 100 snapshots.

### Pending

- Developer review, then the M5 commit (not committed or pushed).
- Deferred:
  - Q-M7 healthy ranges;
  - content leakage tests T3 and T9;
  - adding tool output models to T2 when the tools exist;
  - the query-to-connection relationship (M7);
  - M6 retirement.

### Next Milestone

M6 (retire the simulation metric registry, loader and JSON), after the
developer approves.

## 2026-12-05 — M6: Legacy Metric Definitions Retired

### Completed

- **Inventory:** no production caller of the legacy `MetricDefinition`,
  `MetricRegistry` or JSON loader; every responsibility is mapped to the domain
  contract or dropped by decision.
- **Guard tests:** 16 retirement guard tests added first (14 failed before the
  deletion).
- **Deleted:** 9 files: 3 modules, both `metric_definitions.json` copies, the
  package `scenario.json` and 3 legacy test files (66 tests).
- **Results:**
  - 1322 passed (1372 − 66 + 16).
  - Ruff and format clean (56 files).
  - T1 plus hash-seed test: 84 passed.
  - 100 snapshots; fingerprint `6d1b1f26…` unchanged.
- **Documentation:** ADR-013, DOMAIN_MODEL and PROJECT_OVERVIEW status lines updated.

### Pending

- Developer review, then the M6 commit (not committed or pushed).
- Deferred: Q-M7 healthy ranges; content leakage tests T3 and T9; tool output
  models in T2; the query-to-connection relationship (M7).

### Next Milestone

M7 (scenario fault parameters), after the developer approves.
