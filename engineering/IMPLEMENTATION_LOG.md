# Implementation Log

Chronological record of what was actually built or changed.

---

## 2026-11-27 — Day 1: Repository inspection and domain design proposal

**Repository state found:**

- Branch `main`, clean, 2 commits (`745515a`, `986659c`), remote `origin` configured.
- `.venv`: Python 3.13.18 (uv 0.13.6). **No packages installed.**
- No `pyproject.toml` and no Python source. All code directories contain only `.gitkeep`.
- `PROJECT_OVERVIEW.md` and `DAILY_PROGRESS.md` had content. Other engineering
  docs were empty.

**Produced (documentation only, no code):**

- `docs/architecture/DOMAIN_MODEL.md`: proposed domain model (Service,
  Dependency, Incident, RootCause, LogEvent, MetricSnapshot, plus supporting
  ServiceTopology and GroundTruth), Mermaid diagrams for the system
  architecture, simulated topology, class model, incident lifecycle and
  simulator data flow, plus known weaknesses and open questions.
- `engineering/ARCHITECTURE_DECISIONS.md`: ADR-001 to ADR-009, all **Proposed**.

**Not done (intentionally):** no packages installed, no code, no tests. Waiting
for developer review of the domain design.

---

## 2026-11-27 — Day 1: Domain model revision v0.2 (after review)

Developer decisions applied: Q1 (`application_latency_regression` replaces
`api_latency_spike`), Q2 (package layout), Q3 (`HealthCheckResult`), Q4
(components approved; topology pending), plus mandatory requirements on
GroundTruth isolation, evidence immutability, outcome/root-cause separation and
determinism.

**Changed (documentation only):**

- `docs/architecture/DOMAIN_MODEL.md` → v0.2: edge table E1–E7 with per-edge
  propagation and fallback semantics, a per-category propagation table,
  `HealthCheckResult`, `InvestigationResult`, the dependency-health verification
  rule, isolation enforcement tests T1–T4, the immutability design (nested
  containers + sealed, fingerprinted store), determinism tests T5–T6, and risks
  R1–R10.
- `engineering/ARCHITECTURE_DECISIONS.md`: ADR-001–011. Accepted only where the
  developer approved. ADR-004 (topology) still Proposed.

**Not done:** no dependencies, no code, no commit. Awaiting architecture approval.

---

## 2026-11-27 — Day 1: Domain model v0.3 (architecture decisions final)

Developer decisions applied: ADR-004 approved with three clarifications; R1
approved with refinement; R2 approved; additional evaluation requirements.

**Changed (documentation only):**

- `docs/architecture/DOMAIN_MODEL.md` → v0.3:
  - §3.2.1: explicit scenario configuration with a strict schema and resolved
    config recorded in GroundTruth.
  - §3.3: soft-dependency availability and the independence of dependency
    checks from target liveness/readiness.
  - §3.5: per-scenario fallback ceiling (reject, don't clamp), three
    independently recorded quantities, test T7, future cascade scenario.
  - New metrics: `cache_fallback_requests_per_s`, `db_queries_per_s`,
    `db_connection_utilisation`.
  - §5.8–5.9: R2 semantics, separate evaluation metrics including validation
    rejection rate, and the `InvestigationTrace` shape.
  - §6.2: positive runtime type guards and runtime isolation tests T8–T10.
  - §6.4–6.5: cross-`PYTHONHASHSEED` reproducibility and the canonical
    serialization spec.
  - Risks R1/R2 resolved; new risks R11–R13.
- `engineering/ARCHITECTURE_DECISIONS.md`: ADR-004 rewritten and Accepted.
  ADR-003, 006, 007 and 011 updated for the runtime isolation tests, canonical
  serialization, hash-seed testing and R2.

**Design decision made while documenting (flagged for review):** the fallback
ceiling is enforced by rejecting a breaching scenario config
(`ScenarioConfigurationError`) rather than clamping the generated values.

**Not done:** no dependencies, no code, no commit. Awaiting final documentation review.

---

## 2026-11-27 — Incident domain model (DOMAIN_MODEL.md §5.3)

**Starting state (found, not written in this step):** `backend/pyproject.toml`,
`domain/enums.py` (Severity, IncidentStatus), `domain/identifiers.py`
(`generate_incident_id`, `validate_incident_id`; SHA-256 over
`scenario_id:seed`, first 6 hex chars, uppercase), and
`tests/test_identifiers.py` (14 tests passing).

**Changes:**

- `backend/pyproject.toml`: moved `pydantic>=2.0,<3.0` from the `dev` extra to
  `[project].dependencies`, because the domain imports it at runtime. No new
  package was installed; pydantic 2.14.4 was already present.
- `domain/errors.py` (new): `DomainError` and `InvalidIncidentTransitionError`
  (carries `current` / `requested`).
- `domain/datetimes.py` (new): `UtcDatetime` = `Annotated[datetime, Strict(), AfterValidator(ensure_utc)]`.
  - Naive datetimes and non-zero offsets are rejected.
  - A zero offset is normalized to `datetime.UTC`.
  - `Strict()` stops Pydantic from coercing ints or strings in Python mode.
    JSON ISO strings are still accepted.
- `domain/identifiers.py` (additive): `IncidentId` (wraps `validate_incident_id`)
  and `ServiceId` (pattern `^[a-z][a-z0-9-]{1,39}$`). The existing functions are
  unchanged.
- `domain/incident.py` (new):
  - `Incident` is frozen, with `extra="forbid"`.
  - Title is 1–200 chars. Window rules: start < end, start ≤ detected ≤ end,
    duration ≤ `MAX_INCIDENT_WINDOW` (6h, inclusive).
  - `ALLOWED_INCIDENT_TRANSITIONS` is a read-only mapping holding exactly the 7
    edges of the §5.3 diagram.
  - `transition_to()` returns a new instance, rebuilt via `model_validate`
    because `model_copy(update=...)` skips validation. It raises
    `InvalidIncidentTransitionError` for forbidden pairs and `TypeError` for
    non-`IncidentStatus` input.
- `tests/test_incident.py` (new): 84 tests.
  - All 25 status pairs, each its own case (7 permitted, 18 forbidden), against
    an expected table written literally from the diagram, not imported from
    production code.
  - Title, ID, service ID, UTC, ordering, window-length boundaries, field
    exclusion and immutability.

**Decisions within the approved spec:**

- Whitespace-only titles are accepted. The spec says only "1–200 chars", and the
  developer didn't request a stricter rule.
- `status` is required with no default. The spec gives none.

**Not done:** no other models, no architecture doc changes, no commit.

---

## 2026-11-27 — Standalone IncidentId / ServiceId type tests

- `tests/test_identifier_types.py` (new, 60 tests): validates `IncidentId` and
  `ServiceId` directly via `pydantic.TypeAdapter`. Covers valid values, invalid
  formats (length boundaries, case, separators, whitespace, trailing newline,
  non-ASCII), non-string Python inputs (int, float, bool, None, bytes, list,
  dict), and JSON string vs non-string input.
- **Defect found by these tests:** both types accepted `bytes`, because
  Pydantic's lax mode decodes `bytes` to `str` (BUG-001).
- `domain/identifiers.py`: added `Strict()` to the `IncidentId` and `ServiceId`
  annotated types. `generate_incident_id` and `validate_incident_id` are
  unchanged, and so is `tests/test_identifiers.py`.

---

## 2026-11-27 — Service, Dependency, and ServiceTopology

**Implemented:**

- `domain/service.py`: immutable `Service` model with `ServiceId`, bounded
  `display_name`, and `ServiceKind`.
- `domain/dependency.py`: immutable `Dependency` model with source/target
  service IDs, dependency kind, and criticality. Self-dependencies are rejected.
- `domain/enums.py`: added `ServiceKind`, `DependencyKind`, and `Criticality`.
- `domain/topology.py`: immutable `ServiceTopology` containing tuples of
  services and dependencies.

**Topology validation:**

- Service IDs must be unique.
- Dependency edges must be unique.
- Every dependency source and target must exist.
- Dependency target kind must match its dependency kind:
  `sync_rpc` → application, `database` → database, `cache` → cache.
- Cyclic dependency graphs are rejected.

**Traversal methods:**

- `dependencies_of(service_id)` returns outgoing `Dependency` objects.
- `dependents_of(service_id)` returns incoming `Dependency` objects.
- `transitive_dependents(service_id)` returns all direct and indirect caller
  service IDs as a `frozenset`.
- Unknown service IDs are rejected by traversal methods.

**Architecture alignment:**

- The approved topology contains five services and seven dependency edges
  (E1–E7).
- The topology test verifies the exact approved edge semantics and criticality.
- Request shares and timeouts remain scenario configuration, not fields of
  the `Dependency` domain model.

**Validation:**

- Service tests: 15 passed.
- Dependency tests: 7 passed.
- Topology tests: 20 passed.
- Complete backend suite: 200 passed.
- Ruff lint: passed.
- Ruff format check: passed.

No architecture document changes were required.
