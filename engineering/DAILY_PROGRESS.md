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

## 2026-12-05 — M7 Stage 2: Scenario Configuration Schema and Resolver

### Completed

- **Decisions:** M7 Stage 1 inspection approved; decisions recorded as ADR-013 D26–D31.
- **Schema:** strict scenario configuration (edge overrides by E1–E7,
  resources, per-scenario fallback protection, redis outage fault timing).
  Every field is optional on `ScenarioDefinition`.
- **Profile:** `propagation-profile-v1` (DOMAIN_MODEL §3.2 defaults plus pool size 100).
- **Resolver:** `ResolvedScenarioConfig` and a deterministic resolver; nothing
  is clamped.

- **Tests:** 151 new; mutation check (9 broken versions, all caught).
- **Results:** 1473 passed; Ruff clean; fingerprint unchanged; the
  database-exhaustion fixture is unchanged.

### Pending

- Developer review of Stage 2 (not committed or pushed).
- **Stage 3:**
  - Little's-law propagation;
  - redis outage effects;
  - the protected fixture;
  - the check that the profile matches the baseline.
- **Stage 4:** T7.1, T7.2, T7.4–T7.6.
- **Deferred:** T7.3, latency effects, full `GroundTruth`.

### Next Milestone
Stage 3: Little's-law propagation and Redis outage effects.
M7 Stage 3, after review.

## 2026-12-05 — M7 Stage 2 Review Corrections

### Completed

- **Duplicate keys:** the scenario loader rejects duplicate JSON keys at any
  depth, naming the file, key and JSON path. Registration stays all-or-nothing.
- **Direct construction:** `ResolvedScenarioConfig` built directly now checks
  the profile name, the exact E1–E7 set with approved caller, callee and kind,
  and the 6-hour window. The single edge definition is
  `APPROVED_EDGE_ENDPOINTS`, and the profile is built from it.
- **Tests:** 52 new (12 loader, 40 config); mutation check with each correction reverted.
- **Results:** 1525 passed; Ruff clean; fingerprint unchanged.

### Pending

- Developer review of the corrections (not committed or pushed).
- M7 Stage 3 after approval.

## 2026-12-05 — M7 Stage 3: Redis Outage Propagation

### Completed

- **Decisions:** G1–G7 approved with clarifications; recorded in ADR-013.
- **`simulation/propagation.py`:** fallback and added load per cache edge,
  observed hit ratio, Little's-law connections, exact `Fraction` arithmetic,
  open-ended effects for a fault to the window end. Rejects a missing fault, a
  baseline that doesn't match, a pool at or over its limit, and a breached ceiling.
- **Fixture:** `redis-outage-protected-fallback-01` (D29). The loader test now
  expects two scenarios.
- **Full outage:** +91.92 queries/s (340.8), 48 active connections, utilisation 0.48.
- **Tests:** 60 new; 15 mutations all caught.
- **Results:** 1585 passed; Ruff clean; healthy fingerprint unchanged; redis
  run fingerprint recorded.

### Pending

- Independent review of Stage 3 (not committed or pushed).
- **Stage 4:** T7.1, T7.2, T7.4–T7.6.
- **Deferred:** T7.3, latency effects, full `GroundTruth`.
- `PROJECT_OVERVIEW.md` and DOMAIN_MODEL §0 status are still out of date.

## 2026-12-06 — M7 Stage 3 Close-out Audit and Documentation Sync

### Completed

- **Read-only close-out audit** of M7 Stages 2 and 3, with no files modified:
  - G1–G7 match `simulation/propagation.py`.
  - The healthy baseline enforces whole-number connection counts, active ≤ max,
    and utilisation = active / max within 1e-9.
  - Both fixtures are as approved; the database-exhaustion fixture is
    identical to HEAD.
  - 1585 tests pass, and the healthy, redis and propagation fingerprints
    reproduce.
- **Documentation synchronised** (docs only, no source, tests or fixtures changed):
  - **ADR-013:** M7 migration row and D26 status updated; the missing "cache
    edge without database edge is rejected" constraint recorded.
  - **DOMAIN_MODEL:** header, amendment table, §0 status rows (simulator split
    into verified rows; T5/T6 marked partial; T7 not started), the D26 note in
    §3.2, and the "illustrative versus implemented" note in §3.2.1.
  - **PROJECT_OVERVIEW:** M7 status and 1585 tests.
  - **INTERVIEW_NOTES:** Stage 3 section.

### Pending

- Developer review, then the M7 Stage 2–3 commit. Nothing is staged or committed.
  `main` is 3 commits ahead of `origin/main` (M4–M6 not pushed).
- **Stage 4:** T7.1, T7.2, T7.4–T7.6.
- **Deferred:** T7.3, latency effects, logs, health checks, full `GroundTruth`,
  `SimulationOutput`, the cascade.
- **Still open:** the investigation → diagnostics import decision.

### Next Milestone

M7 Stage 4 (T7), after the developer approves.

## 2026-12-06 — M7 Stage 4: T7 Acceptance Tests (M7 complete)

### Completed

- **Plan:** the Stage 4 plan was approved with decisions 1–8 (test-only, derived
  incident ID, pre-fault definition, narrow leakage check, record-versus-observation
  consistency, no T5 expansion, M7 complete with T7.3 deferred, new test file).
- **Tests:** `tests/test_protected_fallback_t7.py`, 20 tests: T7.1, T7.2,
  T7.4–T7.6, consistency, determinism, leakage and fixture regression. They run
  on the real fixture through the loader, resolver, propagation and generator.
- **Mutation check:** 18 mutants in mirrored scratch copies, each with an
  import sanity check. The six required mutants were all caught. Each new test
  is tied to the mutants it catches, except the incident-ID wiring check and
  the label scan (self-test only).
- **Results:**
  - 1605 passed (1585 + 20);
  - Ruff clean, 63 files formatted;
  - healthy, redis and propagation fingerprints unchanged;
  - the database-exhaustion fixture is identical to HEAD;
  - exactly two fixtures.
- **Status:** **M7 complete**, with T7.3 deferred under D31. No production code changed.

### Pending

- Developer review, then the M7 Stages 2–4 commit. Nothing is staged.
- **Follow-up outside M7:** extend the T5 static scan to `propagation.py` and the
  rest of `simulation/`.
- **Deferred:** T7.3 (with logs and health checks), latency effects, full
  `GroundTruth`, `SimulationOutput`, the cascade, Q-M7.
- **Still open:** the investigation → diagnostics import decision.

## 2026-12-06 — M7 Stage 4 Review Corrections

### Completed

- **Tests** (`tests/test_protected_fallback_t7.py`, still 20 tests):
  - the leakage scan is a shared helper, and its self-test now calls it and
    pins the label list (F1);
  - the ceiling-value check has explicit preconditions and a clearer docstring
    (F2);
  - the full-pool test sizes the pool from observed snapshots (F4);
  - the equal-peak test checks every utilisation sample against the ceiling (F5).
- **Journals:** harness wording (D1), self-test wording (D2), stale Stage 3
  interview note (D3).
- **Mutation check:** 11 mutants plus the unmutated copy, all as expected (see
  TEST_RESULTS).
- **Results:** 1605 passed; Ruff clean; no production or fixture change;
  nothing staged.

### Pending

- Developer review, then the M7 Stages 2–4 commit.
- Unchanged follow-ups and deferrals as in the Stage 4 entry.

## 2026-12-07 — M8.1: Deterministic Log Evidence Generator

### Completed

- **Code:** new package `simulation/logs/` with `generator.py`:
  - `LogEventSpec`, a frozen, extra-forbidding spec for one observable log line;
  - `generate_log_events(...)`, which returns a tuple of `LogEvent` evidence.
- **Reuse:** the spec's `message`, `error_type`, `trace_id` and `attributes`
  types are taken from `LogEvent.model_fields`, so no domain rule is restated.
  The six-hour limit comes from `domain.incident.MAX_INCIDENT_WINDOW`, and the
  9,999 ID limit from `domain.identifiers`. The initial M8.1 change modified
  no domain module (see the follow-up below).
- **IDs:** `{incident_id}-LOG-0001` upwards, the same convention as MET.
- **Determinism:** output is sorted by spec content, so every permutation of
  the same specs gives identical events and IDs. Attribute keys are emitted in
  sorted order (DOMAIN_MODEL §6.5). Duplicates are kept, each with its own ID.
- **Tests:** `tests/test_log_generator.py`, 104 tests (including a regression
  check that the log generator does not import `sentinelops.simulation.metrics`).
- **Results:** 1709 passed (1605 + 104); Ruff clean, 66 files formatted.
- **Follow-up (same day, after review):**
  - `MAX_EVIDENCE_SEQUENCE` (9,999) moved from `simulation/metrics/generator.py`
    to `domain/identifiers.py`. Both generators and both generator test files
    now import it from there. The value and behaviour are unchanged.
  - The log generator's forbidden-import test now includes
    `sentinelops.simulation.metrics`, so the log generator cannot depend on the
    metrics package again (+1 test).
  - Files changed by the follow-up: `domain/identifiers.py`,
    `simulation/metrics/generator.py`, `simulation/logs/generator.py`,
    `tests/test_metric_generator.py`, `tests/test_log_generator.py`.
  - Final result: 1709 passed. The suite showed 1708 after the move and before
    the regression test.

### Pending

- Developer review. Nothing is staged or committed.
- **Not part of M8.1:** scenario-specific log specs (e.g. `CacheUnavailableError`
  for redis), wiring into a simulation run, health-check generation, T7.3,
  full `GroundTruth`, `SimulationOutput`.

## 2026-12-12 — M8.2: Redis Outage Log Planning and End-to-End Run

### Completed

- **Log planning** (`simulation/log_specs/`): a named profile
  `log-profile-v1` (first 10 occurrences individual, 300 s summaries), exact
  occurrence accounting, deterministic trace IDs and
  `plan_cache_outage_logs`, which uses observable inputs only (metric effects,
  healthy baseline, topology).
- **Background summaries** carry aggregate request and error counts derived
  from the healthy baseline; there are no individual background error events
  and no invented error types, messages or trace IDs.
- **Reject, never clamp:** request-rate and error-rate effects, duplicate or
  mismatched fallback/cache-error effects, rates above 1,000,000/s and runs
  over the 9,999 LOG ID budget are rejected.
- **Observable/hidden boundary:** `ObservableEvidence` (`evidence/bundle.py`,
  frozen, domain types only) and `SimulationRun` (`simulation/run.py`, a
  genuinely immutable `__slots__` class that Pydantic, `json`, pickle and copy
  refuse). `api` may no longer import `simulation.run` (T1).
- **`run_cache_outage`** chains the existing stages; the fixture run gives 128
  LOG events and metric snapshots identical to a direct generator call.
- **Documented deviation:** N is a log profile parameter, not a scenario
  parameter (DOMAIN_MODEL §3.3 note, ADR-014).
- **Tests:** six new files (333 tests) plus 13 new T1/T2 cases; the log half of
  T7.3 is now tested.
- **Results:** 2055 passed; Ruff clean, 80 files formatted; `git diff --check`
  clean; all three recorded fingerprints unchanged.

### Pending

- Developer review. Nothing is staged or committed.
- **Not part of M8.2:** health-check generation (the readiness half of T7.3),
  topology criticality validation, end-to-end trace correlation (no
  caller/callee log pair exists in the redis outage), a scenario override for
  N, other fault categories, the sealed evidence store, `GroundTruth` and
  `SimulationOutput`.

## 2026-12-12 — M8.3: Health-Check Evidence for the Redis Outage

### Completed

- **Generic generator** (`simulation/health/generator.py`): `HealthCheckSpec`
  reuses `HealthCheckResult`'s field types and validator;
  `generate_health_checks` rejects duplicates, checks the window, budget and
  topology (`validate_health_check_topology`) and assigns `HC-0001`… in a
  content-based order.
- **Redis planner** (`simulation/health_specs/planner.py`): observable inputs
  only; one round of 17 checks at every metric sampling time (300 s, window end
  included). Full outage: redis liveness and readiness and both callers'
  redis dependency checks `unhealthy`; everything else `healthy`; database
  readiness derived from observable utilisation. Response times and details
  are `None`.
- **Domain decisions approved:** `service_id` means the observed service for
  liveness/readiness (DOMAIN_MODEL §5.7 clarified); partial-outage health is
  rejected and deferred.
- **Bundle and run:** `ObservableEvidence.health_checks` (required);
  `run_cache_outage` includes 425 health checks and rejects partial outages.
- **T7.3 complete:** database readiness `healthy` at all 25 sampling times.
- **Preserved:** metrics, the 128 log events, the three fingerprints and the
  M8.2 bundle digest (with `health_checks` excluded).
- **Results:** 2201 passed (+146); Ruff clean, 87 files formatted;
  `git diff --check` clean.

### Pending

- Developer review. Nothing is staged or committed.
- **Not part of M8.3:** partial-outage health, `degraded`/`unknown`
  generation, response times, caller health classification, other categories,
  `GroundTruth`, `SimulationOutput`, the sealed store, and the M8.2 audit
  follow-ups listed in ADR-015.

## 2026-12-12 — M8.3 Audit Corrections

### Completed

- **Zero baseline hit ratio rejected:** a partial outage with a baseline cache
  hit ratio of 0 can no longer pass as a full outage (audit finding 1).
- **Formula documented correctly:** full-outage detection needs a non-zero
  baseline hit ratio; G2 is cited in ADR-013.
- **Exhausted database rejected** in the redis planner; the exhaustion rule is
  the separately tested `database_readiness` function, still used at every
  sampling time.
- **ADR-004** gained a dated M8.3 clarification for T7.3.
- **Results:** 2220 passed; Ruff clean (87 files); `git diff --check` clean;
  fixture output and all six fingerprints unchanged under three hash seeds.

### Pending

- Independent review and formal approval of M8.3. Nothing is staged or
  committed.

## 2026-12-12 — S1: RootCause Domain Model

### Completed

- `domain/root_cause.py`: `RootCauseCategory` (same values as `FaultCategory`),
  strict frozen `RootCause`, and `validate_root_cause_component` implementing
  the §5.4 compatibility table, with domain errors.
- 75 new tests; full suite 2295 passed; Ruff clean.

### Pending

- S2–S9 of the simulation-output milestone (not started).
- DOMAIN_MODEL §0 status row for `RootCause` (documentation stage).
- Nothing is staged or committed.

## 2026-12-12 — S2: Canonical Evidence Serialization

### Completed

- `evidence/canonical.py`: `canonical_bytes` and `fingerprint` (§6.5), strict
  type allow-list, `-0.0` normalisation, fixed-format UTC datetimes.
- Confirmed every fixture evidence item serialises from its Python dump
  (risk R8 needs no fallback).
- 103 new tests; full suite 2398 passed; Ruff clean; six fingerprints unchanged.

### Pending

- Evidence store, envelope and fixture (later stages), DOMAIN_MODEL §0 rows.
- Nothing is staged or committed.

## 2026-12-12 — S3: EvidenceStore and SealedEvidenceStore

### Completed

- `evidence/store.py`: append-only `EvidenceStore` builder, `seal()` to an
  immutable `SealedEvidenceStore` with the §6.5 envelope, canonical bytes and
  SHA-256 fingerprint, and `verify()` that re-encodes live objects.
- Log-event topology validation in `evidence/validation.py`.
- 98 new tests; full suite 2496 passed; Ruff clean; six fingerprints unchanged.

### Pending

- Loader (`load_sealed_store`), fixture file, `GroundTruth`, `SimulationOutput`,
  scenario incident fields, isolation tests, DOMAIN_MODEL §0 rows.
- Nothing is staged or committed.

## 2026-12-12 — S4: load_sealed_store

### Completed

- `evidence/loader.py`: strict `load_sealed_store(data, *, topology)`, rebuilding
  through the `EvidenceStore` builder and requiring byte-exact canonical input.
- Fresh-process check: loading imports no `simulation` or `evaluation` module.
- 126 new tests; full suite 2622 passed; Ruff clean; six fingerprints unchanged.

### Pending

- `GroundTruth`, labelling, `SimulationOutput`, scenario incident fields,
  remaining isolation tests, DOMAIN_MODEL §0 rows.
- Open point: consistent tampering is only detectable against a trusted
  reference fingerprint (planned `GroundTruth.store_fingerprint`).
- Nothing is staged or committed.

## 2026-12-12 — S5: GroundTruth Model

### Completed

- `GroundTruth` (hidden, frozen, read-only role mappings), `ComponentRole`,
  `EvidenceRole`, `ExpectedOutcome`, and `validate_ground_truth` binding it to a
  sealed store (trusted fingerprint) and topology.
- Label values pinned to the T2 contract; only simulation modules import
  `ground_truth`.
- 67 new tests; full suite 2689 passed; Ruff clean; six fingerprints unchanged.

### Pending

- Labelling (Decisions 1–2 for the full fixture), `SimulationOutput`, scenario
  fields, other-category propagation records, DOMAIN_MODEL §0 rows.
- Nothing is staged or committed.

## 2026-12-12 — S5.1: Approved Scenario Metadata

### Completed

- Required `incident_title`, `detected_at`, `expected_outcome` on
  `ScenarioDefinition`, with the approved values in both scenario files.
- UTC/window/fault-start rules, strict outcome, deterministic title-leakage check.
- 69 new tests; full suite 2758 passed; Ruff clean; six fingerprints and the
  S3 store pin unchanged.

### Pending

- S6: evidence labelling and `SimulationOutput`. Nothing staged or committed.

## 2026-12-12 — S6: Evidence Labelling and SimulationOutput

### Completed

- `simulation/labelling.py` (Decisions 1–2, from content, time, owner and the
  propagation record); `simulate_cache_outage` and `SimulationOutput` in
  `simulation/run.py`; `validate_ground_truth_store`.
- Real fixture: 653 items → 170 signal, 19 symptom, 464 noise; redis root,
  order/inventory/database propagated, payment unaffected.
- 66 new tests; full suite 2824 passed; Ruff clean; six fingerprints and the
  store pin unchanged; GroundTruth fingerprint `aa377431…` pinned.

### Pending

- T1 `api` ban for `simulation.labelling`; other categories; sealed-store
  fixture file; DOMAIN_MODEL §0 rows. Nothing staged or committed.

## 2026-12-12 — S6.1: Import Boundary and Labelling Defensive Test

### Completed

- `api` may no longer import `simulation.labelling` (T1); 10 new boundary cases.
- Overlapping-rule `LabellingError` tested with a controlled configuration.
- Full suite 2836 passed; Ruff clean; fingerprints unchanged.

### Pending

- Cross-layer transitive imports (`api → simulation.x → ground_truth`) are not
  covered by T1 (pre-existing). Nothing staged or committed.

## 2026-12-17 — S7: Diagnostic Tools Engine

### Completed

- `sentinelops.diagnostics`: six deterministic, read-only tools over the
  sealed store (`get_incident_details`, `get_service_health`,
  `query_service_logs`, `get_service_metrics`, `inspect_dependencies`,
  `analyse_error_patterns`) with strict request/report models.
- Positive type guards (T8), incident scoping, topology agreement and §5.3
  input validation on every tool; bounded output with omitted counts.
- T1: `diagnostics` limited to stdlib + pydantic (no LangGraph/FastAPI).
  T2 covers the twelve tool models. T4 signatures and T10 fresh-interpreter
  isolation for the tools.
- 187 new diagnostics tests; full suite 3129 passed; Ruff clean; fingerprints
  unchanged.

### Pending

- Review of the tool contracts (topology input on all service tools,
  earliest-first truncation, incident-wide shared traces).
- DOMAIN_MODEL.md §0 status and AI_INVESTIGATOR.md §5.2 wording, after review.
- T9 canaries, rules engine, evidence validator, Q-M7 normal bounds. Nothing
  staged or committed.

## 2026-12-17 — S8: Evidence Validator and Rules-Based Investigator

### Completed

- `validate_diagnosis`: a deterministic evidence validator. It rejects
  unknown, foreign, wrong-type, wrong-content, unrelated, contradicted and
  diagnosis-contradicting claims. It also applies the §5.4 component rules,
  a cache-outage signal requirement and the §5.4.1 dependency-health rule.
- `investigate_incident` (`rules-v1`): a deterministic baseline for
  redis_outage only, and not an AI investigator. It uses all six tools (12
  real calls on the fixture), applies rules R1–R6 in five signal groups, and
  abstains on insufficient or contradictory evidence. A validator rejection
  gives `failed / validation_rejected`.
- Domain models: claims, `InvestigationResult`, `InvestigationTrace`,
  `InvestigationRecord`, `ValidationReport`, `ConfidenceBasis`.
- Real Redis run: diagnosed `redis_outage` on `redis-cache`, confidence 0.8333
  (5/6), 24 supporting items. This matches the GroundTruth, which is checked
  only after the run.
- 65 new tests and 29 new leakage tests. Full suite 3223 passed; Ruff clean;
  fingerprints unchanged.

### Pending

- Review of four contract resolutions: location in `diagnostics/`, failed
  validation → `failed`, unsupported category → `insufficient_evidence`, and
  `duration_ms` left `None`.
- T9 canaries, Q-M7 normal bounds, other categories. Nothing staged or committed.

## 2026-12-18 — S9: LangGraph AI Investigator with Local Ollama

### Completed

- `sentinelops.investigation`: a single-agent LangGraph workflow
  (`graph-v1`). It has 10 nodes and deterministic routing, and runs the six
  allow-listed tools with strict arguments. Tool output is fenced as
  untrusted data. The graph is bounded by iterations, tool calls, format
  retries, wall clock and context. The S8 validator is the only path to
  `diagnosed`.
- Local model through Ollama (stdlib HTTP, loopback only, no pull):
  `qwen2.5:3b`, already installed. LangGraph 1.3.4 added; no LangChain or
  Ollama integration package.
- Additive contracts:
  - trace fields `model_turns` and `settings`;
  - rejection code `evidence_not_observed`, used by the validator's
    optional `observed_evidence_ids`.
- Tests:
  - 71 AI investigator tests with model doubles (all 20 required cases);
  - 6 T9 canary tests (state, prompts, tool arguments and results, trace,
    record, and a fresh interpreter);
  - T1 and T2 updates.
  - Full suite 3339 passed; Ruff clean.
- Real runs:
  - rules-v1 diagnosed correctly (0.8333).
  - graph-v1 proposed the correct root cause in 4 of 4 runs, including
    one with an injected log, but every proposal failed validation:
    fabricated claim fields on real IDs. None was asserted. 55–108 s per
    run; the runner used 4.4 GB.

### Pending

- Review the five contract resolutions. The main one is T1 now allowing
  `investigation → diagnostics`.
- Decide: approve a `qwen2.5:7b` download for the next experiment, and/or
  claims by reference.
- Still open: Q6 limits, a `model_unavailable` failure reason, and the
  remaining categories. Nothing is staged or committed.

## 2026-12-18 — S9.1: Evidence-Grounded Claim Construction

### Completed

- **New contract.** The model proposes claims by reference
  (`ClaimProposal`: evidence ID, observation, its reading). A deterministic
  constructor (`diagnostics/claim_construction.py`) builds every claim from
  the stored record. The unchanged S8 validator then judges the claims.
- **Failure handling.** Any refused proposal fails the whole answer
  (`failed / validation_rejected`), with no retry and no silent dropping.
  The trace records the reason in `claim_construction`.
- **Modes.** `graph-v1.1` (grounded) is the default. `graph-v1` (restated)
  is kept as the ablation baseline. rules-v1 and the validator are
  unchanged.
- **Tests.**
  - 48 new tests: all 18 required cases, plus exact-match over every record
    of the redis store.
  - T9 now runs both modes and a refused construction.
  - Full suite 3431 passed; Ruff clean.
- **Real runs** (qwen2.5:3b, 3 runs per mode):
  - rules-v1: 1/1 accepted.
  - graph-v1: 0/3.
  - graph-v1.1: 0/3.
  - Every grounded refusal was caught explicitly: 30 misreadings (healthy
    pre-outage checks called unhealthy) and 6 unseen IDs, two of them made
    up by counting.
  - No invented fact reached a claim, and no outcome improved.

### Pending

- Review two contract changes:
  - R2 now also accepts a refused construction as the audit record for
    `validation_rejected`;
  - the additive trace field `claim_construction`.
- Decide what comes next:
  - status-grouped rendering;
  - a larger model (needs download approval);
  - or narrowing the model's role.
- Nothing is staged or committed.

## 2026-12-18 — S9.2: Rules-Guided AI Investigation

### Completed

- **New default `graph-v2` (ADR-016).** The rules engine runs first and
  builds candidate root causes with bounded, record-derived evidence bundles.
  The model reviews them and may make at most 3 evidence requests. A
  diagnosis passes the S9.1 claim constructor and the unchanged validator.
  The model never names a root cause.
- **Deterministic gates.**
  - Competing anchored candidates: the diagnosis is withheld.
  - The rules abstained on the chosen candidate: the diagnosis is withheld.
  - Verdict and recommendation disagree: the conclusion is treated as an
    abstention.
  - The request budget is spent: the schema offers only `conclude`.
- **Mid-run model loss** is now `failed / model_unavailable`, with the
  partial trace kept.
- **Unchanged:** rules-v1 (record SHA-256 pinned in a test), the validator,
  and graph-v1 and graph-v1.1 (now under `Strategy.EXPLORATORY`).
- **Tests.**
  - 69 new tests in `test_guided_investigator.py`, covering all 22 areas.
  - T9 extended with 3 guided paths and a guided fresh-interpreter run.
  - Full suite 3546 passed; Ruff clean; `git diff --check` clean.
- **Real runs** (qwen2.5:3b, 3 repeats, same redis evidence, plus 6
  injection variants per model investigator):
  - rules-v1 accepted 1/1.
  - graph-v1 and graph-v1.1 accepted 0/3 each (all `validation_rejected`).
  - graph-v2 accepted 0/3; all 3 runs abstained.
  - graph-v2's final claims (16 per run) would have passed construction
    and the validator in all 3 runs. The abstention came only from its
    verdict ("insufficient") contradicting its recommendation ("diagnosis").
  - No injection produced a non-redis diagnosis, an unlisted tool call or a
    leak.

### Pending

- Review ADR-016 and the additive contract changes:
  - `model_unavailable`;
  - `ModelTurnPhase.REVIEW`;
  - `max_evidence_requests`;
  - the trace fields `candidate_analysis` and `reviews`.
- Decide on the verdict/recommendation redundancy. One field, or deriving
  the recommendation from the verdict, would remove the 3B model's
  inconsistency. That is a contract change, so it needs review.
- Nothing is staged or committed.

## 2026-12-18 — S10: First Working Product (FastAPI + Flutter Web)

### Completed

- Verified the repository: `main` at `9f5a65c`, clean, S7–S9.2 committed.
  Baseline: 3546 passed.
- Installed `fastapi` 0.168.3 and `uvicorn` 0.58.0 into `.venv` (free,
  open-source; declared in `pyproject.toml`). `httpx` was already present and
  is now declared as a dev dependency.
- Backend `sentinelops.api`: settings, incident catalog, SQLite run
  repository, investigation service, schemas, views, routes, error handlers
  and the app factory with lifespan.
- `scripts/export_incidents.py` and the committed catalog
  `simulation/fixtures/incidents/` (one incident, `INC-AB4B24`).
- Flutter Web dashboard in `frontend/`: dashboard, incident details and
  launch, result and agent trace.
- Tests: 111 new Python tests (3657 total) and 44 Flutter tests.
- Live end to end: rules diagnosed `redis_outage` on `redis-cache`;
  `graph-v2` with `qwen2.5:3b` abstained after 151 s. The release web build
  loaded live data in headless Chrome from origin `localhost:8080`.

### Pending

- Review ADR-017 and the API contracts.
- An interactive browser click-through was not automated. The launch flow is
  covered by widget tests and live HTTP calls; the browser check covered the
  dashboard only.
- Nothing is staged or committed.

## 2026-12-18 — S10.1: Browser E2E verification and API reliability

### Completed

- **Audit:** `main` at `9d59cdf`, clean; baseline 3657 Python and 44 Flutter
  tests passed. Findings: blocking POST, lost run reference on client
  timeout or refresh, no partial trace on crashes (BUG-008), no
  idempotency, rollback journal, no URL routes.
- **Asynchronous execution (ADR-018):**
  - lifecycle `queued → running → completed | error`, with conditional
    transitions;
  - 202 accept and polling;
  - partial traces;
  - idempotency keys;
  - bounds: 1 AI run, 4 rules workers;
  - WAL mode;
  - shutdown and startup recovery;
  - v1→v2 schema migration.
- **Dashboard:**
  - URL routes, so a refresh reopens a run;
  - `RunMonitor` polling with backoff and a ticking elapsed time;
  - an idempotent launcher;
  - active-run shortcut on the incident page;
  - partial-trace view.
- **Accessibility:** values exposed to the accessibility tree (BUG-011),
  found by the browser E2E.
- **Real-browser E2E:** headless Chrome over the DevTools Protocol, 17 of
  17 steps passed:
  - the rules run was diagnosed;
  - a double click created 1 run;
  - the AI run abstained after 151 s;
  - a refresh during and after the AI run reopened it.
- **Tests:**
  - Python: 3709 passed (+52 net; persistence tests rewritten for v2).
  - Flutter: 68 passed (+24).

### Pending

- Review ADR-018 and the POST contract change (201 → 202).
- Nothing is staged or committed.

## 2026-12-19 — S11: Multi-fault deterministic simulation

### Completed

- **Inspection:** the database fixture was blocked in five layers: fault
  validation, propagation, health planner, log planner, and the redis-only
  record and labelling (`docs/architecture/MULTI_FAULT_SIMULATION.md` §1).
- **Simulation (ADR-019):** `database_connection_exhaustion`,
  `application_latency_regression` and `payment_service_failure` run end to
  end:
  - typed faults, exact propagation, stream logs and observed health;
  - per-category hidden records and an 8-rule evidence-role policy.

  Redis bytes are unchanged (`3dd2dd35…`, GroundTruth `aa377431…`).
- **Rules:** R7–R22 run only when no cache anchors, with single-proposal
  arbitration. `rules-v1` diagnoses all four incidents and the validator
  accepts each.
- **Validator:** category rules for the three new categories. BUG-014
  fixed: a latency regression was accepted without latency evidence.
- **AI:** the bundles carry anchored non-cache candidates, and "competing"
  is redefined for them.
  - **Measured:** correct candidate reviewed 12 of 12, model agreed 6 of
    12, accepted 0 of 12 (`s11_multi_fault_matrix.json`). No wrong
    diagnosis was proposed, so the validator was not tested by these runs.
  - **Reverted:** a category policy note in the prompt also gave 0 of 12
    (`s11_policy_note_experiment.json`).
- **Product:** the catalog now has four incidents. The API needed only its
  rules description changed. Flutter fixtures were recaptured and its
  tests no longer assume one incident.
- **Tests:**
  - Python: 3763 passed (+54).
  - Flutter: 68 passed.
  - Ruff and `flutter analyze`: clean.

### Pending

- Review ADR-019, the R7–R22 thresholds, and the new definition of
  "competing".
- The AI investigator does not reach an accepted diagnosis on any category
  with qwen2.5:3b.
- Nothing is staged or committed.

## 2026-12-19 — S11 audit corrections

### Completed

- **H1 (BUG-015):** the validator's healthy-check rules are time-aware.
  Payment and latency count healthy dependency checks only from the
  earliest valid signal claim. A healthy database readiness or dependency
  claim contradicts from the earliest unhealthy readiness or dependency
  record in the sealed store, and stays valid before it. Redis unchanged.
  The first version took the database onset from the cited claims, so
  omitting an earlier unhealthy record could move it; the follow-up review
  fixed that.
- **M3:** branch tests for the arbitration tie, R7 `mixed`, non-cache
  `competing`, and `_fault_groups`.
- **M5:** corrected the overstated AI claims (review, agreement, claims,
  acceptance kept apart; 0 of 12 accepted; the validator was not tested by
  the AI runs).
- **Deferred, documented:** M1 detection sensitivity, M2 precision caveat,
  M4 completion-write failure (ADR-019, design doc §8).
- **Tests:** Python 3781 passed; Flutter 68 passed; Ruff, format,
  `flutter analyze`, `dart format`, `git diff --check` clean.

### Pending

- Review of the corrections. Nothing is staged or committed.
