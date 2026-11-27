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
