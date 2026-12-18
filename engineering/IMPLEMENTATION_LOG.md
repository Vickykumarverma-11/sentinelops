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

---

## 2026-11-27 — LogEvent evidence model (DOMAIN_MODEL.md §5.5, §6.3)

**Starting state:** 276 tests passing. Uncommitted, developer-authored work
already present: `Evidence` base, `HealthCheckResult`, `EvidenceId`,
`evidence/validation.py`, `conftest.py` fixtures. That work was not modified in
this step.

**Changes:**

- `domain/enums.py`: added `LogLevel` (`debug`, `info`, `warning`, `error`, `critical`).
- `domain/log_event.py` (new): `LogEvent(Evidence)`.
  - Inherits the common fields, frozen / `extra="forbid"`, the incident-prefix
    check and UTC validation from `Evidence`.
  - Requires the §5.5 `LOG` type segment in its ID by declaring
    `EVIDENCE_TYPE: ClassVar[str] = "LOG"`. *(Corrected 2026-11-28: this entry
    originally described a `LogEvent`-specific validator, needed because
    `Evidence` checked only the incident prefix. That is outdated. The type
    check now lives in `Evidence.validate_evidence_identity`, driven by each
    subclass's `EVIDENCE_TYPE`. See the 2026-11-28 entry below.)*
  - `message`: strict str, 1–2000 chars, stored verbatim (no stripping or normalisation).
  - `error_type`: strict str, ≤ 100 chars, `^[A-Za-z][A-Za-z0-9_.]*$`, default None.
  - `trace_id`: strict str, `^[0-9A-Fa-f]{1,32}$`, default None.
  - `attributes`:
    - Mapping with ≤ 20 keys. Keys are strict str, ≤ 64 chars. Values are
      strict bool | int | float (finite) | str (≤ 256 chars).
    - Copied into a private dict and wrapped in `MappingProxyType`.
    - `PlainSerializer` emits a plain dict.
    - Defaults to an empty read-only mapping.
- `tests/test_log_event.py` (new): 159 tests.

**Serialization spike (risk R8):** a `MappingProxyType` field without a custom
serializer makes `model_dump_json()` raise `PydanticSerializationError`, and
`model_dump()` emits a serializer warning. A `PlainSerializer` fixes both.
Verified: JSON and Python round trips and JSON schema generation work. Remaining
limitations of MappingProxyType-backed models: not hashable, not picklable, no
`copy.deepcopy` / `model_copy(deep=True)`.

**Defect found during development:** Pydantic strict `float` accepts `Decimal`
(BUG-002). Fixed with an explicit float type check on the float branch of the union.

---

## 2026-11-28 — Evidence Domain Models milestone cleanup

**Starting state (inspected, uncommitted):** 437 tests passing; Ruff lint
passed; 28 files already formatted. The 2 tests added since the 435 run are
`test_health_check_rejects_log_evidence_id` and
`test_log_event_rejects_health_check_evidence_id` in `tests/test_evidence.py`.
The `conftest.py` topology fixture now uses the approved service ID
`redis-cache` (DOMAIN_MODEL.md §3.1), not `redis`.

**Changes in this step:**

- `tests/test_topology.py`: renamed `test_transitive_dependents_of_redis` →
  `test_transitive_dependents_of_redis_cache` to match the service ID it tests.
  Name only; the body is unchanged.
- Engineering journal updated. Corrected the outdated `LogEvent` type-check
  description in the 2026-11-27 LogEvent entry.
- No production code changed.

### Shared `Evidence` base model (`domain/evidence.py`)

- Holds the four common fields from DOMAIN_MODEL.md §4/§5: `id: EvidenceId`,
  `incident_id: IncidentId`, `service_id: ServiceId`, `timestamp: UtcDatetime`.
- `frozen=True`, `extra="forbid"`. Subclasses inherit both.
- One `@model_validator(mode="after")`, `validate_evidence_identity`, holds the
  identity rules once instead of once per evidence type.

### Evidence ID: incident ownership and type validation

Three layers, in order:

1. **Format** (`EvidenceId`, `domain/identifiers.py`): strict `str` matching
   `^INC-[0-9A-F]{6}-(?:LOG|MET|HC)-[0-9]{4}$`. Bytes and other non-strings are
   rejected; JSON strings are accepted.
2. **Incident ownership** (`Evidence`): `id` must start with
   `f"{incident_id}-"`, so evidence can't claim to belong to a different incident.
3. **Evidence type** (`Evidence`, via the `EVIDENCE_TYPE` ClassVar): when a
   subclass sets `EVIDENCE_TYPE`, `id` must start with
   `f"{incident_id}-{EVIDENCE_TYPE}-"`. `LogEvent` sets `"LOG"` and
   `HealthCheckResult` sets `"HC"`. `MetricSnapshot` (not yet built) will set `"MET"`.
   - The base `Evidence` has `EVIDENCE_TYPE = None` and skips this check.
     Constructing bare `Evidence` with any of LOG/MET/HC is therefore accepted.
     Observed: `Evidence(id="INC-ABCDEF-MET-0001", ...)` succeeds.
   - A `ClassVar` is not a model field: it doesn't appear in `model_fields`,
     dumps or the JSON schema, so it can't be supplied or overridden by input.

### `HealthCheckResult` (`domain/health_check.py`, §5.7)

- Fields: `check_type: HealthCheckType`, `status: HealthStatus`,
  `target_service_id: ServiceId | None`, `response_time_ms: float | None` (≥ 0),
  `detail: str | None` (≤ 500 chars, UNTRUSTED).
- Model rules: `target_service_id` is required iff `check_type == dependency`;
  status `unknown` requires `response_time_ms=None`.
- Observed: IDs with `LOG` or `MET` type segments are rejected.
- Enums `HealthCheckType` (3 members) and `HealthStatus` (4 members) in `domain/enums.py`.

### Topology-aware health-check validation (`evidence/validation.py`)

`validate_health_check_topology(result, topology)` holds the cross-object rules
(§5 conventions: cross-object rules live outside the models):

- `service_id` must be a service in the topology.
- Liveness/readiness checks are then valid for any service kind.
- Dependency checks: the caller must be an `application` service, and
  `service_id → target_service_id` must be an existing edge in
  `topology.dependencies_of(service_id)`. The reverse direction is rejected.
- Raises plain `ValueError` (see open issues).

### `LogEvent` and deeply immutable attributes

Covered in the 2026-11-27 entry. Summary of the immutability mechanism (§6.3):
validated `attributes` are copied with `dict(value)` and stored only as a
`MappingProxyType`. Values are limited to immutable scalars (bool, int, finite
float, str), so nothing reachable from the event can be mutated. Changing the
caller's input dict, or the dict behind an input proxy, after construction does
not affect the event.

### Serialization round trips (observed 2026-11-28)

- `LogEvent.model_validate_json(e.model_dump_json()) == e` → `True`.
- `LogEvent.model_validate(e.model_dump()) == e` → `True`.
- `HealthCheckResult` JSON round trip → `True`.
- `model_dump()` emits `attributes` as a fresh plain `dict`; the restored model
  holds a `MappingProxyType` again. Covered by tests in `test_log_event.py`.

### `MappingProxyType` limitations (observed 2026-11-28, pydantic 2.14.4)

| Operation on a `LogEvent` | Result |
|---|---|
| `hash(event)` | `TypeError: unhashable type: 'dict'` |
| `pickle.dumps(event)` | `TypeError: cannot pickle 'mappingproxy' object` |
| `copy.deepcopy(event)` | `TypeError: cannot pickle 'mappingproxy' object` |
| `event.model_copy(deep=True)` | `TypeError: cannot pickle 'mappingproxy' object` |
| `copy.copy(event)` | works; `attributes` stays a `mappingproxy` |

So a `LogEvent` can't be a set member or dict key, unlike `Incident`. The
sealed evidence store should key evidence by `id`, not by instance. Pickling
matters only if evidence crosses process boundaries (e.g. multiprocessing).
The canonical JSON serialization (§6.5) is the intended transport.

### `model_copy(update=...)` bypasses validation — no-mutation policy

Pydantic's `model_copy(update=...)` writes values directly without running
field or model validators. Observed 2026-11-28:

- `log_event.model_copy(update={"id": "INC-123456-HC-0001", "attributes": {"x": [1]}})`
  succeeded. The result has a foreign-incident HC ID on a `LogEvent`, and
  `attributes` is a plain mutable `dict` holding a list.
- `health_check.model_copy(update={"target_service_id": "database", "response_time_ms": -5})`
  succeeded on a liveness check.

`frozen=True` does not prevent this, because `model_copy` creates a new instance.

**Policy:** evidence is never modified after construction. Project code must
not call `model_copy(update=...)` on domain models. A changed value means
constructing a new instance through the constructor or `model_validate`, as
`Incident.transition_to()` already does. This is a convention and is not yet
enforced by a test (see open issues).

### Open issues (not fixed in this step; no production changes)

- BUG-003 (Open): `HealthCheckResult.response_time_ms` and `detail` are not
  strict; `inf` is accepted.
- `Service.display_name` and `Incident.title` accept `bytes` (lax `str`). Not
  yet logged as a bug; needs a decision on whether all domain `str` fields are strict.
- `validate_health_check_topology` raises `ValueError`, not a `DomainError`
  subclass, despite the convention in `domain/errors.py`.
- The no-`model_copy(update=...)` policy has no static enforcement test yet
  (a candidate is an AST scan like T1/T5).
- `DOMAIN_MODEL.md` header still says "Nothing here is implemented yet". Not
  edited, since the approved architecture document is out of scope here.

---

## 2026-11-28 — BUG-003 fix: HealthCheckResult strict, finite fields

Developer-authorized, BUG-003 only. Starting state: 437 passed.

**Changes:**

- `domain/health_check.py`:
  - `response_time_ms` → `Annotated[float, Strict(), Field(ge=0, allow_inf_nan=False)] | None`,
    default `None`. Rejects NaN, ±inf, str, bool and bytes. Accepts int and
    float, stored as `float`.
  - `detail` → `Annotated[str, Strict(), StringConstraints(max_length=500)] | None`,
    default `None`. Rejects bytes, bytearray, numbers, bools, lists and dicts.
    Valid strings are stored verbatim.
  - Imports: `Annotated`, `Strict`, `StringConstraints`. Model validator logic unchanged.
- `tests/test_health_check.py`: 36 regression tests added (22 → 58). The tests
  were written first and run against the unfixed code: 12 failed, 46 passed
  (see BUG-003).

**Serialization:** a JSON round trip of a dependency check with
`response_time_ms=250.75` and `detail` gives an equal model. `0.0` serializes
as `0.0`. JSON `NaN`, `Infinity`, `-Infinity`, `"12.5"`, `"inf"` and `true` for
`response_time_ms`, and `123` / `true` / `["x"]` for `detail`, are all
rejected. Since non-finite values can no longer be constructed,
`model_dump_json()` can't emit them as `null`.

**Not changed:** `Service.display_name`, `Incident.title`, topology error
handling, `DOMAIN_MODEL.md`, `model_copy` behaviour.

**Remaining open (from the cleanup entry):** `display_name`/`title` bytes
coercion; `ValueError` vs `DomainError` in `validate_health_check_topology`; no
enforcement test for the no-`model_copy(update=...)` policy; outdated
`DOMAIN_MODEL.md` header. New: a finite `Decimal` is still accepted for
`response_time_ms` (BUG-003, "Not covered").

---

## 2026-11-28 — BUG-003 refinement: reject Decimal for `response_time_ms`

Developer-authorized. Starting state: 473 passed.

- `domain/health_check.py`:
  - New `_require_int_or_float` BeforeValidator. It rejects anything that isn't
    `int` or `float`, so `Decimal` (finite and non-finite), `bool`, str and
    bytes are all rejected before Pydantic converts them.
  - New `ResponseTimeMs` alias: `Annotated[float, Strict(), Field(ge=0, allow_inf_nan=False), BeforeValidator(...)]`.
  - `response_time_ms: ResponseTimeMs | None = None`. Ints are still stored as
    `float`; `None` is still accepted.
  - Adapted from BUG-002's `log_event._require_float` rather than reused: that
    helper rejects ints, which `LogEvent` handles in a separate union branch,
    but this field must accept them. `log_event.py` is unchanged.
- `tests/test_health_check.py`: `test_decimal_response_time_is_rejected`, 6
  cases (58 → 64). Before the fix: 3 failed (finite Decimals), 61 passed.

The BUG-003 "Not covered" item is resolved.

---

## 2026-11-28 — Strict text validation policy

Developer-authorized. Starting state: 479 passed, Ruff lint passed, 28 files already formatted.

**Policy:** every domain `str` field is strict, so Python input must be a real
`str`. Pydantic's lax mode decodes `bytes`/`bytearray` to `str` (the BUG-001
pattern). JSON strings are still accepted, because strict mode allows them.

**Inspection (probe before changes; inputs bytes, bytearray, int, bool, list, dict):**

| Field | Non-string inputs accepted | Action |
|---|---|---|
| `Service.display_name` | bytes, bytearray | fixed |
| `Incident.title` | bytes, bytearray | fixed |
| `HealthCheckResult.detail` | none (strict since BUG-003) | unchanged |
| `LogEvent.message` | none (strict since creation) | unchanged |
| `LogEvent.error_type` | none (strict since creation) | unchanged |

**Changes:**

- `domain/service.py`: `display_name` → `Annotated[str, Strict(), StringConstraints(min_length=DISPLAY_NAME_MIN_LENGTH, max_length=DISPLAY_NAME_MAX_LENGTH)]`.
  The new module constants `DISPLAY_NAME_MIN_LENGTH = 1` and
  `DISPLAY_NAME_MAX_LENGTH = 80` match the `TITLE_*` style in `incident.py`.
  The `Field` import was replaced by `Strict`, `StringConstraints` and
  `typing.Annotated`. Bounds are unchanged (1–80); the field is still required.
- `domain/incident.py`: `title` → `Annotated[str, Strict(), StringConstraints(min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH)]`.
  Same import change. Bounds are unchanged (1–200); the field is still
  required; whitespace-only titles are still accepted, per the earlier decision.
- These follow the existing `LogEvent.message` pattern. No stripping or
  normalisation: values are stored verbatim.

**Tests (written first; before the fix: 4 failed, 290 passed in the three files):**

- `tests/test_service.py` (+15): 6 non-string types rejected; normal, unicode,
  surrounding-whitespace and single-space names stored verbatim; JSON string
  accepted; JSON `123`/`true`/list/`null` rejected.
- `tests/test_incident.py` (+14): 6 non-string types rejected; normal, unicode,
  surrounding-whitespace and whitespace-only titles stored verbatim; JSON
  `123`/`true`/list/`null` rejected.
- `tests/test_log_event.py` (+7): gap coverage only. `message`: bytearray, bool,
  dict. `error_type`: bytearray, bool, list, dict. These passed before any
  change, which confirms both fields were already strict.
- `HealthCheckResult.detail`: no tests added. `test_non_string_detail_is_rejected`
  (BUG-003) already covers bytes, bytearray, int, float, bool, list and dict.

**Not changed:** `HealthCheckResult`, `LogEvent` production code, topology
error handling, `model_copy`, `DOMAIN_MODEL.md`, ADRs.

---

## 2026-11-28 — Domain error consistency: health-check topology validation

Developer-authorized. Starting state: 515 passed, Ruff lint passed, 28 files already formatted.

**Convention (from `domain/errors.py`):** a `ValueError` inside a Pydantic
validator is correct, because Pydantic surfaces it as a `ValidationError`. Rule
violations raised by domain logic outside model construction derive from
`DomainError`. `validate_health_check_topology()` is in the second group but
raised plain `ValueError` in three places. The only existing subclass,
`InvalidIncidentTransitionError`, doesn't fit.

**Changes:**

- `domain/errors.py` (additive): `HealthCheckTopologyError(DomainError)`
  carries `service_id` and `target_service_id`, like
  `InvalidIncidentTransitionError` carries `current` / `requested`. One subclass per failure:

  | Failure | Exception | Message (unchanged) |
  |---|---|---|
  | Caller not in topology | `UnknownHealthCheckServiceError` | `Health-check service does not exist in topology: {service_id}` |
  | Dependency check by non-application caller | `InvalidDependencyCheckCallerError` | `Only application services can perform dependency checks` |
  | Target not an edge of the caller | `UnknownDependencyEdgeError` | `Dependency edge does not exist: {service_id} -> {target}` |

  None of them subclasses `ValueError`, consistent with `InvalidIncidentTransitionError`.
- `evidence/validation.py`: the three `raise ValueError(...)` replaced with the
  classes above. Conditions, check order and messages are unchanged. Docstring
  lists the raised types.
- `tests/test_health_check_validation.py`: the 4 existing rejection tests now
  expect the specific type instead of `ValueError` (same `match=` strings).
  18 tests added (11 → 29):
  - Exact type, `HealthCheckTopologyError` / `DomainError` membership, not
    `ValueError`, exact message and attributes for each of the three failures.
  - Unknown caller is reported before dependency rules.
  - A target outside the topology raises `UnknownDependencyEdgeError`.
  - Hierarchy test for all three classes.
  - Liveness and readiness are valid for all five topology services.
  - First run: collection `ImportError` (classes didn't exist yet).

**Behaviour change for callers:** code catching `ValueError` from this function
would no longer catch these errors. The only callers were the tests above.

**Not changed:** `domain/topology.py` (its own `ValueError`s, including
`_validate_service_id`, which this function can't reach because unknown callers
are rejected first), other models, `model_copy`, `DOMAIN_MODEL.md`, ADRs.

---

## 2026-11-28 — Evidence mutation safety review

Review task. Starting state: 533 passed, Ruff lint passed, 28 files already
formatted. **No production code changed:** the review found no
application-level defect.

### Repository search

Searched the whole repository (excluding `.venv`, `.git`) for `model_copy`,
`model_construct`, `.construct(`, `copy.copy`, `deepcopy`, `pickle`,
`object.__setattr__`, `__setattr__`, `__dict__`, `setattr(`, `delattr`,
`validate_assignment`, `revalidate`, `model_fields_set`,
`__pydantic_fields_set__`, `model_post_init`, `.update(`.

| Location | Findings |
|---|---|
| `backend/src` (production) | **None of the unsafe operations.** Only hit: the comment at `domain/incident.py:86` explaining why `transition_to()` rebuilds through `model_validate`. Other hits are `MappingProxyType(...)` construction (`incident.py:26`, `log_event.py:67,104`), which is the immutability mechanism itself. |
| `backend/tests` | `setattr(...)` in 3 files, each inside `pytest.raises(ValidationError)` (asserting mutation is rejected); `data.update(overrides)` in test helpers on plain dicts; `MappingProxyType(...)` as test input. No unsafe operation on models. |
| `docs/`, `engineering/` | Only prose describing the policy and limitations. |
| `simulation/`, `evaluation/` | `.gitkeep` only. |

The only production code that produces a modified model is
`Incident.transition_to()`, which uses the validated path
`model_validate({**self.model_dump(), "status": new_status})`. No evidence
model has a "modify" method.

### Confirmed behaviour (probe, pydantic 2.14.4)

| Operation | `LogEvent` | `HealthCheckResult` | Safe? |
|---|---|---|---|
| field assignment (`setattr`) | `ValidationError` | `ValidationError` | yes (frozen) |
| JSON round trip | equal | equal | yes |
| Python (`model_dump` → `model_validate`) round trip | equal | equal | yes |
| JSON with foreign `incident_id` / wrong type segment | rejected | rejected | yes |
| `model_dump()["attributes"]` | fresh plain `dict` per call | n/a | yes (mutating the dump can't reach the event) |
| `copy.copy` / `model_copy()` (no update) | equal; shares the same read-only proxy | equal | yes in practice: shared state is immutable |
| `hash` | `TypeError: unhashable type: 'dict'` | works | limitation |
| `pickle` round trip | `TypeError: cannot pickle 'mappingproxy' object` | works | limitation |
| `copy.deepcopy`, `model_copy(deep=True)` | `TypeError: cannot pickle 'mappingproxy' object` | works | limitation |
| `model_copy(update=...)` | no validation (see the 2026-11-28 cleanup entry) | no validation | **unsafe** |
| `model_construct(id="garbage", attributes={"x": [1]})` | accepted; `attributes` is a mutable `dict` | (same mechanism) | **unsafe** |
| `object.__setattr__(hc, "status", ...)` | (same mechanism) | changes the value | **unsafe** |

Pydantic does not make every low-level operation safe. Frozen models block
ordinary assignment only. The project's guarantee is that its own code never
uses the unsafe paths, now enforced by test.

### Does the current architecture need the unsupported operations?

Checked against DOMAIN_MODEL.md:

- **Hashing:** no. The sealed store (§6.3) will key evidence by `id`. §6.4
  discourages set iteration in the generator anyway.
- **Pickling:** no. Fingerprints use canonical JSON (§6.5). T6 compares
  canonical serializations produced in subprocesses, and T10 loads the store
  from a serialized fixture, so neither needs pickle.
- **deepcopy / `model_copy(deep=True)`:** no. Evidence is immutable, so a deep
  copy is never needed; sharing is safe.
- **Future risk (not verified):** the LangGraph investigator (later milestone)
  may copy or serialize graph state when checkpointing. A `LogEvent` placed
  directly in graph state could fail there. Recommendation: carry evidence IDs
  or JSON-safe dumps in agent state, and verify when the investigator is
  built. Multiprocessing in a future benchmark runner would hit the same
  pickle limitation, so JSON is the transport there too.
- **Asymmetry:** `HealthCheckResult` is hashable and picklable, while
  `LogEvent` isn't. Code must not rely on hashing evidence in general.

### Policy (unchanged; now partly enforced)

Evidence observations are immutable. A new observation creates a new evidence
record. Code that needs a changed model must use a validated construction path
(constructor or `model_validate`). `model_copy` is not overridden.

### Tests added: `tests/test_evidence_mutation_safety.py` (new, 21 tests)

1. **Static policy scan (9):** AST scan of every module under
   `src/sentinelops` fails on any `.model_copy`, `.model_construct`,
   `object.__setattr__`, `object.__delattr__` or `.__dict__`. It also catches a
   bare attribute reference, not just calls. 7 self-tests confirm each form is
   detected, and 1 confirms comments, strings, `model_validate` and plain
   `setattr` are not flagged. This closes the "no enforcement test" open item
   for production code.
2. **JSON load path enforces identity (6):** for both evidence types, JSON with
   a foreign `incident_id`, an ID from another incident, or a `MET` type
   segment is rejected with the expected message. This is the path stored
   fixtures will use (T10).
3. **Deep immutability (6):** for both types, every field value of a
   constructed, JSON-restored and Python-restored instance is an immutable
   scalar or a `MappingProxyType` of immutable scalars. Checked once by hand:
   `model_construct` instances with a plain dict and with a list inside the
   proxy are both detected.

No test asserts Pydantic's own `model_copy(update=...)` behaviour.

### Unresolved limitations

- `LogEvent` can't be hashed, pickled or deep-copied (MappingProxyType). It
  isn't needed by the current design; risk noted for LangGraph state and multiprocessing.
- Low-level bypasses (`model_construct`, `object.__setattr__`,
  `model_copy(update=...)`) remain possible for any caller. The scan covers
  only `src/sentinelops`, not tests or future out-of-package scripts.
- The scan forbids `model_copy` entirely, including the harmless no-update
  form. If a genuine need arises, the scan would need an explicit, reviewed exception.

---

## 2026-12-02 — Phase 1 documentation cleanup and planned AI investigator architecture

Documentation only. Starting state: `main` at `13c5229`, clean, in sync with
`origin/main`; 554 tests passing.

**Implementation status verified against code** (`backend/src/sentinelops/`):

- Implemented: `Service`, `Dependency`, `ServiceTopology`, `Incident`,
  `IncidentId` / `ServiceId` / `EvidenceId` / `UtcDatetime`, domain errors,
  `Evidence` base, `LogEvent`, `HealthCheckResult`,
  `validate_health_check_topology()`.
- Not implemented: `MetricSnapshot`, `RootCause`, `InvestigationResult`,
  `InvestigationTrace`, sealed `EvidenceStore`, simulator / `GroundTruth`,
  diagnostic tools, rules engine, evidence validator, investigator,
  remediation, evaluation, API. `pyproject.toml` declares only pydantic (runtime)
  and pytest / ruff (dev); no LangGraph, LangChain or Ollama package is installed.

**Changes:**

- `docs/architecture/DOMAIN_MODEL.md`: header status corrected (it said
  "Nothing here is implemented yet"); new §0 implementation status table;
  cross-reference to the investigator doc after the §2 diagram. Version stays
  v0.3; no contract, topology or rule changed.
- `docs/architecture/AI_INVESTIGATOR.md` (new): planned LangGraph investigator,
  covering the single agent, local Ollama model (selection pending
  benchmarking), JSON-safe state, the six diagnostic tools and their common
  contract, tool-call validation, the planned flow and routing table, bounds
  mapped to existing `FailureReason` values, structured output, the
  deterministic validator, safety, remediation and evaluation boundaries, and
  open questions Q1–Q8.
- `engineering/ARCHITECTURE_DECISIONS.md`: ADR-012 added (direction Accepted,
  detailed design Proposed, not implemented). ADR-001 to ADR-011 unchanged.
- `engineering/PROJECT_OVERVIEW.md`: added "Current Status" and "Planned AI
  Investigator" sections.

**Resolves:** the open item "`DOMAIN_MODEL.md` header still says 'Nothing here
is implemented yet'" from the 2026-11-28 entries above. Those entries are left
as written.

**Resolved by design (to verify at implementation):** the 2026-11-28 risk that
LangGraph state handling could fail on `LogEvent` (not picklable). The planned
state carries evidence IDs and JSON-safe dumps only.

**Consistency with R2:** the flow's "Reject / bounded retry or abstain" branch
is documented within the approved R2 rule: a final rejection is
`FAILED / validation_rejected`, never `ABSTAINED`. Retry and
abstain-after-rejection are open questions (Q1, Q2); planned default is no
retry.

**Not done:** no production code or tests changed, no dependencies installed,
no benchmark run, no commit.

---

## 2026-12-03 — Investigator workflow defaults and ADR-012 status clarification

Documentation only, after developer review of the 2026-12-02 changes. Starting
state: those changes uncommitted; 554 tests passing.

**Developer decisions recorded (MVP workflow defaults):**

- Evidence-validation rejection is terminal: `FAILED / validation_rejected`.
  No retry, and no abstention, after rejection.
- Tool execution exceptions are terminal: `FAILED / tool_error`.
- Invalid tool names or arguments are recorded, count against budgets, and the
  run continues only while configured limits permit.
- An unparseable structured diagnosis may get a bounded formatting retry. This
  is not a retry after validation rejection.
- Reaching the tool-call or iteration limit ends the run immediately with
  `FAILED / step_limit_exceeded`; no forced final diagnosis.

**Changes:**

- `docs/architecture/AI_INVESTIGATOR.md`:
  - Header states what is Accepted (direction, §3.3 defaults) versus Proposed.
  - §3 flow: the rejection branch now reads
    `Reject: FAILED / validation_rejected (terminal, no retry)` instead of
    `Reject / bounded retry or abstain`.
  - §3.2 routing rows for step limit, invalid tool request, tool exception,
    unparseable diagnosis and rejection updated to the defaults.
  - §3.3 replaced: "The 'Reject / bounded retry or abstain' branch" → "MVP
    workflow defaults (decided 2026-12-03)", with a defaults table, R2 restated
    unchanged, and why the formatting retry keeps the approved trace shape.
    This also removes a wrong cross-reference ("open questions (§10)"; the
    section is §11).
  - §7.3 bounds table: formatting-retry bound named; tool exception row added.
  - §11: Q1–Q4 moved to a "Decided" table (§11.1). Q5–Q8 remain open, with
    their original numbers kept for traceability with the 2026-12-02 entry.
- `engineering/ARCHITECTURE_DECISIONS.md`: ADR-012 status split into
  direction (Accepted), MVP workflow defaults (Accepted), detailed design
  (Proposed) and implementation (not started), with an explicit list of what
  remains Proposed. Index row updated. ADR-001 to ADR-011 unchanged.

**R2 unchanged.** With no retry after rejection, the approved
`InvestigationTrace` shape (DOMAIN_MODEL.md §5.9) needs no change.
`DOMAIN_MODEL.md` was not edited in this step.

**Not done:** no production code or tests changed, no dependencies installed,
no benchmark run, no commit.

## Scenario Fixture Loading

### Components
- `simulation/scenarios/models.py`
  - FaultCategory
  - ScenarioDefinition
  - Scenario ID, seed and time-window validation

- `simulation/scenarios/registry.py`
  - Scenario registration and retrieval
  - Duplicate ID detection
  - Deterministic sorted access
  - Registry sealing
  - Atomic register_many() operation

- `simulation/scenarios/loader.py`
  - Recursive scenario.json discovery
  - Deterministic path ordering
  - JSON validation through Pydantic model_validate_json()
  - Atomic registration after all fixtures validate
  - ScenarioFixtureError for loading and registration failures

### Fixture
- `simulation/scenarios/database_connection_exhaustion/scenario.json`

### Reliability
All fixtures are validated before batch registration. Invalid fixtures or duplicate IDs do not partially modify the registry.

---

## 2026-12-04 — Deterministic simulation metric generation

Developer-approved plan (decisions 1–4). Starting state: 688 passed; `ruff check`
passed; `ruff format --check` reported **4 files would be reformatted**
(`metrics/loader.py`, `metrics/registry.py`, `scenarios/loader.py`,
`tests/test_metric_definition_loader.py`).

### Preparatory changes

- **Formatting (decision 4):** `ruff format` on the four files above. Layout
  only. `scenarios/loader.py` then matched the committed version, so it no
  longer appears as modified.
- **Cache service ID (decision 2):** the metric definitions used `service_id`
  `redis`, but the approved topology (ADR-004, `conftest.py`) uses
  `redis-cache`. All `redis` references were inspected first. Changed: the 4
  redis entries in **both** `metric_definitions.json` copies, and
  `tests/test_metric_registry.py` lines 77 and 433 (`service_id="redis"`).
  Not changed: `test_log_event.py` (`"dependency": "redis"` is a free-text
  attribute value in mutation tests, not a service-ID contract) and the
  `redis-outage-01` scenario IDs in tests.

### `metric_definitions.json` copies (investigated, both kept)

| Copy | Git | Used by |
|---|---|---|
| `backend/src/sentinelops/simulation/metrics/metric_definitions.json` | untracked | `tests/test_metric_definition_loader.py::test_loads_all_configured_metric_definitions`, and the new baseline/generator tests |
| `simulation/metrics/metric_definitions.json` (top level) | untracked | nothing |

Both parse to identical JSON (`json.load` equality: `True`), before and after
the rename. They differ only in indentation (4 vs 2 spaces). ADR-001 puts data
in the top-level `simulation/`; the code reads the package copy. **No canonical
copy chosen** — pending developer decision.

### `simulation/metrics/baseline.py` (new)

- `HealthyBaseline`: frozen, `extra="forbid"`. `profile` (strict str,
  `^[a-z][a-z0-9-]*$`, ≤ 64) and `service_metrics: Mapping[ServiceId, MetricValues]`.
  - Inner mappings reuse `MetricValues` from `metrics/models.py` (rejects bool,
    non-numeric, non-finite, negative; frozen as `MappingProxyType`).
  - Outer mapping: non-empty, every service non-empty, sorted by service ID,
    frozen as `MappingProxyType`; serialized as plain nested dicts.
  - `metrics_for(service_id)` (raises `KeyError`) and
    `validate_against(registry)` (calls `MetricRegistry.validate` per service).
- `DEFAULT_HEALTHY_BASELINE` (profile `healthy-baseline-v1`) holds the approved
  synthetic values (decision 1). Documented as synthetic assumptions, not
  benchmarks. Contains no fault logic.

### `simulation/metrics/effects.py` (new; decision 3: generic mechanism only)

- `MetricEffect`: frozen; `service_id`, `metric_name`, `value` (int/float,
  finite, ≥ 0, no bool/str/Decimal), `start_at`, optional `end_at` (UTC,
  `end_at > start_at`). Active on the half-open interval `[start_at, end_at)`;
  `end_at=None` means until the end of the window. No category, scenario or
  root-cause field.
- `validate_metric_effects(effects)`: tuple of `MetricEffect` only; overlapping
  effects on the same `(service, metric)` raise
  `OverlappingMetricEffectsError` (rejected, not resolved by order, so output
  never depends on effect order). Adjacent intervals are allowed.
- `apply_metric_effects(...)`: returns a new read-only mapping; input untouched.
- **No database-exhaustion values, category parameters, propagation numbers or
  onset configuration** were added.

### `simulation/metrics/generator.py` (new)

- `sampling_timestamps(start, end, interval=5 min)`: `start, start+i, ...` while
  `<= end`. `end` is included only when on the grid; no irregular final
  timestamp.
- `generate_metric_snapshots(*, incident_id, window_start, window_end, topology,
  registry, baseline, interval=DEFAULT_SAMPLING_INTERVAL, effects=())`:
  keyword-only.
  - Validation before generating: `IncidentId` and `UtcDatetime` via
    `TypeAdapter` (existing contracts); `TypeError` for non-`ServiceTopology` /
    `MetricRegistry` / `HealthyBaseline`; interval must be a positive
    `timedelta` with no sub-second part; `start < end`.
  - Services: `sorted(service.id for service in topology.services)`. Every
    topology service needs a baseline (`MissingBaselineServiceError`) and
    registered definitions (`MissingMetricDefinitionsError`), and its baseline
    must pass `registry.validate`. Baseline services outside the topology are
    ignored.
  - Effects must target a topology service and one of its baseline metrics
    (`UnknownEffectTargetError`) and overlap the window
    (`EffectOutsideWindowError`).
  - **ID limit:** count = `((end − start) // interval + 1) × services`, computed
    arithmetically; > 9,999 raises `EvidenceIdExhaustedError` before any
    snapshot is built.
  - Order: timestamp, then service ID. One MET counter per incident:
    `{incident_id}-MET-0001`, `-0002`, ... (not per service).
  - Baseline values → `apply_metric_effects` (separate step) →
    `MetricSnapshot(...)` → `registry.validate_snapshot()`.
- Errors derive from `MetricGenerationError` (plain `Exception`, as with the
  existing `MetricRegistryError` / `ScenarioRegistryError`). The two effect
  target errors derive from `MetricEffectError`.
- No clock, `random`, `uuid`, `secrets` or set iteration. Values are flat
  (no noise), so the scenario seed is not used by metric generation.

### GroundTruth boundary: `ScenarioDefinition.fault_category`

- `ScenarioDefinition` carries the answer (`fault_category`) and other labels
  (`scenario_id`, `name`, `description`). Nothing outside
  `sentinelops.simulation` imports it today (searched; `diagnostics/` and
  `investigation/` don't exist yet).
- Mitigation without changing the model: the generator, baseline and effects
  never receive or import scenario types. Only observable inputs go in, and
  mapping a category to effects is left to future simulation-side
  configuration. Enforced by tests (signature, AST import scan, serialized
  output scan).
- Not yet enforced: the repository-wide T1 import-boundary test.

### Unresolved — for separate architecture decisions (not reconciled here)

1. **`MetricSnapshot` location.** It lives in `sentinelops.simulation.metrics.models`.
   Diagnostic tools will need it, but DOMAIN_MODEL §2.2 / T1 forbid
   `diagnostics` from importing `simulation`. §5.6 places it in `domain/`. Not
   moved (developer constraint).
2. **Metric names vs DOMAIN_MODEL §5.6.** Implemented: `request_rate`,
   `error_rate`, `p95_latency_ms`, `payment_failure_rate`,
   `connection_utilisation`, `active_connections`, `pool_timeout_count`,
   `query_latency_ms`, `availability`, `hit_rate`, `latency_ms`,
   `fallback_request_rate`. Spec: `request_rate_rps`, `latency_p50_ms`,
   `latency_p99_ms`, `db_connections_active`, `db_connections_max`,
   `db_connection_wait_ms`, `db_connection_utilisation`, `db_queries_per_s`,
   `cache_hit_ratio`, `cache_connection_errors_per_s`,
   `cache_fallback_requests_per_s`, CPU/memory, etc. The spec's latency is p50/p99,
   while the code uses p95.
3. **Schema vs ADR-008 (Proposed).** The spec has `values: Mapping[MetricName, float]`
   with an enum key and kind-based applicability. The code has
   `metrics: Mapping[str, int | float]` with per-service definitions in a JSON
   registry.
4. **Fallback metric owner.** The spec puts `cache_fallback_requests_per_s` on
   the *calling* application services. The code has `fallback_request_rate`
   on `redis-cache`.
5. **`db_connections_max` absent.** The spec rule "utilisation = active / max"
   (R12, 1e-9) can't be checked. The baseline's 0.35 / 35 are only consistent
   with an implied max of 100.
6. **Canonical `metric_definitions.json` copy** (see above).
7. Per-category fault parameters and onset (decision 3: separate milestone).

**Not done:** no commit, no push, no changes to domain models, ADRs or
`DOMAIN_MODEL.md`.

---

## 2026-12-04 — M0: ADR-013 metric contract reconciliation (documentation only)

Developer-approved decisions D1–D9 recorded after the read-only architecture audit.

**Changes:**

- `engineering/ARCHITECTURE_DECISIONS.md`:
  - **ADR-013 added.**
    - D1–D9 Accepted.
    - Name mapping from the current code to the contract.
    - `MetricName` MVP applicability table, with undocumented entries marked TBD.
    - Open questions Q-M1 to Q-M8.
    - Migration M1–M7.
  - **Index row added.**
  - **ADR-008 (Proposed):** status line and index row now note that ADR-013 adopts its mechanism with amendments. The body is unchanged.
  - **No Accepted ADR changed.**
- `docs/architecture/DOMAIN_MODEL.md`:
  - header note;
  - §0 `MetricSnapshot` row, which now says a non-conforming implementation exists;
  - a new "Amendment to v0.3" table;
  - §3.5: fallback metric owner (D5);
  - §5.6 rewritten to the D2–D8 contract, with TBD applicability;
  - risk R14 (interim non-conformance).
  - The version label stays v0.3, because other documents reference it.

**Not changed:** Python source, tests, JSON data, other ADRs. The code does
**not** conform to the amended §5.6 yet (R14).

---

## 2026-12-04 — M1: T1 import-boundary test (ADR-013 migration)

Test-only. Starting state: 851 passed. No production code, architecture
documents or ADRs changed.

**`backend/tests/test_import_boundaries.py` (new).** It holds the AST analyser,
its self-tests and the T1 test, following the `test_evidence_mutation_safety.py` pattern.

- **Rules (DOMAIN_MODEL §2.2) are allow-lists.** A layer may import only the
  listed project packages, plus itself:
  - **domain:** itself only. Its external imports are limited to
    `sys.stdlib_module_names` and `pydantic`.
  - **evidence:** domain.
  - **diagnostics, investigation, remediation, simulation:** domain and evidence.
  - **evaluation and api:** all project packages, except that api may not import
    `sentinelops.simulation.ground_truth` or anything under it.
  - **Package root `sentinelops/__init__.py`:** no project imports. It runs on
    every `import sentinelops.<x>`, so a layer import there would load that layer
    everywhere and defeat T10.
- **Unclassified modules fail.** A module in a package the table doesn't cover
  (for example `sentinelops/cli.py` or `sentinelops/utils/`) is reported, never skipped.
- **What is detected:**
  - `import a.b`;
  - `from a import b`, where both `a` and `a.b` are checked, so
    `from sentinelops import simulation` is caught;
  - `from a import *`;
  - relative imports;
  - imports nested in functions or `if TYPE_CHECKING:` blocks;
  - aliases.
- **Relative imports** are resolved from the importing module's package: the
  module itself for an `__init__.py`, otherwise its parent. Each dot after the
  first goes up one package. Going above `sentinelops` is reported as a violation.
- **Messages** look like `path:line: importer imports target via '<statement>' -- violates: <rule>`.
  Output is sorted and deterministic, and paths come from `__file__`, so the
  working directory doesn't matter.

**Result on production code:** 29 modules scanned, **0 violations**.

**Limitations:**

- The api evaluation-endpoint exemption for `simulation.ground_truth` is **not**
  implemented. There is no `api/` package, so no endpoint can be identified. The
  test applies the rule with no exemption. The first evaluation endpoint will
  fail T1 and need a reviewed exemption entry.
- Dynamic imports (`importlib.import_module`, `__import__`) and attribute access
  on an imported parent package are not visible to static analysis. Runtime test
  T10 covers those.
- Conflict for a later decision: AI_INVESTIGATOR.md §2 places the graph in
  `investigation` and its tools in `diagnostics` (investigation → diagnostics).
  The §2.2 allow-list does not permit that import. Nothing is affected yet,
  because neither package exists.

---

## 2026-12-04 — M2: move MetricSnapshot to `domain/metric_snapshot.py` (ADR-013 migration)

Structural move; no metric-contract change. Starting state: 934 passed, T1 0
violations, Ruff clean.

**Found before the move:**

- `simulation/metrics/models.py` was unchanged since commit `235a602`. It held
  `validate_metric_values`, `MetricValues` and `MetricSnapshot(Evidence)`
  (`EVIDENCE_TYPE = "MET"`, field `metrics: MetricValues`), importing only
  `domain.evidence`, the standard library and pydantic.
- References:
  - production: `registry.py:11` and `generator.py:26` (`MetricSnapshot`),
    `baseline.py:25` (`MetricValues`, so it moved with the class);
  - tests: `test_metric_snapshot.py:6`, `test_metric_registry.py:9`,
    `test_metric_generator.py:41`.
  - `test_import_boundaries.py:413` names the module only as text inside a fake
    package used by the analyser's self-tests, so it was not changed.

**Changes:**

- `simulation/metrics/models.py` → `domain/metric_snapshot.py` (plain `mv`,
  nothing staged). The only edit is the module docstring (line 1). No re-export
  is left at the old path, which now raises `ModuleNotFoundError`.
- Imports updated from `sentinelops.simulation.metrics.models` to
  `sentinelops.domain.metric_snapshot` in `baseline.py`, `generator.py`,
  `registry.py` and the three metric test files. `ruff check --select I --fix`
  re-sorted the moved import line in 4 files (order only).
- `tests/test_evidence.py` (+7):
  - MET rejects LOG and HC IDs;
  - MET rejects a foreign-incident ID;
  - HC and LOG reject MET IDs;
  - it is domain `Evidence` with `EVIDENCE_TYPE` MET, in the new module;
  - the old module path cannot be imported.
- `tests/test_evidence_mutation_safety.py` (+6): `make_metric_snapshot` added to
  `EVIDENCE_FACTORIES`, so the JSON identity checks and the three
  deep-immutability checks now cover MET. The `wrong-evidence-type` tamper now
  uses "a type other than the evidence's own". For LOG and HC that is still
  `MET`, so their existing cases are unchanged; MET gets `HC`.

**Behaviour unchanged.** A scratch fingerprint script recorded the following
before and after the move, and all 30 output lines are identical:

- MRO, fields, model config, defaults;
- the JSON schema, including the class docstring as its description;
- results and exact error messages for 20 valid and invalid inputs;
- JSON and Python round trips;
- assignment and mapping mutation, both blocked;
- generator output: 125 snapshots, `MET-0001`…`MET-0125`, SHA-256 `e98023dc…`.

**Not changed:** the `metrics` field name, `Mapping[str, int | float]`,
empty-mapping acceptance, metric definitions, baseline values, T1 rules,
ADRs, DOMAIN_MODEL.

**Unresolved architecture issues (for review):**

1. **investigation → diagnostics (found in M1).** AI_INVESTIGATOR.md §2 puts the
   LangGraph graph in `investigation` and the six tools and validator in
   `diagnostics`, so `investigation` must import `diagnostics`. DOMAIN_MODEL §2.2
   (and T1) allow `investigation` to import only `domain` and `evidence`. This
   must be decided before the investigator is implemented. M2 did not change it.
2. **Stale path in architecture documents.** DOMAIN_MODEL §0 (the
   `MetricSnapshot` row) still says the non-conforming `MetricSnapshot` is in
   `simulation/metrics/models.py`. The ADR-013 context describes the
   pre-migration state, which is historically correct. Not edited in M2
   (developer constraint).

---

## 2026-12-04 — M3: domain MetricName and metric registry (ADR-013 migration)

Additive. Starting state: 947 passed, T1 0 violations. No existing file changed.

**Approved vocabulary** (ADR-013 table, DOMAIN_MODEL §5.6), 12 names:

- **Unit, bounds and applicability all documented:** the 3 R1 metrics,
  `db_connection_utilisation`, `db_queries_per_s` and
  `cache_fallback_requests_per_s`.
- **Applicability documented for one kind only;** unit, bounds and the other
  kinds TBD:
  - application: `error_rate`, `latency_p99_ms`;
  - database: `db_connections_active`, `db_connections_max`, `db_connection_wait_ms`.
- **Entirely TBD:** `request_rate_rps`, `latency_p50_ms`, `cache_hit_ratio`,
  `cache_connection_errors_per_s`.

Excluded: CPU and memory (D8), the four D4 metrics, `payment_failure_rate` (Q-M5).

**New files:**

- `domain/metric_name.py`: `MetricName(StrEnum)`, the 12 values in ADR-013
  table order.
- `domain/metric_registry.py`:
  - **Naming:** named `MetricSpec` / `MetricSpecRegistry` so they don't share a
    name with the simulation `MetricDefinition` / `MetricRegistry` before M6.
  - **`Applicability`:** `applicable` / `not_applicable` / `tbd`. TBD is never
    treated as "not applicable".
  - **`MetricBounds`:** frozen; `minimum` / `maximum` are `float | None`. `None`
    means documented as unbounded on that side. Finite only, `min ≤ max`, int
    accepted and stored as float; bool, Decimal and str rejected.
  - **`MetricSpec`:** frozen and hashable. Fields: `name: MetricName`,
    `unit: str | None` (None = TBD, Q-M3), `bounds: MetricBounds | None`
    (None = TBD), `application` / `database` / `cache: Applicability`, and
    `requires_dependency_kind: DependencyKind | None` (D5; only valid when
    application is applicable). Unit and bounds are **required** fields, so TBD
    must be written explicitly as `None`.
    `applicability_for(ServiceKind)` raises `TypeError` for anything else.
  - **`MetricSpecRegistry`:** frozen; `specs` is a tuple sorted into
    `MetricName` declaration order whatever the input order. Duplicates raise
    `DuplicateMetricSpecError`. Methods:
    - `get(name)` returns the spec. It raises `TypeError` for non-strings,
      `UnknownMetricNameError` for a string that isn't a `MetricName` value, and
      `MetricSpecNotFoundError` for a valid name the registry lacks.
    - `names()`, `__contains__`, `__len__`.
    - There is no register or mutate method.
  - **Errors** derive from `MetricSpecRegistryError(DomainError)` and are not
    `KeyError` or `ValueError`.
  - **`METRIC_REGISTRY`:** the 12 approved specs, each commented with its
    document reference.
  - **Validity vs health:** bounds are validity bounds. There is no
    healthy-range field (Q-M7).

**Not changed:** `MetricSnapshot` (still `metrics: Mapping[str, int | float]`,
empty accepted), the simulation registry, loader, JSON, baseline, effects,
generator and scenarios. Nothing uses the new registry yet; that is M4/M5.

---

## 2026-12-04 — M4: metric validation and registry integration (ADR-013 migration)

Developer-approved decisions recorded first: ADR-013 D10–D18 (Q-M2, Q-M3 lower
bounds, Q-M4, Q-M5, Q-M6, Q-M8, issues A–D) and the Q-M7 direction, in
ADR-013 and DOMAIN_MODEL §5.6. Starting state: `main` at `cc76943`, clean, in
sync with `origin/main`; 1034 passed; Ruff clean. Tests were written before the
implementation (see TEST_RESULTS).

**Domain (snapshot-only rules, D17):**

- `domain/metric_registry.py`:
  - `MetricSpec.bounds` is now required (`MetricBounds`, never `None`).
  - New field `whole_number: bool` (strict, default `False`).
  - Every one of the 12 specs has `minimum = 0` (D11, issue D). The exception is
    `db_connections_max`, which has `minimum = 1`, the whole-number form of "> 0" (D14).
  - `db_connections_active` and `db_connections_max` are `whole_number=True`.
  - No units or upper bounds were added. Only `db_connection_utilisation` has a maximum (1).
  - The helper `_tbd_spec` was renamed `_unit_tbd_spec`, because bounds are no longer TBD.
- `domain/metric_snapshot.py` (rewritten):
  - The field is now `values: Mapping[MetricName, float]`; `metrics` no longer exists.
  - `PlainValidator(validate_metric_values)`:
    - mapping required, non-empty;
    - keys must be `str`, either `MetricName` members or exact values;
    - values must be `int` or `float`, and not `bool`, `str`, `Decimal`, NaN or ±inf;
    - an `int` too large for a float is rejected as non-finite;
    - values are stored as `float`;
    - each value must lie within the registry bounds, and be a whole number where required;
    - D6 rules: p50 ≤ p99; active ≤ max; utilisation equals active / max within 1e-9.
  - The result is a `MappingProxyType` with keys in `MetricName` declaration order, whatever the input order.
  - `PlainSerializer` emits `{name.value: float}`.
  - Errors are `ValueError`, which Pydantic surfaces as `ValidationError`, matching the existing convention.
- `domain/errors.py`: new `MetricApplicabilityError(DomainError)` carrying
  `service_id` and `metric_names`, with three subclasses: `UnknownMetricServiceError`,
  `UnexpectedMetricsError` and `MissingApplicableMetricsError`. None of them is a `ValueError`.

**Evidence (topology-aware rules, D10, D5, D7, D17), `evidence/validation.py`:**

- `applicable_metric_names(service_id, topology)` returns the specs that are
  `APPLICABLE` for the service's kind. If a spec has `requires_dependency_kind`,
  the service also needs an outgoing dependency of that kind (D5).
  - TBD and `NOT_APPLICABLE` never apply.
  - The result is in declaration order and may be empty.
  - In the approved topology:
    - order-service and inventory-service: `error_rate`, `latency_p99_ms`, `cache_fallback_requests_per_s`;
    - payment-service: `error_rate`, `latency_p99_ms`;
    - database: the five `db_*` metrics;
    - redis-cache: none.
- `validate_metric_names_for_service(service_id, names, topology)` checks, in order:
  unknown service, then unexpected names (TBD cells and names outside `MetricName`
  included), then missing names.
- `validate_metric_snapshot_topology(snapshot, topology)` applies it to a
  snapshot. It raises `TypeError` for anything that isn't a snapshot or a topology.

**Simulation (D15, D16, D18):**

- `simulation/metrics/baseline.py`:
  - Inner mappings use the domain `MetricValues`.
  - `validate_against(topology)` replaces `validate_against(registry)`. It
    checks every baseline service that is in the topology against
    `validate_metric_names_for_service`.
  - `DEFAULT_HEALTHY_BASELINE` is now `healthy-baseline-v2`, with the approved
    values and no `redis-cache` entry. Both the module docstring and the inline
    comments state that the values are designed, not measured.
- `simulation/metrics/effects.py`:
  - `metric_name` is a `MetricName`. Non-strings are rejected first, because
    Pydantic's lax enum validation decodes `bytes` (the BUG-001 pattern).
  - `value` is stored as `float`.
- `simulation/metrics/generator.py`:
  - The `registry` parameter is removed.
  - Only services with at least one applicable metric get snapshots (D16).
  - Missing baseline services are still checked, and the whole baseline is
    checked with `validate_against(topology)`.
  - Effects on a topology service with no snapshots raise `UnknownEffectTargetError`.
  - The evidence ID budget counts only the services that get snapshots.
  - Each snapshot passes the model rules and then `validate_metric_snapshot_topology`.
  - `MissingMetricDefinitionsError` is removed.
  - Order (timestamp, then service ID) and the single MET counter are unchanged.
- `simulation/metrics/registry.py`: `validate_snapshot()` and its
  `MetricSnapshot` import are removed. The module docstring marks it as unused
  until it is retired in M6. The loader, the definitions and both JSON copies are
  unchanged (issue C).

**Tests changed (approved contract changes, not weakening):**

- `test_metric_snapshot.py` was rewritten.
- `test_metric_snapshot_topology.py` is new.
- `test_metric_spec_registry.py`: the approved table now includes D11 and D14,
  and new metadata tests were added.
- `test_metric_baseline.py` was rewritten for v2.
- `test_metric_effects.py` and `test_metric_generator.py` were updated:
  - no `registry` argument;
  - 4 reporting services;
  - effects now respect D6. Changing active connections alone is now rejected.
- `test_metric_registry.py`: 6 `validate_snapshot` tests were replaced by 1
  test asserting the method is gone.
- `test_evidence.py` and `test_evidence_mutation_safety.py`: the MET factories use `values`.

**Generator output changes, and the changes are intended.** Healthy run over the
approved topology, 10:00–12:00, 5-minute interval:

- 100 snapshots instead of 125, IDs `MET-0001`…`MET-0100`.
- The (timestamp, service) sequence is exactly the old one with the
  `redis-cache` rows removed; this was checked by hash.
- Metric names and values follow v2.
- SHA-256 over the newline-joined `model_dump_json()`: `7c43e271…` before,
  `c5fd56ea…` after. It is identical across two runs.

**Consequence for M7 (scenario effects):** D6 makes database effects
change `db_connections_active` and `db_connection_utilisation` together; an
effect on one alone fails snapshot validation.

**Not changed:** T1 rules, the import boundaries, other evidence models,
scenarios, the simulation loader and JSON, PROJECT_OVERVIEW.md.

**Open:** Q-M1 (22 TBD applicability cells); the rest of Q-M3 (units for 9
metrics, upper bounds); Q-M7 (healthy ranges); T2. The investigation →
diagnostics import conflict (AI_INVESTIGATOR §2 against DOMAIN_MODEL §2.2) is
still undecided and is not affected by M4.

---

## 2026-12-04 — M4 audit fixes (before the M4 commit)

A read-only audit of the uncommitted M4 diff found no critical issues. The
developer approved targeted fixes. Starting state: 1205 passed. Regression
tests were written first: **12 failed, 355 passed** across the 5 affected test
files before the fixes.

**Code:**

- **M1** `simulation/metrics/effects.py`, `_require_metric_value`:
  - `float(value)` is now inside `try/except OverflowError`, which raises
    `ValueError("effect value must be finite")`.
  - The finite and non-negative checks now run on the converted float.
  - `MetricEffect(value=10**400)` now raises a `ValidationError`, not a raw
    `OverflowError`. This was introduced in M4, when effect values started being
    converted to float.
- **M2** No model change, by developer decision. The model keeps `-0.0`, and
  DOMAIN_MODEL §6.5 assigns normalisation to canonical serialization.
  Canonical serialization doesn't exist yet, so its test is **deferred** and
  recorded in §6.5. A test now pins the model behaviour: `-0.0` is kept and
  compares equal to `0.0`.
- **L5** `evidence/validation.py`:
  - `applicable_metric_names` requires `service_id: str`; anything else raises `TypeError`.
  - `validate_metric_names_for_service` requires an iterable of `str` (helper
    `_metric_name_set`). A bare `str`, `bytes` or `bytearray`, non-iterables and
    non-`str` items raise `TypeError`.
  - Valid calls behave as before.
  - `TypeError` matches the existing guards (`topology must be a ServiceTopology`).
- **L6** `simulation/metrics/baseline.py`: `validate_against(topology)` again
  rejects baseline services that aren't in the topology, raising
  `UnknownMetricServiceError` with `metric_names == ()`.
  - The old registry-based contract rejected unregistered services; M4 had made
    it ignore them.
  - The generator no longer calls `validate_against`. It checks each
    *topology* service that has a baseline entry with
    `validate_metric_names_for_service`. So it still ignores baseline entries
    outside a smaller topology, as it did before M4, and it still rejects an
    entry for a service with no applicable metrics.
- **L4** generator docstring:
  - Input structure is checked up front.
  - Effect values are checked when each snapshot is built.
  - No partial result is ever returned.
  - Baseline entries outside the topology are ignored by the generator.
- **L2** comments: `domain/metric_name.py` now says `payment_failure_rate` was
  dropped by D13; `domain/metric_registry.py` says the D5 condition is checked in M4.

**Docs (L1, L3):**

- "Uncommitted" wording removed from DOMAIN_MODEL (header, §0 row, R14) and
  ADR-013 (index row, status table).
- The DOMAIN_MODEL §0 heading no longer carries a date. Its text now says rows
  were verified at `13c5229` unless a row gives a later date.
- AI_INVESTIGATOR §5.2 (tool 4) and Q5 no longer say `MetricSnapshot` is not implemented.
- PROJECT_OVERVIEW "Current Status" was rewritten without a date in the
  heading. It points to TEST_RESULTS for dated results.
- The ADR-013 context line "uncommitted work from 2026-12-03/04" is historical
  and was kept.

**Tests added:**

- effects: `10**400` raises a `ValidationError`; `10**300` is accepted.
- snapshot: unknown metric keys in JSON input (4 cases), and the `-0.0` pin.
- topology validator: non-`str` service IDs (4 cases, both functions); invalid
  name collections (6 cases); accepted iterables (list, iterator, frozenset,
  dict keys); `UnknownMetricServiceError.metric_names == ()` from both functions.
- baseline: unknown service rejected; known-only baseline accepted.
- baseline coverage: expected services are now derived from the topology and
  `METRIC_REGISTRY` by a test-local helper that doesn't use
  `evidence/validation.py`, plus a test that services without metrics are absent (L8).
- The old test `test_validate_against_ignores_services_outside_topology` was
  replaced by its opposite, as approved under L6.

**Deferred, unchanged by decision:**

- duplicated numeric validation in `effects.py` and `metric_snapshot.py`;
- the simulation `MetricRegistry.validate()` method (to M6, D18);
- the `-0.0` canonical-serialization test (sealed store milestone).

---

## 2026-12-05 — M5: final metric semantics and T2 schema leakage test (ADR-013 migration)

Starting point: M4 committed as `7cf9c7e`, 1226 tests passing. Every step was
reviewed by the developer before the next one began.

**Step 1, D15 reconciliation (decision, no code).**

- A read-only derivation showed that v2's `db_queries_per_s = 163.2` was
  internally inconsistent:
  - it counted all order requests at the database but none of order's cache misses;
  - it counted only cache misses for inventory, although E5's request share is 1.00;
  - it applied the miss rate to all 72 inventory requests, although only 90 %
    use the cache (E6 share 0.90).
- The documents allowed two consistent readings: B (248.88) and C (136.08).
  I stopped and asked.
- The developer approved reading B (D22): a cache read is an additional read
  on the cache path, a miss adds one database read, and one access is one query.
  - order 120 + 120 × 0.40 × 0.30 = 134.4
  - payment 36
  - inventory 72 + 72 × 0.90 × 0.10 = 78.48
  - **total 248.88 queries/s**
  - A full cache outage adds the lost hits: +91.92, for 340.8 in total.

**Step 2, decisions recorded (docs only).** D19–D25 were added to ADR-013 and
DOMAIN_MODEL (§3.2, §3.3, §3.4, §5.4.1, §5.6, §6.2, R14). After review, six
wording corrections were applied, including that M5 was "scheduled", not
"implemented", at that point.

**Stage 1, registry metadata** (`domain/metric_registry.py`):

- Units for all 12 metrics (D20). The three R1 units are unchanged.
- Maximum 1 for `error_rate` and `cache_hit_ratio`, joining `db_connection_utilisation`.
- All 17 "not applicable" cells of D19.
- The `_unit_tbd_spec` helper, which defaulted cells to TBD, was removed. Every
  spec now states each value explicitly.
- The seven cells D19 makes applicable were moved to Stage 2, with developer
  approval: D10 would otherwise have made the v2 baseline and every generated
  snapshot invalid.
- Tests first: 21 failed before the change.

**Stage 2, applicability and `healthy-baseline-v3`:**

- **Registry:**
  - Applicable: `request_rate_rps`, `latency_p50_ms`, `cache_hit_ratio`,
    `cache_connection_errors_per_s` on application services; `latency_p99_ms` on `database`.
  - The two cache metrics carry `requires_dependency_kind=CACHE` (D21), the
    same rule as the fallback metric (D5). No cell is TBD.
  - The `_TBD` alias is gone; `Applicability.TBD` stays for future metrics.
- **`simulation/metrics/baseline.py`:** `healthy-baseline-v3` as in DOMAIN_MODEL
  §5.6, with the D22 arithmetic as a comment.
  - No `redis-cache` entry, no payment cache metrics, no database p50.
- **Generator:** no code change. It derives each service's metric set from the
  registry and the topology.
- **Tests first:** 59 failed before the change.
- **Six existing tests hard-coded the old payment or database metric sets, or
  163.2.** Each was updated to the new sets and still checks the same thing.
- **`test_metric_snapshot.py` keeps 163.2 as a sample value:** those tests are
  snapshot-only and don't involve the baseline.

**T2** (`tests/test_schema_label_leakage.py`, new, 91 tests), as in D25:

- **Coverage:** `LogEvent`, `HealthCheckResult`, `MetricSnapshot`, `Incident`,
  `ServiceTopology`, `Service` and `Dependency`, each in validation and
  serialization mode.
- **Walker:**
  - recursive over every nested dict and list;
  - field names from `properties` and `required`, plus mapping keys pinned by
    `propertyNames`;
  - enum and const values;
  - exact matching only.
- **Discovery test:** every `Evidence` subclass in `sentinelops.domain` must be covered.
- **Sync test:** `FaultCategory` values must equal the test's list.
- **Self-tests:** 9 leaky models, and each of the 12 forbidden names and 14
  forbidden values on its own.
- **Negative controls:** `database`, `error_type`, `cache_hit_ratio`,
  `controller`, `seed_bank`, `roles_total` and others pass.
- **Mutation check on scratch copies:** no recursion → 22 failures; substring
  matching → 2; skipping the extra-fields check → 2.

**Close-out documentation:**

- **Status lines updated** in DOMAIN_MODEL (header, §0 metric and isolation
  rows, §5.6 note, R14), ADR-013 (index, status, M5 row), AI_INVESTIGATOR Q5
  and PROJECT_OVERVIEW.

**Results:**

- 1372 passed.
- Generator: 100 snapshots, `MET-0001` to `MET-0100`, fingerprint
  `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6`.
- Details in TEST_RESULTS.

**Remaining limitations and deferred items:**

- **T2 checks schema shape only.** Free-form content (`LogEvent.message`,
  `attributes` keys and values, `HealthCheckResult.detail`) needs T3 and T9. Schema
  inspection does not prevent prompt injection.
- **Tool output models** must be added to T2's covered list when the
  diagnostic tools are built.
- **Role and outcome values** are written into the test until `GroundTruth`
  and its enums exist; then sync tests should be added.
- **Q-M7 healthy ranges** are deferred to evidence validation (D24).
- **Query rate to active connections** is undefined; it is decided in M7 and is
  needed by T7.2.
- **M6 still pending:** retiring the simulation registry, loader and JSON.
- **Carried over from M4:** duplicated numeric validation in effects and
  snapshot, and the `-0.0` canonical-serialization test.

---

## 2026-12-05 — M6: retire the legacy simulation metric definitions (ADR-013 migration)

Starting point: M5 committed as `646523a`, 1372 tests passing. Each stage was
reviewed by the developer before the next one began.

**Stage 1, inventory (read-only):**

- **Scope:** M6 retires the old metric definitions system in
  `simulation/metrics/`. It is not a scenario change: the scenario modules in
  `simulation/scenarios/` stay as they are.
- **Callers:** no production code imported the legacy `MetricDefinition`,
  `MetricRegistry` or `load_metric_definitions`. They were used only by each
  other and by their own three test files.
- **Data files:** no code read either `metric_definitions.json` copy or the
  package `scenario.json`. The only JSON reader is the scenario loader, which
  takes an explicit directory. `pyproject.toml` declares no package data.
- **Responsibility map:**
  - names, units and bounds → `MetricName`, `MetricSpec` and `MetricBounds`;
  - per-service-ID applicability → per-kind applicability plus the
    cache-dependency rule (D5, D7, D21);
  - duplicates and lookup → `MetricSpecRegistry`;
  - `register_many` atomicity and sealing → not needed, because the domain
    registry is immutable and built in one step;
  - value and completeness validation → `MetricSnapshot` rules and
    `validate_metric_names_for_service` (D10);
  - JSON loading → dropped by design (D2 keeps metric metadata in Python;
    "Option B" was rejected).
- **Result:** nothing needed migrating, so Stage 2 (migrating callers) was
  merged into Stage 3 with developer approval.

**Stages 2 and 3, guard tests and retirement:**

- **Guard tests first:** new `tests/test_legacy_metric_retirement.py`, 16 tests.
  Before the deletion: 14 failed and the 2 sanity checks passed.
- **Paths:** all come from the test file's own location, so the tests don't
  depend on the working directory.
- **The 3 retired modules** are checked three ways:
  - the source file and package directory are absent;
  - `find_spec` in a fresh interpreter, run from a temporary directory, finds
    no module (no `sys.modules` cache is involved);
  - an in-process import fails after any cached entry is dropped.
- **No `metric_definitions.json` anywhere** in the repository, untracked files
  included. The top-level `simulation/metrics/` directory is gone.
- **One canonical scenario fixture per scenario:**
  - every `scenario.json` is under the top-level `simulation/scenarios/`;
  - none is under `backend/`;
  - the canonical fixture exists;
  - scenario IDs are unique.
- **Sanity checks:** the derived paths point at this repository, and the same
  fresh-interpreter setup still finds the live `generator` module.
- **Nine files deleted** (with plain `rm`, so nothing was staged):
  - `simulation/metrics/definitions.py`, `registry.py`, `loader.py` and
    `metric_definitions.json` under `backend/src/sentinelops/`;
  - the top-level `simulation/metrics/metric_definitions.json`;
  - the package `simulation/scenarios/database_connection_exhaustion/scenario.json`;
  - `tests/test_metric_definition.py` (22), `test_metric_definition_loader.py`
    (14) and `test_metric_registry.py` (30): 66 tests, which exercised only the
    retired code.
- **Empty directories removed:** the top-level `simulation/metrics/` and the
  package `scenarios/database_connection_exhaustion/`.
- **Fix to my own test:** the first run after the deletion had 1 failure. The
  test assumed the scenario ID equals the directory name; the real ID is
  `database-connection-exhaustion-01`. The test now checks the canonical
  fixture path instead.
- **Unchanged, confirmed by `git diff`:**
  - `domain/`, `evidence/` and the `simulation/scenarios/*.py` modules;
  - `baseline.py`, `generator.py` and `effects.py`;
  - the canonical top-level `scenario.json`.

**Stage 4, documentation:**

- **Status lines updated:**
  - ADR-013: index, status table, M6 row, and notes on D9 and D18.
  - DOMAIN_MODEL: §0 metric row and R14.
  - PROJECT_OVERVIEW.
- **History kept:** context sections and earlier journal entries that mention
  the retired files are unchanged.

**Results:**

- 1322 passed (1372 − 66 + 16).
- The fingerprint is unchanged.
- Details in TEST_RESULTS.

**Remaining and deferred:**

- **Wheels:** a built wheel no longer contains a scenario fixture. No code
  reads one, and fixtures are documented to live in the top-level `simulation/`.
- **File-system walk:** the retirement guard walks the file system, not Git, so a
  stray untracked copy in a local checkout also fails the test. This is intended.
- **`simulation/ground_truth/`** is an empty, untracked directory from
  2026-12-03, unrelated to M6, and left untouched.
- **Next milestone:** M7, scenario fault parameters, including the query-rate
  to active-connections relationship.
- **Still deferred:** Q-M7, T3 and T9, adding tool outputs to T2, duplicated
  numeric validation, and the `-0.0` serialization test.

---

## 2026-12-05 — M7 Stage 2: scenario configuration schema and resolver (ADR-013 D26–D31)

Starting point: M6 committed as `bdafb88`, 1322 tests passing. M7 Stage 1
(read-only inspection) was approved with decisions A1–A12, recorded as ADR-013
D26–D31.

**What was built:**

- **`simulation/scenarios/config.py`** (new):
  - **Input models:** `EdgeOverride` (any of request share, timeout and cache
    hit ratio; at least one; explicit `null` rejected), `ResourcesOverride`,
    `FallbackProtection`, `RedisOutageFault`.
  - **Resolved value models:** `EdgeConfig` (caller, callee, kind and the three
    values; a hit ratio only on cache edges) and `Resources`.
  - **Edge IDs:** `EdgeId` E1–E7; non-string keys are rejected (the BUG-001 pattern).
  - **Profile:** `PROPAGATION_PROFILE_V1`, named `propagation-profile-v1`: the
    DOMAIN_MODEL §3.2 table and `db_connections_max` 100. It has no fallback
    protection and no fault.
  - **Error class:** `ScenarioConfigurationError` (ADR-004 R1).
  - **Number checks:** every number is a finite int or float. `bool`, `str`,
    `Decimal`, NaN, ±inf and ints too large for a float are rejected.
  - **Ranges:** share and hit ratio in [0, 1]; timeout > 0; ceiling in (0, 1);
    failing fraction in (0, 1]; `db_connections_max` a strict int ≥ 1.
- **`simulation/scenarios/models.py`:** `ScenarioDefinition` gains optional
  `baseline_profile` (default `propagation-profile-v1`; an unknown name is
  rejected), `edges`, `resources`, `fallback_protection` and `fault`. New
  checks, in the shared `validate_fault_settings`:
  - a fault only for `redis_outage`;
  - fallback protection only for `redis_outage`; a scenario file of another
    category may not even contain a disabled block;
  - the fault start in `[window_start, window_end)` and its end ≤ `window_end`;
  - `edges` must be omitted rather than empty.
- **`simulation/scenarios/resolver.py`** (new):
  - **`ResolvedScenarioConfig`:** profile name, category, window, all 7 edges,
    resources, fallback protection (disabled unless enabled) and fault (with an
    explicit end, or `None`). All fields are required, and it re-checks the
    shared rules.
  - **`resolve_scenario_config`:**
    - merges the profile and the overrides field by field;
    - fills a missing fault end with `window_end`;
    - turns a `ValidationError` (for example a hit ratio on a non-cache edge)
      into a `ScenarioConfigurationError`;
    - never clamps.
- **`simulation/ground_truth.py`** (new):
  - **`PropagationRecord`:** E6 and E7 records only, each with fallback
    requests/s and added queries/s. Also total added queries/s (must equal the
    sum within 1e-9), added active connections (strict int ≥ 0), peak
    utilisation in [0, 1], and the optional ceiling. A peak above the ceiling
    is rejected.
  - **`GroundTruth`** itself is not implemented (D28). This module is its
    future home (ADR-003).

**One change during implementation:**

- I first required a fault for every `redis_outage` scenario.
- That rejected the scenarios in 9 existing `test_scenario_registry.py` tests.
  Those tests use `redis_outage` without parameters, and the rule was not part
  of the approved decisions.
- I removed the rule instead of changing the tests. A fault is optional at this
  stage.

**Not changed:**

- Generator, effects and healthy baseline.
- The database-exhaustion fixture, checked against a literal copy of its content.
- Metric contract, evidence models and the T2 leakage contract.
- `ResolvedScenarioConfig` and `PropagationRecord` are simulation-side only. T1
  already keeps diagnostics from importing them.

**Not done in this stage:**

- **Deferred to Stage 3:**
  - propagation arithmetic, including Little's law (D26);
  - the redis outage effects and the protected fixture;
  - the check that a profile matches the healthy baseline it is used with.
- **Deferred beyond M7:** DB and caller latency, logs, health checks,
  thresholds and the cascade.

**Tests:** `tests/test_scenario_config.py`, 151 tests. Mutation check on scratch
copies (since deleted). Each broken version was caught:

| Broken version | Failures |
|---|---|
| finite check removed | 2 |
| empty override allowed | 1 |
| enabled protection without a ceiling | 1 |
| hit ratio on a non-cache edge | 5 |
| fault window check removed | 2 |
| overrides ignored | 13 |
| fault end not filled | 24 |
| record ceiling check removed | 1 |
| profile value drift (E7 share 0.45) | 2 |

**Result:** 1473 passed (1322 + 151). The generator fingerprint is unchanged.

---

## 2026-12-05 — M7 Stage 2 review corrections

An independent review of Stage 2 found two mandatory gaps. Both were confirmed
in a read-only check before fixing:

- a duplicate JSON key was silently accepted, with the last value winning;
- `ResolvedScenarioConfig` built directly accepted an unknown profile name and
  an edge with a changed callee.

**Correction 1, duplicate JSON keys** (`simulation/scenarios/loader.py`):

- **Check:** new `check_no_duplicate_keys(raw_json)` parses with
  `object_pairs_hook`, keeping every key/value pair, then walks the tree. The
  first repeated key raises `DuplicateJsonKeyError` (a `ValueError`) naming the
  key and its JSON path, for example `duplicate key 'timeout_ms' at $.edges.E7`.
- **Order:** the loader runs the check before `ScenarioDefinition.model_validate_json`.
- **Validation unchanged:** fixtures are still validated from the raw text in
  Pydantic's strict JSON mode, so datetime strings and every other rule behave
  as before.
- **Errors:** the caught exceptions are listed explicitly (added:
  `json.JSONDecodeError`, `DuplicateJsonKeyError`). They become the existing
  `ScenarioFixtureError("Failed to load scenario fixture '<path>': ...")`.
- **Unchanged behaviour:** registration is still all-or-nothing, and fixture
  order is still sorted.

**Correction 2, `ResolvedScenarioConfig` invariants:**

- **`config.py`:**
  - new `EdgeEndpoints` model and `APPROVED_EDGE_ENDPOINTS`, a read-only map from
    E1–E7 to caller, callee and kind. It is the single production definition.
  - `PROPAGATION_PROFILE_V1` is now built from it with `_profile_edge`. The
    numeric values are unchanged, and the literal §3.2 table test still passes.
  - `require_all_edges` now also checks each edge's caller, callee and kind
    against the approved map, for both profiles and resolved configs.
  - Keys outside E1–E7 already fail `EdgeId` validation.
- **`models.py`:** new shared `validate_scenario_window` (non-empty, at most 6
  hours), used by `ScenarioDefinition` and `ResolvedScenarioConfig`. Same rule
  and messages as before.
- **`resolver.py`:** `ResolvedScenarioConfig.profile` must name a known profile
  (`known_profile_name`), and the window check enforces the 6-hour limit.
- **Unchanged rules:** fault and fallback rules, and cache hit ratios only on
  cache edges.

**Why not use the domain `ServiceTopology`:** no production module defines the
approved topology; only the test fixture `conftest.py` does. Tests check that
`APPROVED_EDGE_ENDPOINTS` equals that fixture's dependencies, so the two cannot
drift apart silently.

**Tests:** additions only, no existing test changed.

- **`test_scenario_loader.py`:** +12 tests.
  - duplicate key at the top level, also with the same value;
  - inside `fallback_protection` and `resources`;
  - a duplicate edge ID;
  - inside an edge override and inside `fault`;
  - for each: the file path, key and JSON path are in the message, and the
    cause is `DuplicateJsonKeyError`;
  - a configured fixture still loads;
  - no partial registration with valid fixtures present;
  - paths inside arrays;
  - equal keys in different objects are accepted;
  - malformed JSON is still a load error.
- **`test_scenario_config.py`:** +40 tests.
  - unknown or malformed profile;
  - an unexpected E8 edge, and each missing edge;
  - wrong source, wrong target or wrong kind;
  - a non-cache edge turned into a cache edge;
  - a cache edge moved to another caller, and swapped E6/E7;
  - a hit ratio on E1–E5, and a cache edge without a hit ratio;
  - a window over 6 hours, empty or reversed, and exactly 6 hours accepted;
  - fault and fallback rules still enforced;
  - a profile with wrong endpoints rejected;
  - the endpoint map is read-only and matches the approved topology;
  - resolver output passes direct construction.

**Mutation check** (scratch copies with each correction reverted, since
deleted): every reverted correction was caught.

| Reverted correction | Failures |
|---|---|
| duplicate check not called | 9 |
| duplicates never detected | 9 |
| resolved profile name unchecked | 2 |
| endpoint check removed | 7 |
| 6-hour limit dropped | 5 |

**Not changed:**

- The database-exhaustion fixture.
- `domain/`, `evidence/` and `simulation/metrics/`.
- The T2 leakage test.
- No Stage 3 work.

---

## 2026-12-05 — M7 Stage 3: redis outage propagation (ADR-013 G1–G7)

Starting point: Stage 2 and its review corrections (uncommitted), 1525 tests
passing, healthy fingerprint `6d1b1f26…`. The developer approved G1–G7 with
clarifications, recorded in ADR-013. The Stage 3 proposal text itself was not
in the journals; the record is built from the approval's clarifications.

**`simulation/propagation.py`** (new):

- **`compute_redis_outage_propagation(config, baseline)`** returns
  `RedisOutagePropagation(effects, record)`:
  - `effects`: nine generic `MetricEffect`s (database `db_connections_active`,
    `db_connection_utilisation`, `db_queries_per_s`; on order-service and
    inventory-service `cache_hit_ratio`, `cache_connection_errors_per_s`,
    `cache_fallback_requests_per_s`), ordered by service ID, then
    `MetricName` order. No category or scenario label;
  - `record`: the Stage 2 `PropagationRecord`.
- **Order of checks:** argument types (`TypeError`); category is
  `redis_outage`; a fault is present (G4); the baseline matches the
  configuration (G5); the pool limit (G6); the enabled ceiling. Every
  failure is a `ScenarioConfigurationError`, and nothing is clamped.
- **`validate_baseline_matches_config(config, baseline)`** (G5), exact
  fractions, no tolerance:
  - request rates derived along sync_rpc edges (payment 36 = 120 × 0.30,
    inventory 72 = 120 × 0.60); the entry point's rate comes from the baseline;
  - each cache caller's hit ratio equals its edge's, and its fallback and
    cache-error rates are 0;
  - `db_connections_max` equals the resolved resources;
  - `db_queries_per_s` equals the D22 total (248.88), and is positive.
- **Arithmetic (G7):** `Fraction(repr(x))` for every configuration and
  baseline float, so 0.30 is exactly 3/10; floats only at the model boundary.
- **G3:** `end_at = None` when the fault ends at `window_end`, otherwise the
  fault's own end.
- **No numeric constants:** every number comes from the configuration or the
  baseline. The existing scan for the literal 0.85 still passes.

**Fixture:** `simulation/scenarios/redis_outage_protected_fallback/scenario.json`,
`redis-outage-protected-fallback-01`, seed 1042, 10:00–12:00 UTC, fault from
10:30 to the window end, failing fraction 1.0, ceiling 0.85 (D29). Edges and
resources use the profile. Severity `sev3` and reporter `order-service` are my
choices; D29 does not fix them.

**Full-outage result:** E7 48.0 / 33.6, E6 64.8 / 58.32, +91.92 queries/s
(340.8 total), `ceil(91.92 × 35 / 248.88) = 13` added connections, 48 active,
utilisation 0.48 ≤ 0.85.

**Other changes:**

- `tests/test_scenario_loader.py`: the real-directory test now expects two
  scenarios, in sorted order, with their seeds.
- `simulation/scenarios/models.py`: docstring of `validate_fault_settings`
  now points to G4. No rule changed.

**Tests:** `tests/test_propagation.py`, 60 tests. Expected values are written
literally. They cover the full and partial outages (G1, G2), exact values where
floats would drift (G7), the final sample at `window_end` and why a half-open
end would drop it (G3), missing fault and other categories (G4), every baseline
and override mismatch including a 1e-7 difference (G5), the pool limit at 48/48,
40 and 49 (G6), the ceiling at 0.47 and 0.48, the fixture content, the whole
pipeline from fixture to snapshots, and output identical across hash seeds.

**My own test mistakes, fixed before the final run:**

- I assumed `72 × 0.90 × 0.90` drifts in float; it doesn't. The G7 guard test
  now uses three products that do drift (33.6, 16.8, 0.525).
- My first mutation harness put the scratch `src` on `PYTHONPATH`, but
  pytest's `pythonpath = ["src"]` put the real `src` first, so every mutant
  "passed". The harness now mirrors the repository layout in scratch, and a
  sanity test confirmed the copy is the code under test.

**Not changed:** the database-exhaustion fixture, the generator and effects,
the healthy baseline, `domain/`, `evidence/`, T1 and T2.

**Out of scope (unchanged):** `GroundTruth`, `SimulationOutput`, logs, health
checks, noise, the cascade, latency effects, T7 (Stage 4).

---

## 2026-12-06 — M7 Stage 3 close-out audit and documentation synchronisation

Documentation only. Starting point: M7 Stages 2 and 3 uncommitted on `main` at
`bdafb88`, approved after source review.

**Close-out audit (read-only, no files modified):**

- **G1–G7 checked against `simulation/propagation.py`.** Each decision matches
  the code.
- **One implemented constraint was not in the ADR's list of implementation
  choices:** a caller with a cache edge but no database edge is rejected.
- **Healthy baseline guarantees.** `HealthyBaseline` validates each service with
  the domain `MetricValues`, which enforces:
  - whole-number `db_connections_active` and `db_connections_max`, with max ≥ 1;
  - active ≤ max;
  - `|utilisation − active / max| ≤ 1e-9`.
- **Baseline test coverage.** Baseline-level tests cover a fractional active
  count and active above max. A fractional maximum and a utilisation mismatch
  are covered by the snapshot tests, which use the same validator, not by a
  baseline-level test.
- **Fixtures.** The database-exhaustion fixture is identical to HEAD. The redis
  fixture matches D29.
- **Reproduced results.** 1585 tests, Ruff, and the three fingerprints (see
  TEST_RESULTS). The 15 Stage 3 mutation runs were not re-run.

**Documentation changes:**

- `engineering/ARCHITECTURE_DECISIONS.md` (ADR-013):
  - D26 status now says it was implemented in M7 Stage 3.
  - The missing cache-edge-without-database-edge constraint is added to the
    implementation-choices list.
  - The M7 migration row now records Stages 2 and 3 as implemented, Stage 4
    not started, and the deferred items.
  - G1–G7 and all other decisions are unchanged.
- `docs/architecture/DOMAIN_MODEL.md`:
  - Header references D26–D31 and G1–G7 and states which parts of the simulator
    exist.
  - Amendment table rows added for D26, D27–D31 and G1–G7.
  - §0: the single "Simulator, scenarios, `GroundTruth`, T5–T7" row is replaced
    by verified rows. T5 and T6 are recorded as **partial**: the static scan
    covers the three metric-generation modules only, and the hash-seed tests
    cover generator and propagation output, not canonical serialization.
  - §3.2: the D26 Little's-law mapping replaces "decided with … M7".
  - §3.2.1: a note marks the JSON as a historical sketch and tabulates the
    differences from the implemented D27 schema (`propagation-profile-v1`,
    `resources`, `fault`, no `health_thresholds`, duplicate-key rejection,
    ceiling checked at propagation time).
  - No contract, topology, propagation semantics, root cause or isolation rule
    changed.
- `engineering/PROJECT_OVERVIEW.md`: status now shows M7 Stages 2 and 3
  implemented and uncommitted, Stage 4 not started, 1585 tests. New implemented
  items for scenario configuration and redis outage propagation. "Not
  implemented" now lists T7, other categories, latency, the cascade, full
  `GroundTruth` and `SimulationOutput`. Goals and scope unchanged.
- `engineering/INTERVIEW_NOTES.md`: Stage 3 section covering fallback versus
  added queries, Little's law, `Fraction` arithmetic, the baseline/config check,
  pool-exhaustion rejection, hidden record versus observable effects, and
  determinism and mutation testing, with assumptions and limitations.
- `engineering/DAILY_PROGRESS.md`, `engineering/TEST_RESULTS.md`: entries for
  this date.

**Not changed:** Python source, tests, fixtures, schemas, `AI_INVESTIGATOR.md`.
No Stage 4 work.

---

## 2026-12-06 — M7 Stage 4: T7 protected redis fallback acceptance tests

Test-only, as decided in the approved Stage 4 plan. Starting point: M7 Stages
2 and 3 uncommitted on `main` at `bdafb88`; 1585 tests passing.

**Decisions applied (Stage 4 plan, approved 2026-12-06):**

1. Test-only. No production runner and no `SimulationOutput` (D28 still defers it).
2. The incident ID comes from `generate_incident_id(scenario_id, seed)`
   (DOMAIN_MODEL §5.3). For the fixture that is `INC-AB4B24`. The existing
   fingerprints keep `INC-A1B2C3`.
3. Pre-incident samples are the samples inside the window before the resolved
   `fault.start_at`. Using the hidden fault start is legitimate in a test with
   ground-truth access; it does not settle D24 question 4.
4. A narrow content-leakage check on the observable snapshots.
5. Record-versus-observation consistency checks.
6. The T5 static scan is **not** extended. It is recorded as a follow-up.
7. M7 is complete after Stage 4, with T7.3 deferred under D31.
8. The new file is `backend/tests/test_protected_fallback_t7.py`.

**`tests/test_protected_fallback_t7.py`** (new, 20 tests):

- **Purpose.** This is the spec-named T7 acceptance test. `test_propagation.py`
  (Stage 3) checks arithmetic and exact values at chosen times. T7 checks the
  §3.5 properties over **every** sample of the run built from the real fixture,
  through the loader, resolver, propagation and generator. Nothing about the
  scenario is written into the tests: the ceiling and fault start come from the
  resolved configuration, and callers come from the topology.
- **Sample sets:**
  - the window runs from `window_start` to the inclusive `window_end` (G3);
  - pre-fault and outage sets are both non-empty and together cover every
    sample time.
- **T7.1:** for `db_queries_per_s` and `db_connections_active`, every outage
  sample is strictly above the highest pre-fault sample.
- **T7.2:**
  - every database utilisation sample is ≤ the configured ceiling and < 1.0;
  - a run whose pool equals its own peak active connections (ceiling lifted,
    matching test baseline) is rejected through the loader path (G6), which is
    why utilisation stays below 1.0.
- **T7.4:**
  - callers are application services with a cache dependency, derived from the
    topology; each reports `cache_fallback_requests_per_s` > 0 in every outage
    sample;
  - the remaining application services (in the approved topology,
    `payment-service`) report no fallback metric.
- **T7.5:** the hidden record has positive added queries and connections,
  positive per-edge fallback, the configured ceiling, and a peak ≤ the ceiling
  and < 1.0.
- **T7.6:** each case runs a modified copy of the fixture in a temporary
  scenario directory through the loader:
  - a ceiling one float step below the computed peak (`math.nextafter`) raises
    `ScenarioConfigurationError`; the message contains "peak
    db_connection_utilisation <peak> exceeds the configured ceiling" and the
    ceiling;
  - a ceiling exactly equal to the peak is accepted.
- **Consistency:**
  - observed outage query increase (exact decimal arithmetic, as G7) equals
    `record.added_db_queries_per_s`;
  - observed active-connection increase equals
    `record.added_db_connections_active`;
  - maximum observed utilisation equals `record.peak_db_connection_utilisation`.
- **Determinism:** two in-process runs give equal snapshots (models and JSON)
  and equal records.
- **Leakage (narrow):**
  - the serialized snapshots contain none of: the scenario ID, any
    `FaultCategory` value, `fallback_protection`, `failing_fraction`, the
    evidence-role values, or the expected-outcome values;
  - no metric value equals the configured ceiling;
  - a sync test ties the category list to `FaultCategory`;
  - a self-test of the scan. *As first written it only tested Python's `in`
    operator, not the scan; corrected after review (see the review-corrections
    entry below).*
- **Regression:** exactly two scenario fixtures load, in sorted order.
- **T7.3:** not written (D31). The module docstring states the deferral.

**Mutation check.** Run with a scratch harness. The mutant copies were deleted
after each run. The harness script itself (`mutate_t7.py`) remains in the
session scratchpad, outside the repository:

- each mutant is a full copy of `backend/{src,tests,pyproject.toml}` and
  `simulation/`, mirroring the repository layout;
- pytest runs from the copy's `backend/`;
- a scratch-only sanity test asserts that `propagation`, `ground_truth` and
  `metric_registry` were imported from the copy;
- the unmutated copy gave 21 passed (20 + sanity), and the sanity test passed in
  every mutant run;
- per-test results are in TEST_RESULTS.

| Mutant | T7 tests that failed |
|---|---|
| M1a ceiling check disabled in propagation | T7.6 below-peak (the record validator still rejects, but with a different message) |
| M1b ceiling check disabled in propagation and record | T7.6 below-peak |
| M2 added connections forced to 0 | T7.1 active connections; T7.5 |
| M3 caller fallback effects dropped | T7.4 every caller |
| M4 fault end always explicit (G3 broken) | T7.1 both metrics; T7.4 every caller; both increase-consistency tests |
| M5 effects start at `window_start` | T7.1 both metrics; both increase-consistency tests |
| M6 pool limit `>=` → `>` | T7.2 full-utilisation rejection |
| M7 record added connections + 1 | connection-consistency; T7.2 full-utilisation (incidental: the pool it builds moves by one) |
| M8 observed queries use 2 × added load | query-consistency |
| M9 record peak halved | max-utilisation consistency; both T7.6 tests |
| M10 fallback metric without the cache condition | 17 errors and 1 failure, all at fixture setup (baseline incomplete): non-specific |
| M10b as M10, plus a payment fallback baseline value | T7.4 no fallback metric on non-cache services |
| M11 a third scenario fixture | exactly-two-fixtures |
| M12 4 × connections with both ceiling checks disabled | T7.2 every sample; T7.5; T7.6 below-peak |
| M13 final `window_end` sample dropped | sample-set coverage |
| M14 random noise on the query value | determinism; query-consistency |
| M15 fixture ceiling set to the peak (fixture-level, scratch copy) | ceiling-not-a-metric-value |
| M16 an extra `FaultCategory` member | category sync |

**Not shown by a production mutant:**

- **Incident-ID test:** a wiring check of the test pipeline.
- **Label scan:** no production change can add a label to a snapshot without
  failing model validation (`extra="forbid"`). Its sensitivity is shown only by
  the in-file self-test. *Correction (review, 2026-12-06): the original
  self-test did not call the scan, so it showed nothing about it; the revised
  self-test exercises the shared helper (see below).*

**Limitations:**

- The ceiling-value check compares values, so a legitimate configuration whose
  ceiling equals the observed peak would also trip it (M15). It applies to the
  real fixture, whose peak is below its ceiling. *After review, explicit
  preconditions now report that case as a violated test assumption (see
  below).*
- The leakage check is a narrow slice of T3, not T3.
- No production change was made. Some T7 assertions overlap Stage 3 tests;
  this was accepted for a spec-named acceptance test.

**Documentation:** DOMAIN_MODEL (header, §0 T5/T6 and T7 rows), ADR-013 (index,
status table, M7 row), PROJECT_OVERVIEW, DAILY_PROGRESS, TEST_RESULTS,
INTERVIEW_NOTES.

**Not changed:** production Python code, fixtures, schemas, dependencies,
`AI_INVESTIGATOR.md`.

---

## 2026-12-06 — M7 Stage 4 review corrections

Test-only, plus journal wording. An independent review of Stage 4 gave
"approval with minor corrections". The developer approved F1, F2, D1–D3 and
the optional F4 and F5. Only `backend/tests/test_protected_fallback_t7.py`
changed among code files; it still has 20 tests.

**Test changes:**

- **F1, leakage self-test.** The scan is now three shared helpers:
  `_observable_payload`, `_forbidden_labels(scenario)` and
  `_find_labels(payload, forbidden)`. `test_observable_snapshots_carry_no_scenario_labels`
  uses them. `test_leakage_check_detects_a_planted_label` now:
  - compares the scan's label list with an independently written expected set
    (the scenario ID, every `FaultCategory` value from the enum, the two
    configuration keys, the five evidence-role values and the two outcome
    values), so a dropped label fails;
  - checks the clean payload yields no labels;
  - plants each expected label on its own and requires the shared helper to
    report exactly that label, so a broken helper fails.
- **F2, ceiling-value check.** The assertion is unchanged and still includes
  utilisation (a clamp to the ceiling would show there). Two preconditions with
  explicit messages come first: the record's peak differs from the ceiling, and
  no healthy baseline value equals it. The docstring now says this is a narrow
  value-based leakage and clamp check, not a general leakage guarantee (T3).
- **F4, full-pool test.** The pool size is the maximum observed
  `db_connections_active` in the snapshots, not the hidden record's added
  connections. The unrelated last assertion
  (`config.resources.database.db_connections_max > peak_active`) was removed.
- **F5, equal-peak test.** Besides the exact-equality acceptance, every database
  utilisation sample of the accepted run is ≤ the ceiling, and the maximum
  equals it (T7.2 exercised exactly at the boundary).

**Journal corrections:**

- **D1:** the Stage 4 entry said the harness was deleted. The mutant copies
  were deleted; the harness script `mutate_t7.py` remains in the session
  scratchpad, outside the repository.
- **D2:** the Stage 4 entries here, in TEST_RESULTS and in INTERVIEW_NOTES no
  longer claim the original self-test showed the scan's sensitivity.
- **D3:** INTERVIEW_NOTES Stage 3 "Not covered yet: test T7 (Stage 4)" now reads
  "Not covered by Stage 3: test T7 (added in Stage 4)".

**Mutation check.** A second scratch harness, `mutate_t7_corrections.py` (also
in the session scratchpad, outside the repository), reuses the Stage 4 harness:
mirrored copies, pytest run from the copy's `backend/`, and the import sanity
test. Unmutated copy: 21 passed. Each copy was deleted after its run.

| Mutant | T7 tests that failed |
|---|---|
| C1 `_find_labels` always returns `[]` | planted-label self-test |
| C2a `"adversarial"` removed from the role constant | planted-label self-test |
| C2b configuration keys dropped from the scan's list | planted-label self-test |
| M1a ceiling check disabled in propagation | T7.6 below-peak |
| M1b ceiling check disabled in propagation and record | T7.6 below-peak |
| M12 4 × connections, both ceiling checks disabled | T7.2 every sample; T7.5; T7.6 below-peak |
| C3 clamp to the ceiling instead of rejecting (with 4 × connections) | ceiling-value check (at its first precondition); connection consistency; T7.6 below-peak |
| M15 fixture ceiling set to the peak | ceiling-value check (at its first precondition) |
| M6 pool limit `>=` → `>` (full pool accepted) | T7.2 full-utilisation rejection |
| M7 record added connections + 1 | connection consistency only; the full-pool test no longer depends on the record |
| C4 observed active and utilisation one connection above the record | T7.6 equal-peak (`0.49 <= 0.48` fails, the new F5 assertion); max-utilisation consistency; connection consistency; T7.2 full-utilisation |

**Notes:**

- Under C3 and M15 the ceiling-value test fails at its precondition, because a
  clamp also makes the record's peak equal the ceiling. The test still fails,
  with a message that names the collision instead of "leak".
- The label scan still has no production mutant; its sensitivity is now shown
  by a self-test that calls the same helper.

**Not changed:** production Python code, fixtures, schemas, dependencies,
DOMAIN_MODEL, ADR-013, PROJECT_OVERVIEW, `AI_INVESTIGATOR.md`.

## 2026-12-07 — M8.1: deterministic log evidence generator

A generic generator that turns observable log specifications into `LogEvent`
evidence. It has no scenario-specific or fault logic. Nothing calls it from a
simulation run yet.

**Files:**

- `backend/src/sentinelops/simulation/logs/__init__.py` (new, empty)
- `backend/src/sentinelops/simulation/logs/generator.py` (new)
- `backend/tests/test_log_generator.py` (new, 104 tests)

**Design:**

- **`LogEventSpec`** (frozen, `extra="forbid"`): `service_id`, `timestamp`,
  `level`, `message`, `error_type`, `trace_id`, `attributes`. It has no `id`
  or `incident_id` (the generator assigns them) and no label fields.
  - `service_id`, `timestamp` and `level` use the shared `ServiceId`,
    `UtcDatetime` and `LogLevel` types.
  - The other four field types are rebuilt from `LogEvent.model_fields`
    (`Annotated[annotation, *metadata]`). The constraints are LogEvent's own
    objects, and a test checks that they are equal. The default attributes are
    an empty `MappingProxyType`, because Pydantic does not validate defaults.
- **`generate_log_events(*, incident_id, window_start, window_end, topology, specs)`**,
  keyword-only like the metric generator. It checks everything before building
  any event:
  - the incident ID (`IncidentId` adapter);
  - the topology type;
  - a UTC window with `start < end` and at most `MAX_INCIDENT_WINDOW` (6 h);
  - specs that are a tuple or list of `LogEventSpec`. Sets, generators and
    dicts are rejected, because sets would merge duplicates and generators can
    only be read once;
  - every service is in the topology;
  - every timestamp is in `[window_start, window_end]` (inclusive);
  - the count is ≤ `MAX_EVIDENCE_SEQUENCE` (9,999, imported from `domain.identifiers`, the
    single shared definition).
- **IDs:** `{incident_id}-LOG-{n:04d}` from 0001, in output order, using the
  MET convention.
- **Order:** `log_spec_sort_key` is a total order over content: timestamp,
  service ID, level (enum declaration order), message, error type, trace ID
  (missing values first), then attributes as canonical JSON with sorted keys.
  Equal keys mean identical specs, so the stable sort makes output independent
  of input order. Duplicates are kept and get distinct IDs.
- **Attribute key order:** the first test run showed that `LogEvent` keeps
  insertion order when it serialises. `{"a":1,"b":2}` and `{"b":2,"a":1}`
  gave equal events but different JSON. The generator now passes attributes in
  sorted key order, which matches the DOMAIN_MODEL §6.5 rule that mapping keys
  are sorted. Keys and values are unchanged.
- **Untrusted content:** messages and attribute values are passed through
  verbatim. Nothing is parsed, stripped, escaped or executed.

**Boundary:**

- The generator imports only `domain`, `json` and `pydantic`. It does not
  depend on the metric generator.
- Static tests check that it does not import `scenarios`, `ground_truth`,
  `propagation`, `simulation.metrics`, `random`, `os`, `subprocess`,
  `importlib`, `pathlib`, `shutil` or `socket`, nor any of their submodules.
  The import scan records `from a import b` as both `a` and `a.b` and resolves
  relative imports, so `from sentinelops.simulation import metrics` and
  `from ..metrics import generator` are caught too.
- They also check that it calls no `eval`, `exec`, `compile`, `__import__` or
  `open`, and no clock or UUID functions.

**Architecture:** no ADR change and no DOMAIN_MODEL contract change. M8.1
fills part of the "log generation" gap named in §6.1 and ADR-013 D31. T7.3 is
still deferred: it also needs health-check generation and scenario-specific log
specs. *(Audit correction I2, 2026-12-07: the DOMAIN_MODEL §0 status and header
now record the generic log generator as implemented, with no contract change.)*

**Not changed by the initial M8.1 change:** domain models, the metric
generator, fixtures, schemas, dependencies, DOMAIN_MODEL, ADRs.

**Follow-up (2026-12-07, after review): shared evidence sequence limit and
metrics-independence regression test.**

- `MAX_EVIDENCE_SEQUENCE = 9999` moved from `simulation/metrics/generator.py`
  to `domain/identifiers.py`, next to the evidence ID pattern whose 4-digit
  sequence it bounds. Before the move, the log generator imported the constant
  from the metric generator. That made one independent evidence generator
  depend on another. The value, ID format, generation, sorting and validation
  are unchanged.
- Both generators, `tests/test_metric_generator.py` and
  `tests/test_log_generator.py` import the constant from `domain.identifiers`.
  It has no other definition.
- `tests/test_log_generator.py`:
  - `sentinelops.simulation.metrics` was added to `_FORBIDDEN_MODULES`;
  - `_imported_modules` was strengthened: `from a import b` is recorded as
    both `a` and `a.b`, and relative imports are resolved against the
    generator's package. This catches `from sentinelops.simulation import
    metrics` and `from ..metrics import generator`. The scanner handled seven
    import forms correctly when checked by hand; no in-suite self-test yet.
- **Files changed by the follow-up:**
  - `backend/src/sentinelops/domain/identifiers.py` (constant added);
  - `backend/src/sentinelops/simulation/metrics/generator.py` (definition
    removed, import added);
  - `backend/src/sentinelops/simulation/logs/generator.py` (import source);
  - `backend/tests/test_metric_generator.py` (import source);
  - `backend/tests/test_log_generator.py` (import source, forbidden module,
    scanner).
- **Results:** 1708 passed after the move (historical); **1709 passed** after
  the regression test (104 log generator tests).

## 2026-12-12 — M8.2: redis outage log planning and end-to-end run (ADR-014)

Scenario-specific log planning for `redis_outage`, an observable evidence
bundle, and the first production pipeline from scenario to evidence. Decisions
are recorded in ADR-014.

**Files (new):**

- `backend/src/sentinelops/simulation/log_specs/__init__.py` (empty)
- `backend/src/sentinelops/simulation/log_specs/errors.py`: `LogPlanningError`
- `backend/src/sentinelops/simulation/log_specs/profile.py`: `LogProfile`,
  `LOG_PROFILE_V1`, `validate_profile_intervals`
- `backend/src/sentinelops/simulation/log_specs/accounting.py`: `exact_rate`,
  `require_supported_rate` (`MAX_OCCURRENCE_RATE` = 1,000,000/s),
  `occurrences_before`, `occurrence_offset`, `summary_intervals`
- `backend/src/sentinelops/simulation/log_specs/trace.py`: `RequestIdentity`,
  `trace_id_for`, `require_unique_trace_ids`
- `backend/src/sentinelops/simulation/log_specs/planner.py`:
  `plan_cache_outage_logs`
- `backend/src/sentinelops/evidence/bundle.py`: `ObservableEvidence`
- `backend/src/sentinelops/simulation/run.py`: `SimulationRun`,
  `validate_approved_topology`, `run_cache_outage`
- Tests: `test_log_profile.py` (50), `test_log_accounting.py` (70),
  `test_trace_identity.py` (20), `test_log_planner.py` (108),
  `test_observable_bundle.py` (23), `test_simulation_run.py` (62)

**Files (modified):**

- `backend/tests/test_import_boundaries.py`: `simulation.run` added to the api
  forbidden modules and the rule description; new cases `api-run-import`,
  `api-run-from`, `api-run-from-parent`, `api-run-relative` (forbidden) and
  `api-run-lookalike`, `api-bundle` (allowed). No existing case changed.
- `backend/tests/test_schema_label_leakage.py`: `ObservableEvidence` added to
  `COVERED_MODELS`; docstring scope updated.

**Design:**

- **Log profile.** `LogProfile` (frozen, strict ints, `extra="forbid"`):
  `name`, `first_n_individual` (0–9,999), `summary_interval_s` and
  `background_interval_s` (1–21,600). `log-profile-v1` = 10 / 300 / 300. Both
  intervals must be whole multiples of the metric sampling interval
  (`LogPlanningError` otherwise), so every summary boundary is a sample time.
  N is not a scenario parameter (documented deviation from DOMAIN_MODEL §3.3).
- **Accounting.** Rates are `Fraction(repr(value))` of the observable effect.
  `N(t) = ceil(v·(t − s))` with exact microseconds; occurrence `k` at
  `s + floor((k − 1)·10⁶ / v)` µs, so each timestamp falls in the interval that
  counts it (tested for 2,000 ordinals at three rates). Intervals are
  half-open, anchored at `window_start`, clipped to the effect span. Counts
  telescope: individuals plus summary occurrences equal `N(e)` exactly.
- **Cache fallback streams.** One per application service with a
  `cache_fallback_requests_per_s` effect. The matching
  `cache_connection_errors_per_s` effect must be identical (value, start, end);
  it is a precondition, never a second count. The cache and database targets
  come from the topology (exactly one of each). First N occurrences →
  WARNING `CacheUnavailableError` with attributes `dependency`, `fallback` and a
  trace ID. Each interval → WARNING summary at the interval end with
  `occurrences` and `interval_start` (ISO, microseconds, `Z`), no trace ID;
  zero-remainder summaries are omitted. An effect ending before `window_end`
  adds one INFO "Cache reads succeeding again" at its end.
- **Background.** One INFO "Periodic request summary" per application service
  per background interval over the whole window, with `requests` and `errors`
  counted by the same accounting from `request_rate_rps` and
  `request_rate_rps × error_rate`. No error type, no trace ID, no individual
  error events. Errors above requests in an interval are rejected.
- **Rejections (never clamped):** effects on `request_rate_rps`/`error_rate`;
  duplicate stream effects per service and metric; mismatched or one-sided
  fallback/cache-error effects; effects on a service that is not an application
  cache caller; a non-zero baseline fallback or cache-error rate; effects
  starting outside or ending after the window; rates above 10⁶/s; missing
  baseline metrics; more than 9,999 LOG IDs (counted before any
  `LogEventSpec` is constructed); duplicate trace IDs.
- **Trace identity.** `sha256("sentinelops-trace-v1" ␟ incident ␟ origin ␟
  target ␟ ordinal)[:32]`, lowercase hex, valid for `LogEvent.trace_id`.
  U+001F cannot occur in any field, so the hash input is unambiguous.
- **`ObservableEvidence`.** Frozen, `extra="forbid"`, domain types only;
  validates the window (non-empty, ≤ 6 h), incident ownership, inclusive
  timestamps, unique IDs across both tuples, strictly increasing ID order.
- **`SimulationRun`.** Final `__slots__` class holding one tuple; read-only
  properties; `__setattr__` accepts only the first assignment (via
  `super().__setattr__`, since the mutation-safety scan forbids
  `object.__setattr__`); `__delattr__`, `__reduce_ex__` and subclassing raise;
  `__repr__` shows only the incident ID.
- **`run_cache_outage`.** Validates the topology against
  `APPROVED_EDGE_ENDPOINTS` (endpoints, kind and service set; criticality
  deferred) and the profile intervals, then resolve → propagate → incident ID →
  `generate_metric_snapshots` → `plan_cache_outage_logs` →
  `generate_log_events` → `ObservableEvidence` → `SimulationRun`. Every stage
  is the existing, unchanged function.

**Fixture run (`redis-outage-protected-fallback-01`, `INC-AB4B24`):** 128 LOG
events: inventory 10 individual + 18 summaries (19,430 then 17 × 19,440 =
349,920 in total), order 10 + 18 (14,390 then 17 × 14,400 = 259,200), 72
background summaries (order 36,000 requests and 72 errors per 300 s), no
recovery line. Metric snapshots equal a direct generator call.

**Not changed:** scenario fixtures, the metric generator, propagation, the
M8.1 log generator, domain models, baseline, existing tests' assertions.

**Limitations:** redis outage only; no caller/callee log pair, so trace
correlation is unit-tested only; no health checks, so the readiness half of
T7.3 remains deferred; criticality not validated; no seal, canonical
fingerprint, `GroundTruth` or `SimulationOutput`.

## 2026-12-12 — M8.3: health-check evidence for the redis outage (ADR-015)

Deterministic `HealthCheckResult` evidence for a full redis outage, added to
the observable bundle of `run_cache_outage`. Decisions are in ADR-015,
including domain decisions A (`service_id` meaning) and B (partial outages
rejected, deferred).

**Files (new):**

- `backend/src/sentinelops/simulation/health/__init__.py` (empty)
- `backend/src/sentinelops/simulation/health/generator.py`: `HealthCheckSpec`,
  `health_check_identity`, `generate_health_checks` and the
  `HealthCheckGenerationError` family
- `backend/src/sentinelops/simulation/health_specs/__init__.py` (empty)
- `backend/src/sentinelops/simulation/health_specs/errors.py`:
  `HealthPlanningError`
- `backend/src/sentinelops/simulation/health_specs/planner.py`:
  `plan_cache_outage_health_checks`, `DB_EXHAUSTED_UTILISATION`
- Tests: `test_health_generator.py` (58), `test_health_planner.py` (62)

**Files (modified):**

- `backend/src/sentinelops/evidence/bundle.py`: required
  `health_checks: tuple[HealthCheckResult, ...]`, validated by the shared
  `_check_items` (ownership, inclusive window, one ID set across MET/LOG/HC,
  strict ID order).
- `backend/src/sentinelops/simulation/run.py`: plans health checks right after
  propagation (so a partial outage is rejected before anything is generated),
  generates them after the logs and passes them to the bundle; docstrings.
- `backend/tests/test_observable_bundle.py`: `_bundle` helper passes
  `health_checks=()`; +13 tests. No assertion changed.
- `backend/tests/test_simulation_run.py`: +11 tests; imports. No assertion
  changed.
- `backend/tests/test_import_boundaries.py`: +2 allowed cases
  (`simulation.health` → `evidence.validation`, `simulation.health_specs` →
  `simulation.metrics.generator`).

**Design:**

- **Generator.** `HealthCheckSpec` (frozen, `extra="forbid"`) takes
  `target_service_id`, `response_time_ms` and `detail` types from
  `HealthCheckResult.model_fields` and runs the domain's own
  `HealthCheckResult.validate_check_fields` as its model validator, so no
  domain rule is restated. `generate_health_checks` validates the incident ID,
  topology type, window (≤ 6 h), specs (tuple or list only), inclusive
  timestamps, duplicates (same timestamp, service, check type and target) and
  the 9,999 budget before building any result; results are numbered
  `HC-0001`… in identity order and each is checked with
  `validate_health_check_topology` before the tuple is returned.
  - *Note:* the topology validator needs a `HealthCheckResult`, so results are
    built and then checked; nothing is returned unless every result passes.
- **Planner.** Observable inputs only. Rounds at `sampling_timestamps(...)`.
  The outage is the span of the cache callers' `cache_fallback_requests_per_s`
  effects; every application service with a cache dependency must have a
  fallback, a matching cache-error and a same-span `cache_hit_ratio` effect;
  callers must share one span and one cache. Full outage = observed hit ratio
  0.0; anything else is rejected as partial. Request-rate and error-rate
  effects, effects on unknown services or outside the window, duplicate outage
  effects and a zero fallback are rejected. Database readiness =
  `unhealthy` iff the active (else baseline) `db_connection_utilisation` is
  ≥ 1.0. The check count is computed and checked against 9,999 before any spec
  is built.

**Fixture run:** 425 health checks, `HC-0001`–`HC-0425`; 25 rounds × 17; 76
`unhealthy` (rounds 10:30–12:00 × redis liveness, redis readiness, order →
redis, inventory → redis) and 349 `healthy`. Database readiness `healthy` in
all 25 rounds (T7.3).

**Not changed:** domain models and validators, the metric and log
generators, the M8.2 log planner, propagation, fixtures, baseline.

## 2026-12-12 — M8.3 audit corrections (ADR-015)

Corrections approved after the independent M8.3 audit. M8.3 remains pending
formal approval.

**Files changed:**

- `backend/src/sentinelops/simulation/health_specs/planner.py`
- `backend/tests/test_health_planner.py`
- `backend/tests/test_simulation_run.py`
- `engineering/ARCHITECTURE_DECISIONS.md` (ADR-004 status clarification;
  ADR-015 decision B wording and audit-corrections block)
- `docs/architecture/DOMAIN_MODEL.md` (§0 health row and §5.7 generation note,
  so they do not contradict the new rejections)
- `engineering/IMPLEMENTATION_LOG.md`, `TEST_RESULTS.md`, `DAILY_PROGRESS.md`

**Corrections:**

1. **Zero baseline hit ratio (audit finding 1, Medium).** `_outage` now takes
   the baseline and rejects (`HealthPlanningError`) any affected cache caller
   whose baseline `cache_hit_ratio` is exactly 0 or missing, before the
   observed-hit-ratio check. With `h = 0`, ADR-013 G2 gives an observed hit
   ratio of 0 for every failing fraction, so a full outage cannot be told from
   a partial one. Previously a valid configuration (E6/E7 hit ratio 0, a
   G5-consistent baseline with database queries 340.8) and a 50 % outage were
   reported as a full outage. Propagation and fixtures are unchanged.
2. **Documentation of the formula (finding 2).** The planner docstring and
   ADR-015 decision B now state that `(1 − f) × h = 0` identifies a full outage
   only when `h > 0`, explain the zero-baseline ambiguity and its rejection,
   and cite G2 in ADR-013 instead of DOMAIN_MODEL §3.2.
3. **Database readiness consistency (finding 3).** The exhaustion rule is now
   the public function `database_readiness(utilisation)` (`unhealthy` iff
   ≥ 1.0; `TypeError` for non-numbers), called by the planner at every sampling
   time. New `_reject_exhausted_databases` rejects any database utilisation
   ≥ 1.0 in the baseline or in any effect (even one active only between
   sampling times) before planning, because the redis matrix would otherwise
   pair readiness `unhealthy` with healthy dependency checks on the database,
   which DOMAIN_MODEL §3.4 rules out; a protected redis run cannot reach it
   (ADR-013 G6, §3.5 ceiling). Baseline lookups share one helper,
   `_baseline_metric`.
4. **ADR-004 (finding 4).** A dated M8.3 clarification under its T7 status; the
   original deferred status is kept.

**Test changes (`test_health_planner.py`):**

- Two tests asserted the planner *emits* readiness `unhealthy` at utilisation
  1.0, the behaviour correction 3 removes. Their intent is kept:
  - the rule's classification is tested directly
    (`test_database_readiness_rule_classifies_exhaustion`, 6 cases including
    1.0 → `unhealthy`; `test_database_readiness_rule_rejects_non_numbers`);
  - the planner's per-sample wiring (active effect, else baseline, half-open
    end) is tested with a spy rule at utilisation 0.6
    (`test_planner_feeds_each_sample_utilisation_to_the_readiness_rule`);
  - the two planner-level cases now assert rejection
    (`test_exhausted_utilisation_effect_is_rejected` [1.0, 1.25],
    `test_exhausted_baseline_utilisation_is_rejected`).
- New: `test_exhausted_utilisation_effect_between_samples_is_rejected`,
  `test_zero_hit_ratio_partial_outage_looks_like_a_full_outage` (precondition:
  hit ratio 0, fallback 32.4), `test_zero_baseline_hit_ratio_is_rejected`
  [0.5, 1.0], `test_zero_hit_ratio_on_one_caller_is_rejected`,
  `test_missing_baseline_hit_ratio_is_rejected`,
  `test_default_baseline_full_outage_is_still_accepted`.
- `test_simulation_run.py`: `test_zero_baseline_hit_ratio_partial_outage_run_is_rejected`.

**Fixture:** unchanged: 425 health checks (76 `unhealthy`, 349 `healthy`),
128 log events, 100 metric snapshots, all six fingerprints.

## 2026-12-12 — S1: RootCause domain model (next milestone, stage 1 only)

Stage S1 of the proposed simulation-output milestone. The milestone itself is
not complete; S2–S9 have not started. Baseline: `main` at `5c8f80d`, clean tree.

**Files:**

- `backend/src/sentinelops/domain/root_cause.py` (new): `RootCauseCategory`,
  `RootCause`, `validate_root_cause_component`.
- `backend/src/sentinelops/domain/errors.py` (modified, appended only):
  `RootCauseTopologyError(DomainError)` with `category` and `component_id`
  attributes; subclasses `UnknownRootCauseComponentError` and
  `IncompatibleRootCauseComponentError`.
- `backend/tests/test_root_cause.py` (new, 75 tests).

**Design:**

- `RootCauseCategory` is a `StrEnum` with the same member names and values as
  the simulation's `FaultCategory`. It is declared again in `domain` because
  `domain` may not import `simulation` (§2.2, T1); a test compares the two.
  `FaultCategory` is unchanged.
- `RootCause`: frozen, `extra="forbid"`, `component_id: ServiceId` (already
  strict). `category` is `Annotated[RootCauseCategory, Strict()]`: lax enum
  validation would accept `"redis_outage"`, `b"redis_outage"` (the BUG-001
  class) or a `FaultCategory` member and convert them. JSON input still accepts
  the string value. This is stricter than the existing domain enum fields
  (`Severity`, `HealthStatus`, …), which remain lax and unchanged.
- `validate_root_cause_component(root_cause, topology)` applies the §5.4 /
  ADR-005 table literally: `database_connection_exhaustion` → kind `database`,
  `redis_outage` → kind `cache`, `application_latency_regression` → kind
  `application`, `payment_service_failure` → the service `payment-service`
  (identified by ID only; §5.4 states no kind for it, so none is checked).
  Order: `TypeError` for a wrong `root_cause` or `topology` type (no duck
  typing), then `UnknownRootCauseComponentError`, then
  `IncompatibleRootCauseComponentError`. It lives in `domain` (it needs only
  `domain.topology`), not in `evidence/validation.py`.
- Not added to the T2 schema-leakage coverage: `RootCause` carries category
  values by design and is not evidence.

**Not changed:** scenario files, `ScenarioDefinition`, `ResolvedScenarioConfig`,
generators, `ObservableEvidence`, import rules, fingerprints.
`docs/architecture/DOMAIN_MODEL.md` §0 still lists `RootCause` as "Not
implemented"; it was outside S1's permitted documentation and is left for the
milestone's documentation stage.

**S1 test results** (from `backend/`, `PYTHONDONTWRITEBYTECODE=1 … -p no:cacheprovider`):

| Command | Result |
|---|---|
| `pytest -q tests/test_root_cause.py` | 75 passed |
| `pytest -q` on the topology, service, health-enum, health-check and metric topology validation, import-boundary, schema-leakage, mutation-safety and fault-category tests | 378 passed |
| `pytest -q` | **2295 passed** (2220 + 75) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | first run: `tests/test_root_cause.py` needed one line joined; after `ruff format` on that file, 89 files already formatted |
| `git diff --check` | clean |

Fixture bundle digests under `PYTHONHASHSEED` 0, 7 and 99999 are unchanged
(`2807a48c…`, `9d38b10d…`, `ff934320…`); the other three fingerprints are
asserted by the full suite.

## 2026-12-12 — S2: Canonical evidence serialization

Stage S2 as numbered in the S2 request (the earlier proposal listed canonical
serialization as S3 and scenario metadata as S2; the two are independent).
Pure serialization only: no envelope, store or fixture file. S1 is still
uncommitted and was not changed.

**Files:**

- `backend/src/sentinelops/evidence/canonical.py` (new):
  `canonical_bytes(value) -> bytes`, `fingerprint(value) -> str`
  (`__all__` is exactly these two). Standard library only (`hashlib`, `json`,
  `math`, `datetime`, `enum`); `evidence` still imports nothing from
  `simulation` (T1).
- `backend/tests/test_canonical.py` (new, 103 tests).

**Behaviour (DOMAIN_MODEL.md §6.5):**

- Allow-list, checked by exact type (subclasses rejected): `None`, `bool`
  (before `int`), `int`, finite `float`, `StrEnum` member (its value; before
  `str`), `str`, `datetime`, `dict` with `str` or `StrEnum` keys, `list`,
  `tuple`. Everything else raises `TypeError` naming the location, e.g.
  `$["values"]["a"][2]: unsupported type builtins.bytes`; this includes
  `MappingProxyType`, `OrderedDict`, `defaultdict`, `NamedTuple`, `IntEnum`,
  plain `Enum`, `Decimal`, `date`, `set` and Pydantic models. Nothing is
  stringified and `repr()` is never used for output.
- Floats: `float.__repr__` via `json` (shortest round trip, e.g. `248.88`,
  `0.30000000000000004`, `1e+16`); `-0.0` → `0.0`; NaN and ±inf raise
  `ValueError`.
- Datetimes: aware with a UTC offset of exactly zero (the `ensure_utc` rule;
  `timezone(timedelta(0))` is accepted), formatted
  `YYYY-MM-DDTHH:MM:SS.ffffffZ` from the fields, with a 4-digit year; naive or
  non-zero offsets raise `ValueError`.
- JSON: `sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`,
  `allow_nan=False`, UTF-8. Reference cycles raise `ValueError`.
- `fingerprint` = `hashlib.sha256(canonical_bytes(value)).hexdigest()`.
- **Risk R8 (spike result):** every fixture evidence item (100 metric
  snapshots, 128 log events, 425 health checks) serialises from
  `model_dump(mode="python")`, because the domain serializers already return
  plain dicts for the read-only mappings; the live `MappingProxyType` itself is
  rejected. No tuple-of-pairs fallback is needed.
- A key-collision check (StrEnum key vs equal `str` key) was written and then
  removed during testing: Python already treats the two as one dictionary key,
  so the check could never fire.

**Test results** (from `backend/`, `PYTHONDONTWRITEBYTECODE=1 … -p no:cacheprovider`):

| Command | Result |
|---|---|
| `pytest -q tests/test_canonical.py` | first run: failures in the naive-datetime, non-finite-float and custom-object tests, which expected `$.a`-style error paths while the code writes `$["a"]` (totals not captured); after fixing those tests: 2 failed, 101 passed (the unreachable collision test, and a `MappingProxyType` vs `mappingproxy` name match); after removing the dead check and fixing the match: **103 passed** |
| `pytest -q` on the observable-bundle, log-event, metric-snapshot, health-check, simulation-run, import-boundary, schema-leakage and mutation-safety tests | 706 passed |
| `pytest -q` | **2398 passed** (2295 + 103) |
| `ruff check .` | All checks passed! (one unused import in the new test fixed first) |
| `ruff format --check .` | 91 files already formatted (new files formatted with `ruff format`) |
| `git diff --check` | clean |

All six existing fingerprints are unchanged: healthy MET `6d1b1f26…`, redis
MET `93ff90ab…`, propagation `e5add893…` (recomputed), and bundle without
health checks `2807a48c…`, health checks `9d38b10d…`, full bundle `ff934320…`
(recomputed under `PYTHONHASHSEED` 0, 7, 99999); all six are also asserted in
`test_simulation_run.py`.

## 2026-12-12 — S3: EvidenceStore and SealedEvidenceStore

Builder and sealed store only: no loader, fixture file, `GroundTruth` or
`SimulationOutput`. S1 and S2 are uncommitted and were not changed (S1's
`errors.py` gained one more class, appended).

**Files:**

- `backend/src/sentinelops/evidence/store.py` (new).
- `backend/src/sentinelops/evidence/validation.py` (modified):
  `validate_log_event_topology(event, topology)`: `TypeError` for wrong types,
  `UnknownLogEventServiceError` if the service is not in the topology.
- `backend/src/sentinelops/domain/errors.py` (modified, appended):
  `UnknownLogEventServiceError(DomainError)` with `service_id`.
- `backend/tests/test_evidence_store.py` (new, 98 tests).

**API:**

- `EvidenceStore(*, incident, topology)`: `type(incident) is Incident`, status
  `open` (else `InvalidStoreIncidentError`), `type(topology) is
  ServiceTopology`, `reported_service_id` in the topology (else
  `InvalidStoreIncidentError`). `__slots__`, final, no attribute assignment or
  deletion, not picklable or copyable. Read-only: `incident`, `len()`.
- `add(item)`: sealed check first (`EvidenceStoreSealedError`); then
  `type(item)` exactly `MetricSnapshot`, `LogEvent` or `HealthCheckResult`
  (`TypeError` otherwise, including subclasses and the `Evidence` base); then
  `EvidenceRejectedError` (with `evidence_id`) for a foreign incident, a
  timestamp outside the inclusive window or a duplicate ID (one ID set for all
  types); then the topology validator for the type
  (`validate_metric_snapshot_topology`, `validate_log_event_topology`,
  `validate_health_check_topology`). The item is stored only after every check.
- `seal()`: sorts by ID, builds `ObservableEvidence` (its validation re-checks
  ownership, window, uniqueness and order), encodes the envelope, and returns a
  new `SealedEvidenceStore`; only then is the builder marked sealed, so a
  failed seal leaves it open. Later `add`/`seal` raise
  `EvidenceStoreSealedError`.
- `SealedEvidenceStore`: final `__slots__` class, created only by `seal()`
  (a private token; direct construction raises `TypeError`, a second
  `__init__` raises `AttributeError`). Accessors: `incident`, `observable`,
  `metric_snapshots`, `log_events`, `health_checks`, `evidence_ids` (sorted),
  `get(evidence_id)`, `fingerprint`, `canonical_bytes()`, `verify()`.
  Setting or deleting attributes, subclassing, pickling (`__reduce__`,
  `__reduce_ex__`), `copy`, `deepcopy` and `__getstate__` all raise.
- Errors: `EvidenceStoreError(DomainError)` with subclasses
  `EvidenceStoreSealedError`, `InvalidStoreIncidentError`,
  `EvidenceRejectedError`, `EvidenceIntegrityError`.
- Beyond the requested accessors: `observable` and `evidence_ids` (read-only)
  on the sealed store, and `incident`/`len()` on the builder.

**Envelope** (§6.5): `canonical_bytes({"schema_version": 1, "incident":
incident.model_dump(mode="python"), "evidence": [item.model_dump(mode="python")
for item in sorted by ID]})`. With sorted keys the bytes read
`{"evidence":[…],"incident":{…},"schema_version":1}`. S2's encoder is used
unchanged.

**verify():** checks that each collection of the live `ObservableEvidence`
still holds the same objects (identity) in the sealed order and that the ID
index matches, then re-encodes the live incident and evidence and compares
bytes and fingerprint with the recorded ones. Raises `EvidenceIntegrityError`
(also when the live content can no longer be encoded); returns `None`
otherwise. Tested against: `object.__setattr__` on evidence fields, a
timestamp and the incident title; writes through to the dict behind
`MetricSnapshot.values` and `LogEvent.attributes`; replacing, reordering or
swapping an equal copy into a collection; an unencodable value.

**Fixture store fingerprint (regression pin, new):**
`3dd2dd35319695c40b8fd22fc2e8b42cbc29f5e7a5dc27ca6b9517a56b2a523a` for the 653
fixture items with the test incident (title "Elevated response times on
order-service", sev3, reported by order-service, detected 10:35). Identical
under `PYTHONHASHSEED` 0, 7, 99999 with seed-dependent insertion order. It
depends on that test incident, which is not yet a scenario field (later stage).

**Test results** (from `backend/`, `PYTHONDONTWRITEBYTECODE=1 … -p no:cacheprovider`):

| Command | Result |
|---|---|
| `pytest -q tests/test_evidence_store.py` | first run: 3 failed, 95 passed: the fingerprint pin was a deliberate placeholder; the hash-seed script put unhashable models in a `set`; `verify()` missed a reordered collection because it re-sorted the live items (code fixed to compare the sealed order). Second run: 2 failed (pin, and the script still waiting for it); after pinning: **98 passed**, with one expected Pydantic serializer warning in the unencodable-value case, now filtered in that test |
| `pytest -q` on canonical, root cause, observable bundle, log event, metric snapshot (+ topology), health check (+ validation), incident, topology, simulation run, import boundaries, schema leakage and mutation safety tests | 1099 passed |
| `pytest -q` | **2496 passed** (2398 + 98) |
| `ruff check .` | All checks passed! (one long line in the test script fixed first) |
| `ruff format --check .` | 93 files already formatted |
| `git diff --check` | clean |

Six existing fingerprints unchanged: healthy MET `6d1b1f26…`, redis MET
`93ff90ab…`, propagation `e5add893…`; bundle without health checks
`2807a48c…`, health checks `9d38b10d…`, full bundle `ff934320…` under
`PYTHONHASHSEED` 0, 7, 99999 (all also asserted in `test_simulation_run.py`).
`ObservableEvidence` and `SimulationRun` are unchanged.

## 2026-12-12 — S4: load_sealed_store

Strict loader only. No `GroundTruth`, labelling, `SimulationOutput`, scenario
change or committed fixture file. S1–S3 are uncommitted and unchanged (no S1–S3
file was edited in S4).

**Files:**

- `backend/src/sentinelops/evidence/loader.py` (new): `load_sealed_store(data,
  *, topology) -> SealedEvidenceStore` and `EvidenceLoadError`
  (`EvidenceStoreError` → `DomainError`). Imports only `domain` and `evidence`.
- `backend/tests/test_evidence_loader.py` (new, 126 tests).

**Behaviour:**

1. `TypeError` unless `type(data) is bytes` (no `str`, `bytearray`,
   `memoryview`) and `type(topology) is ServiceTopology`.
2. Parse: non-empty; strict UTF-8 decode; `json.loads` with a duplicate-key
   hook (every nesting level), `parse_constant` rejecting `NaN`/`Infinity`/
   `-Infinity` and `parse_float` rejecting literals that overflow (`1e400`);
   too-deep nesting is reported as a load error.
3. Envelope: a JSON object with exactly `schema_version`, `incident`,
   `evidence`; `schema_version` must be `type(...) is int` and `== 1` (so `true`
   and `1.0` are rejected); `incident` an object; `evidence` an array of
   objects.
4. Models: incident and evidence are rebuilt with
   `Model.model_validate_json(json.dumps(item))`. JSON mode is required: the
   domain datetimes are `Strict()` and accept strings only from JSON. The
   evidence model is chosen from the ID segment (`MET`, `LOG`, `HC`; anything
   else, a missing or non-string ID is rejected) and must agree with the rebuilt
   model's type, `EVIDENCE_TYPE` and ID. A body that does not fit the model its
   ID names (e.g. a health check relabelled `LOG`) fails model validation.
5. Builder path: `EvidenceStore(incident, topology)`, `add()` for each item in
   input order, `seal()`. No second validation implementation. Domain,
   Pydantic and `ValueError` failures here become `EvidenceLoadError` with the
   cause chained (e.g. `UnknownDependencyEdgeError` for a wrong topology).
6. Canonical check: the sealed bytes must equal `data` exactly, else
   "data is valid but not in canonical form"; then `verify()`.

**Limitation (documented in the module):** a consistent edit that stays valid
and is re-encoded canonically loads, with a different fingerprint; detecting it
needs a trusted reference fingerprint held outside the bytes (planned:
`GroundTruth.store_fingerprint`). Tests assert such edits never keep the
original fingerprint. No size limit is applied to `data`.

**Isolation:** a fresh subprocess loads the fixture store from a temporary file
with an inline domain topology; `sentinelops.simulation*` and
`sentinelops.evaluation*` are absent from `sys.modules` afterwards, and the
fingerprint and count (653) match.

**Test results** (from `backend/`, `PYTHONDONTWRITEBYTECODE=1 … -p no:cacheprovider`):

| Command | Result |
|---|---|
| `pytest -q tests/test_evidence_loader.py` | first run: 2 failed, 124 passed, both test expectations: the wrong-topology case first fails on an HC dependency check (HC IDs sort first), not a metric; and a narrowed incident window was rejected by `Incident` itself (`detected_at` outside) before reaching evidence. After correcting both (and tightening the non-canonical match to the exact message): **126 passed** |
| `pytest -q tests/test_evidence_store.py tests/test_canonical.py` | 201 passed |
| `pytest -q` on root cause, bundle, evidence models and topology validation, incident, topology, service, import boundaries, schema leakage, mutation safety and simulation run tests | 1026 passed |
| `pytest -q` | **2622 passed** (2496 + 126) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 95 files already formatted |
| `git diff --check` | clean |

Six existing fingerprints unchanged: healthy MET `6d1b1f26…`, redis MET
`93ff90ab…`, propagation `e5add893…`; bundle without health checks
`2807a48c…`, health checks `9d38b10d…`, full bundle `ff934320…` under
`PYTHONHASHSEED` 0, 7, 99999. The S3 store pin (`3dd2dd35…`) round-trips.

## 2026-12-12 — S5: GroundTruth model

`GroundTruth` and its store/topology check only. No labelling module,
`SimulationOutput`, scenario JSON or `ScenarioDefinition` change, and no S1–S4
contract change. Uncommitted, like S1–S4.

**Files:**

- `backend/src/sentinelops/simulation/ground_truth.py` (modified): module
  docstring; new `ComponentRole`, `EvidenceRole`, `GroundTruth`,
  `GroundTruthMismatchError`, `validate_ground_truth`. `PropagationRecord` and
  `EdgePropagation` unchanged.
- `backend/src/sentinelops/simulation/scenarios/models.py` (modified): new
  `ExpectedOutcome` enum (`diagnose`, `abstain`) beside `FaultCategory`, as the
  approved contract placed it; `ScenarioDefinition` unchanged.
- `backend/tests/test_ground_truth.py` (new, 67 tests).

**Contract points settled from the approved documents (reported, not new
decisions):**

- `GroundTruth` lives in `simulation/ground_truth.py` (ADR-003), not in
  `domain/`; it is hidden simulation truth, not a domain model.
- Fields are the approved §6.1 set plus the Decision 7 additions:
  `scenario_id`, `root_cause`, `expected_outcome`, `component_roles`,
  `evidence_roles`, `resolved_config`, `propagation`, `store_fingerprint`.
  `seed` and `incident_id` are not stored (Decision 7: derivable).
- `propagation` is the existing `PropagationRecord`, which describes only the
  redis fallback, so `GroundTruth` currently requires category
  `redis_outage`; other categories are deferred and will need their own record.
- The exact Decision 1 role mapping is labelling logic (the planned labelling
  stage). `GroundTruth` enforces only category-independent role rules (below);
  it does not re-derive which redis items are signals.

**Model (`GroundTruth`, frozen, `extra="forbid"`):**

| Field | Type |
|---|---|
| `scenario_id` | `ScenarioId` (scenario models) |
| `root_cause` | `RootCause` (S1) |
| `expected_outcome` | `ExpectedOutcome`, `Strict()` (enum member only; JSON accepts the value) |
| `component_roles` | `Mapping[ServiceId, ComponentRole]` (values `Strict()`), stored as a sorted `MappingProxyType` copy, serialized as a dict |
| `evidence_roles` | `Mapping[EvidenceId, EvidenceRole]`, same treatment |
| `resolved_config` | `ResolvedScenarioConfig` |
| `propagation` | `PropagationRecord` |
| `store_fingerprint` | 64 lowercase hex characters, strict `str` |

Model validator: category equals `resolved_config.fault_category`; category is
`redis_outage`; exactly one `root_cause` component, equal to
`root_cause.component_id`; evidence IDs from one incident; `diagnose` needs at
least one `root_cause_signal`. `model_validate_json` is overridden to reject
duplicate JSON object keys at any depth (`ValueError`), because Pydantic's
parser keeps the last duplicate and would silently drop a role. A Python
mapping cannot hold duplicate keys.

**`validate_ground_truth(ground_truth, *, store, topology)`:** exact types
(`TypeError`); `store.verify()` (`EvidenceIntegrityError`); then
`GroundTruthMismatchError` unless, in order: `store.fingerprint ==
store_fingerprint`; the incident window equals the resolved window; the root
cause fits the topology (`validate_root_cause_component`, S1 errors); component
roles name exactly the topology services; evidence roles name exactly the
store's evidence IDs; no `root_cause_signal`/`propagated_symptom` item from an
`unaffected` component and no `propagated_symptom` from the root component. A
store that was validly and canonically edited, then reloaded with
`load_sealed_store`, is rejected at the fingerprint step (tested).

**Imports:** `ground_truth` → `domain` (identifiers, root cause, topology),
`evidence.store`, `simulation.scenarios`. Only `simulation/propagation.py` and
`simulation/run.py` import `ground_truth` (AST test); a fresh process importing
every `domain` and `evidence` module loads no `sentinelops.simulation` module.
T1 continues to forbid `domain`/`evidence` (and future diagnostics,
investigation, remediation) from importing `simulation`, and `api` from
importing `simulation.ground_truth`. These are import-level and runtime-module
checks, not a sandbox (§7 R3).

**Label pin (M8.2 follow-up, done here as a new test):** the values of
`ComponentRole`, `EvidenceRole`, `ExpectedOutcome`, `FaultCategory` and
`RootCauseCategory` equal the T2 contract sets in
`test_schema_label_leakage.py` exactly.

**Test results** (from `backend/`, `PYTHONDONTWRITEBYTECODE=1 … -p no:cacheprovider`):

| Command | Result |
|---|---|
| `pytest -q tests/test_ground_truth.py` | first run: collection-time errors (the test helper keyed a dict by evidence models, which are unhashable); then 2 failed, 65 passed (a payment configuration with a redis fault is invalid by itself; `model_copy` set a service kind as a plain string); then 1 failed (a cache edge to a database-kind service is invalid topology). All were test-setup errors; after fixing them: **67 passed** |
| `pytest -q` on root cause, canonical, store, loader, propagation, T7, scenario config/loader, fault category, simulation run, import boundaries, schema leakage, mutation safety and topology tests | 1011 passed |
| `pytest -q` | **2689 passed** (2622 + 67) |
| `ruff check .` | All checks passed! (import order in the new test fixed with `--fix`) |
| `ruff format --check .` | 96 files already formatted |
| `git diff --check` | clean |

Six existing fingerprints unchanged: healthy MET `6d1b1f26…`, redis MET
`93ff90ab…`, propagation `e5add893…`; bundle without health checks
`2807a48c…`, health checks `9d38b10d…`, full bundle `ff934320…` under
`PYTHONHASHSEED` 0, 7, 99999.

**Deferred:** the labelling step implementing Decision 1 and 2 for the fixture
(it will produce the full 653-item mapping that `validate_ground_truth`
checks); `SimulationOutput`; `expected_outcome`, `incident_title` and
`detected_at` in `ScenarioDefinition` and the scenario files; propagation
records for other categories; DOMAIN_MODEL §0 rows.

## 2026-12-12 — S5.1: Approved scenario metadata

Adds the three scenario fields the user approved on 2026-12-12 (resolving the
missing contract reported before S6: Decision 3 `expected_outcome`, Decision 4
`incident_title`/`detected_at`). No labelling or `SimulationOutput`; no S1–S5
contract change. Uncommitted.

**Files:**

- `backend/src/sentinelops/simulation/scenarios/models.py`: `ScenarioDefinition`
  gains required `incident_title`, `detected_at`, `expected_outcome`; new
  `validate_incident_title` and its word lists; new `validate_incident_metadata`
  model validator; class docstring updated.
- `simulation/scenarios/redis_outage_protected_fallback/scenario.json` and
  `simulation/scenarios/database_connection_exhaustion/scenario.json`: the
  approved values, appended (existing keys unchanged).
- `backend/tests/test_scenario_metadata.py` (new, 69 tests).
- Existing tests updated only where a scenario is built or a fixture is pinned,
  because the fields are now required: builders in `test_scenario_config.py`,
  `test_scenario_definition.py`, `test_scenario_registry.py`,
  `test_propagation.py`, the `CONFIGURED_FIXTURE` literal in
  `test_scenario_loader.py`, and the two exact fixture-content pins
  (`test_propagation.py::test_protected_fixture_content`,
  `test_scenario_config.py::test_database_exhaustion_fixture_is_unchanged`).
  No assertion was removed or loosened; the builders default `detected_at` to
  the fault start (or window start) when not overridden.

| Scenario | `incident_title` | `detected_at` | `expected_outcome` |
|---|---|---|---|
| redis-outage-protected-fallback-01 | Elevated response times on order-service | 2026-12-03T10:35:00Z | diagnose |
| database-connection-exhaustion-01 | Request failures on order-service | 2026-12-03T10:30:00Z | diagnose |

**Rules:**

- `incident_title`: strict `str`, 1–200 characters (the `Incident.title`
  constants are reused).
- `detected_at`: `UtcDatetime` (strict; UTC only); inside
  `[window_start, window_end]` (inclusive, as for `Incident`); not before
  `fault.start_at` when fault parameters exist. The validator runs after the
  existing configuration validator, so an invalid fault reports its own error
  first (an existing test depends on that).
- `expected_outcome`: `Annotated[ExpectedOutcome, Strict()]`; JSON accepts the
  value, Python mode only the enum member.
- Title leakage, deterministic word lists (no classifier): with the reported
  service ID removed, the lower-cased title is split into alphanumeric words.
  It is rejected if it contains, as consecutive words, any fault-category,
  component-role, evidence-role or expected-outcome value; or if any word
  starts with a cause term of its own category (redis: `redis`, `cach`;
  database: `database`, `db`, `connection`, `pool`, `exhaust`; payment:
  `payment`; latency regression: `regress`, `deploy`). A test pins the lists to
  every category and label. Limitation: a paraphrase outside the lists is not
  caught; titles remain reviewed content.

Resolution is unchanged: `ResolvedScenarioConfig` carries none of the three
fields (tested). Loader, registry, resolver and propagation code are untouched.

**Test results** (from `backend/`):

| Command | Result |
|---|---|
| `pytest -q` after adding the fields, before updating builders | 138 failed, 2551 passed (all failures: builders/pins missing the new required fields) |
| same, after updating builders and pins | 1 failed (fault-outside-window case now hit `detected_at` first); fixed by ordering the metadata validator after the configuration validator → 2689 passed |
| `pytest -q tests/test_scenario_metadata.py` | first run: helper errors (duplicate keyword; bytes not JSON-serializable) → **69 passed** |
| related (scenario, propagation, T7, run, ground truth, store, loader, incident, leakage, import boundaries, mutation safety) | 1078 passed |
| `pytest -q` | **2758 passed** (2689 + 69) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 97 files already formatted |
| `git diff --check` | clean |

Fingerprints unchanged: healthy MET `6d1b1f26…`, redis MET `93ff90ab…`,
propagation `e5add893…`; bundle without health checks `2807a48c…`, health
checks `9d38b10d…`, full bundle `ff934320…` (hash seeds 0, 7, 99999). An
incident built from the redis scenario's new fields seals the 653-item store
to `3dd2dd35…`, identical to the S3 pin.

**Deferred:** S6 (labelling, `SimulationOutput`).

## 2026-12-12 — S6: Evidence labelling and SimulationOutput

Labels the real redis run (Decisions 1–2), builds and validates its
`GroundTruth` from the scenario's S5.1 metadata, and returns
`SimulationOutput(store, ground_truth)` (DOMAIN_MODEL.md §6.1, ADR-003).
Evidence generation, scenario files and S1–S5.1 contracts unchanged.
Uncommitted.

**Files:**

- `backend/src/sentinelops/simulation/labelling.py` (new):
  `redis_outage_root_cause`, `label_components`, `label_evidence`,
  `LabellingError`.
- `backend/src/sentinelops/simulation/run.py`: new `SimulationOutput` and
  `simulate_cache_outage`; module docstring section. `SimulationRun` and
  `run_cache_outage` unchanged.
- `backend/src/sentinelops/simulation/ground_truth.py`: internal refactor of
  `validate_ground_truth` into `_check_store_binding` and
  `_check_evidence_binding` (same checks, same order, same errors), plus new
  public `validate_ground_truth_store(ground_truth, *, store)` (no topology),
  used by `SimulationOutput`. In that path an item from a component with no
  role is a `GroundTruthMismatchError`.
- `backend/tests/test_simulation_output.py` (new, 66 tests).
- `backend/tests/test_ground_truth.py`: the S5 AST importer list now includes
  `simulation/labelling.py` (the invariant, "only simulation modules import
  `ground_truth`", is unchanged).

**Placement (reported decision).** `SimulationOutput` and the generator live
in `simulation/run.py`, which T1 already forbids `api` from importing, so no
import rule changed. `labelling.py` is a new module that T1 does not list for
`api` (T1 bans only `simulation.ground_truth` and `simulation.run` there); a new
S6 test asserts that only `simulation/run.py` imports it. Adding it to T1's
`api` list is recommended (deferred: it is an import-rule change).

**Labelling rules** (no evidence IDs, positions or counts are used):

- Affected callers: sources of `cache` edges to the root-cause component whose
  `PropagationRecord` entry has non-zero fallback volume or added DB load.
  Affected databases: when total added DB load is non-zero, the `database`-edge
  targets of callers that add DB load. A dependency alone never qualifies.
- Components: root → `root_cause`; affected callers/databases → `propagated`;
  others → `unaffected`.
- Evidence (per whole item): unhealthy root liveness/readiness check, unhealthy
  dependency check targeting the root, `warning` + `CacheUnavailableError`
  (the planner's `CACHE_ERROR_TYPE`) → `root_cause_signal`; affected-caller
  snapshot while the fault is active → `root_cause_signal`; affected-database
  snapshot while active → `propagated_symptom`; else `background_noise`. An
  item matching two rules raises `LabellingError` (not reachable with the
  approved configuration; not tested). Fault activity is `[start_at, end_at)`,
  through the inclusive window end when the fault ends at the window end, as in
  `metrics.effects`.
- Only `redis_outage` (the `PropagationRecord` limitation); other categories,
  a mismatched root cause or a record edge that is not a cache edge to the
  root raise `LabellingError`.

**Generator.** `simulate_cache_outage(scenario=, topology=, …)`: `run_cache_outage`;
`Incident` from `incident_title`, `detected_at`, `severity`,
`reported_service_id`, status `open`, the run's window; every item added to
`EvidenceStore` and sealed; root cause, roles, `GroundTruth`
(`expected_outcome` and `scenario_id` from the scenario, `resolved_config` and
`propagation` from the run, `store_fingerprint` from the seal);
`validate_ground_truth`; `SimulationOutput`, which re-checks with
`validate_ground_truth_store`. No defaults are substituted; nothing is caught.

**SimulationOutput.** Final `__slots__` class like `SimulationRun`: exact
types; consistency check on construction; immutable; refuses pickle, copy,
deepcopy and subclassing; no `__dict__`, no `model_dump`, `json.dumps` fails;
`repr` shows only the incident ID. It does not hold the `SimulationRun`.

**Results on the real fixture (653 items):**

| Type | root_cause_signal | propagated_symptom | background_noise |
|---|---|---|---|
| Health checks (425) | 76 (redis liveness 19, readiness 19; order→redis 19, inventory→redis 19) | 0 | 349 |
| Logs (128) | 56 (`CacheUnavailableError` warnings, 28 order + 28 inventory) | 0 | 72 |
| Metric snapshots (100) | 38 (order 19, inventory 19, 10:30–12:00) | 19 (database, 10:30–12:00) | 43 |
| **Total** | **170** | **19** | **464** |

Components: redis-cache `root_cause`; order-service `propagated` (E7 fallback
48.0 req/s; observed `cache_fallback_requests_per_s` 0 → 48.0);
inventory-service `propagated` (E6 64.8; 0 → 64.8); database `propagated`
(added 91.92 queries/s; `db_queries_per_s` 248.88 → 340.8); payment-service
`unaffected` (no record entry; its snapshots are identical before and during).

Store fingerprint `3dd2dd35…a523a` (equal to the S3 pin: the scenario metadata
builds the same incident); GroundTruth fingerprint (canonical SHA-256 of its
JSON dump) `aa377431ab6bcea8f6c470a0641375bb01fdc111499c66cf4e2d380aa7e5a93f`;
both identical under `PYTHONHASHSEED` 0 and 99999 (subprocess test).

**Leakage.** The store's canonical bytes, every item's JSON and the incident's
JSON contain no fault-category, component-role, evidence-role or
expected-outcome value, no scenario ID or store fingerprint, and no hidden
field name; the envelope keys are exactly `schema_version`, `incident`,
`evidence`. A fresh process loads the canonical bytes with
`load_sealed_store` to the same fingerprint and 653 items with no
`sentinelops.simulation`/`evaluation` module loaded. Existing T1/T2 tests
unchanged and passing.

**Test results** (from `backend/`):

| Command | Result |
|---|---|
| `pytest -q tests/test_simulation_output.py` | 66 passed (first run; one E501 fixed afterwards) |
| mutation check (temporary edits to `labelling.py`, restored and compared byte for byte): window end exclusive / unhealthy condition removed / every cache edge treated as affected | 10 / 9 / 2 tests failed respectively |
| related (output, ground truth, root cause, canonical, store, loader, run, propagation, T7, scenario metadata/config, health planner, import boundaries, label leakage, mutation safety) | 1245 passed |
| `pytest -q` | **2824 passed** (2758 + 66) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 99 files already formatted |
| `git diff --check` | clean |

Six existing fingerprints unchanged: healthy MET `6d1b1f26…`, redis MET
`93ff90ab…`, propagation `e5add893…`; bundle without health checks
`2807a48c…`, health checks `9d38b10d…`, full bundle `ff934320…` (seeds 0, 7,
99999).

**Deferred:** add `simulation.labelling` to T1's `api` ban; labelling and
propagation records for the other three categories; the sealed-store fixture
file (D12); T4/T8/T9 entry-point guards (no tools yet); DOMAIN_MODEL §0 status
rows (still say `GroundTruth`/`SimulationOutput` not implemented).

## 2026-12-12 — S6.1: API import boundary and overlapping-rule test

The two approved S6 follow-ups. Test-only; no production code, contract,
evidence generation or fingerprint changed. Uncommitted.

**Files:**

- `backend/tests/test_import_boundaries.py`: `FORBIDDEN_PROJECT_MODULES["api"]`
  adds `sentinelops.simulation.labelling` (with comment); the `api`
  rule description names it. New cases: forbidden for `api` — `import`,
  `from … import`, `from sentinelops.simulation import labelling`, an import
  inside a function in `api/routes/a.py`, and two relative forms; allowed —
  lookalike `labellings` from `api`, and `simulation` modules importing
  `labelling` (absolute and from `simulation/run.py`); plus an
  `api/routes.py → api/helpers.py → simulation.labelling` chain reported at
  `api/helpers.py`. Other layers' rules unchanged.
- `backend/tests/test_simulation_output.py`: `test_an_item_matching_two_rules_raises`
  and `test_overlap_is_not_reached_by_the_approved_configuration`.

**Transitive coverage (as the T1 architecture defines it).** T1 checks every
module's direct imports (absolute, relative, nested, `TYPE_CHECKING`), so any
chain *inside* `api` is caught at the `api` module that imports `labelling`
(tested). A chain through a module `api` may import, e.g. `api →
simulation.propagation → simulation.ground_truth`, is not caught by T1; this
predates S6.1, applies equally to `ground_truth` and `run`, and is left for the
runtime T10 check or a decision to ban `simulation.*` from `api` (Decision 13
option, not approved).

**Overlapping rules.** With the approved edge endpoints no configuration can
make a service both an affected caller and an affected database, and no item
can match two of the other rules, so the test builds the conflict as a
controlled rule input: the real configuration copied with `model_copy`
(validation skipped; the test also asserts validation rejects it) with E3
retargeted to inventory-service. `label_evidence` on the real sealed store
then raises `LabellingError` for the first inventory snapshot during the
outage, with message `<evidence id> matches more than one rule: ['affected
caller snapshot during the fault', 'affected database snapshot during the
fault']`. The message holds the item ID and rule names only (asserted to
contain no category, role or outcome value); the store still verifies, keeps
its fingerprint and does not contain the message. `labelling.py` is unchanged.

**Test results** (from `backend/`):

| Command | Result |
|---|---|
| `pytest -q tests/test_import_boundaries.py` | 100 passed; the new chain test first failed (unpacked `analyse_package`'s `(scanned, violations)` in the wrong order) → 101 passed |
| same, with `labelling` temporarily removed from the `api` list (file restored) | the 6 new forbidden cases failed, as required |
| `pytest -q tests/test_simulation_output.py -k "two_rules or overlap"` | 2 passed; with the `len(matched) > 1` guard temporarily disabled (file restored, compared byte for byte) the overlap test failed |
| focused (import boundaries, simulation output, ground truth, label leakage, mutation safety) | 361 passed |
| `pytest -q` | **2836 passed** (2824 + 12) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 99 files already formatted |
| `git diff --check` | clean |

Fingerprints unchanged: healthy MET `6d1b1f26…`, redis MET `93ff90ab…`,
propagation `e5add893…`; bundle without health checks `2807a48c…`, health
checks `9d38b10d…`, full bundle `ff934320…` (seeds 0, 99999); store
`3dd2dd35…` and GroundTruth `aa377431…` pins still pass.

## 2026-12-17 — S7: Diagnostic tools engine

The six diagnostic tools of AI_INVESTIGATOR.md §5, implemented in
`backend/src/sentinelops/diagnostics/` over the sealed evidence store. They
are plain, deterministic, read-only functions; no LangGraph, FastAPI, LLM,
rules engine or evidence validator. No S1–S6.1 contract, production module
outside `diagnostics/`, evidence generator or fingerprint changed. Uncommitted.

**Files created:**

- `diagnostics/__init__.py`: public surface (six tools, request/report models, errors).
- `diagnostics/models.py`: `DiagnosticModel` base (frozen, `extra="forbid"`,
  strict), `DiagnosticRequest` (carries `incident_id`), `TimeRange`
  (inclusive, `start <= end`), `ObservedHealth`, `StatusCounts`, `CheckSummary`.
- `diagnostics/errors.py`: `DiagnosticError(DomainError)`,
  `DiagnosticInputError` (`IncidentMismatchError`, `UnknownServiceError`,
  `TimeRangeOutsideWindowError`, `MetricNotApplicableError`) and
  `TopologyMismatchError`.
- `diagnostics/context.py`: entry-point guards and read helpers.
- `diagnostics/incident.py`, `health.py`, `logs.py`, `metrics.py`,
  `dependencies.py`, `error_patterns.py`: one tool each, with its request and
  report models.
- `backend/tests/test_diagnostics.py`: 187 tests.

**Files modified (tests only):**

- `tests/conftest.py`: the topology data moved into `approved_services()`,
  `approved_dependencies()` and `approved_topology()` so module-scoped fixtures
  can build it; the three fixtures return exactly what they returned before.
- `tests/test_import_boundaries.py`: `EXTERNAL_ALLOWED` gives `diagnostics` the
  same stdlib + pydantic third-party allow-list as `domain` (LangGraph,
  LangChain, FastAPI, Starlette, httpx, Ollama, numpy rejected); the `diagnostics`
  rule description says so; `diagnostics` left the "unrestricted" parametrisation.
  20 new cases. No other layer's rule changed; the deferred api transitive gap
  is untouched.
- `tests/test_schema_label_leakage.py`: the twelve request/report models join
  `COVERED_MODELS` (T2 now covers tool output, as §6.2 planned); a test keeps
  the list equal to the request and return types of the six public tools.

### Common contract

Every tool is `tool(request, *, store[, topology]) -> Report`:

1. **Positive type guards** (`context.require_store` / `require_context`): the
   request must be exactly the tool's request model, the store exactly a
   `SealedEvidenceStore`, the topology exactly a `ServiceTopology`.
   `GroundTruth`, `SimulationOutput`, `ObservableEvidence`, a `SimpleNamespace`
   look-alike, a dict or another tool's request raise `TypeError` before any
   evidence is read (T8).
2. **Incident scope:** `request.incident_id` must equal the store's incident
   (`IncidentMismatchError`).
3. **Topology agreement:** every service the store refers to (evidence owners,
   dependency-check targets, the reported service) must be in the topology
   (`TopologyMismatchError`). The store does not keep its topology, so this is
   the check available; the health tool also rejects a dependency check that is
   not an edge of the supplied topology.
4. **§5.3 validation:** `service_id` must be a topology service
   (`UnknownServiceError`); a time range must lie inside the incident window
   (`TimeRangeOutsideWindowError`); limits are bounded by the request models.
   Omitting the time range means the whole window, and every report states the
   range it used.
5. **Bounded output:** each list has a cap and an `omitted_*` count, or a page.
6. **Evidence IDs** accompany every observation and summary.
7. **Order:** timestamp, then evidence ID, everywhere.

Errors: malformed input → Pydantic `ValidationError` (from the request model);
valid shape but wrong for this incident → `DiagnosticInputError` (§5.3: a
rejected tool call); inconsistent context → `TopologyMismatchError`; wrong
types → `TypeError`. Messages carry only identifiers, never evidence content.

### The tools

| Tool | Input | Output |
|---|---|---|
| `get_incident_details` | `incident_id`; store | ID, title, severity, status, reported service, detection time, window, evidence counts by type. No scenario, root cause, ground truth, roles or fingerprint. |
| `get_service_health` | service, optional range, `max_observations` (1–200, default 50); store, topology | `liveness`, `readiness` and one dependency signal per outgoing edge (application services only, §5.7), each listed even when unobserved: `CheckSummary`, chronological observations, status changes, response-time figures, omitted counts; `signals_without_observation`. |
| `query_service_logs` | service, optional range, `levels`, `search_text` (1–200 chars), `offset` (0–10,000), `limit` (1–100, default 20); store, topology | `total_matching`, page info (`returned`, `has_more`, `next_offset`), and the events: ID, timestamp, level, error type, trace ID, message, attributes. |
| `get_service_metrics` | service, optional `metric_names`, optional range, `max_points` (1–500, default 50); store, topology | `applicable_metrics`, `snapshot_count`, one series per metric (declaration order): unit, `observed` points, `omitted_points`, `missing_count`, `calculated` (count, min, max, mean, evidence IDs of min/max) or `None`. |
| `inspect_dependencies` | service, optional range; store, topology | outgoing edges (target, target kind, dependency kind, criticality) each with the caller's `dependency_check` and the target's own `target_liveness`/`target_readiness` summaries; incoming `dependents`; `dependencies_without_check`. |
| `analyse_error_patterns` | service, optional range, `bucket_minutes` (1–360, default 5); store, topology | level counts, problem events (warning/error/critical), first/last problem, groups by error type (levels, occurrence, repeated string attribute values, integer attribute totals), repeated `(level, error_type, message)` groups, frequency buckets covering the whole range, trace IDs shared with other incident log events. |

Semantics worth stating:

- **Missing is never healthy.** A signal without a check in the range has
  `latest_state = no_observation` and zero counts. `degraded` and `unknown`
  are reported as recorded.
- **Observed versus calculated.** Metric `observed` points are copied values;
  `calculated` statistics cover every point in the range (not only returned
  ones) within one metric and one unit; nothing is interpolated, zero-filled
  or combined across metrics. An empty window gives empty series and
  `calculated = None`. A metric the service does not report at all raises
  `MetricNotApplicableError`; a name outside `MetricName` fails the request
  model.
- **Search is literal.** `casefold` substring over message, error type and
  string attribute values; never a regex, format string or expression.
- **Counts are log events.** One summary warning may stand for many
  occurrences; the tool does not interpret attribute names, so that number is
  visible as an integer attribute total (and verbatim through the log query).
- **Shared trace IDs show co-membership in a request, not causation.**

**Why the tools do not determine root cause.** They report what the evidence
shows; deciding what it means is the investigator's job, and checking that
decision is the evidence validator's (AI_INVESTIGATOR.md §6). A tool that
named a category or a faulty component would hand the agent the rules engine's
answer (DOMAIN_MODEL.md §7 R9) and make evaluation measure the tool, not the
reasoning. Metric health is also not classified: "normal bounds" is still
undefined (ADR-013 Q-M7), so the tools give values and leave judgement out.

**Later use by the AI Investigator.** The executor (§5.3) will parse a model's
tool call with `Request.model_validate_json`, call the function with the
sealed store and topology it holds (the model never supplies them), and add
`report.model_dump(mode="json")` and the cited evidence IDs to the state. That
keeps evidence objects out of graph state (§4). `DiagnosticInputError` becomes
a rejected trace step that counts against the budget; other exceptions are
`FAILED / tool_error` (§7.3).

### Real output on the redis store (INC-AB4B24, 653 items)

- **Incident:** "Elevated response times on order-service", sev3, open,
  reported `order-service`, detected 10:35, window 10:00–12:00;
  100 snapshots, 128 logs, 425 checks.
- **Health (`redis-cache`):** liveness and readiness 25 checks each, 6 healthy
  then 19 unhealthy, latest `unhealthy`; one status change each at 10:30
  (`HC-0118`, `HC-0119`), healthy → unhealthy; no dependency signals (a cache
  performs none). Response times: 0 observed, 25 missing per signal (the
  fixture records none).
- **Logs (`order-service`):** 52 events; `search_text="CACHE"` matches 28, the
  first being `LOG-0019` at 10:30 (`CacheUnavailableError`,
  `dependency=redis-cache`, `fallback=database`).
- **Metrics (`order-service`):** 7 series × 25 points; `cache_hit_ratio` 0.7
  baseline, min 0.0, max 0.7; `cache_connection_errors_per_s` and
  `cache_fallback_requests_per_s` 0.0 to 48.0, mean 36.48. `redis-cache`:
  `applicable_metrics = ()`, no series.
- **Dependencies (`order-service`):** database (database, hard),
  inventory-service and payment-service (sync_rpc, hard), redis-cache (cache,
  soft); the redis dependency check and redis's own liveness/readiness are
  latest `unhealthy`, the other three healthy; no dependents.
- **Error patterns (`order-service`, 30-minute buckets):** 52 events, 28
  warnings, all `CacheUnavailableError` from 10:30 to 12:00; repeated values
  `dependency=redis-cache` and `fallback=database` (28 each);
  `occurrences` total 259,190 over 18 summary events; repeated messages 18
  summaries and 10 individual warnings; buckets 0 / 15 / 6 / 7; 10 traced
  warnings with 10 distinct trace IDs, none shared.

### Tests

`test_diagnostics.py` expectations are literals read off the fixture or plain
filters over the store's raw tuples, never the tools' own output. Synthetic
stores, sealed through the real `EvidenceStore`, cover what the fixture lacks
(degraded/unknown, response times, equal timestamps, shared traces, untyped
errors, bucket edges, prompt-injection text). Coverage: every tool on the real
store; empty results; unknown services; invalid and out-of-window ranges;
invalid pagination; unknown and non-applicable metric names; gaps; equal
timestamps; ordering; repeated and independent runs identical; every returned
ID exists and, with full limits, every one of the 653 items is reachable;
no hidden string (scenario ID, category, role and outcome values, both
fingerprints) in any output; store bytes, `verify()` and the fingerprint pin
unchanged; T4 signatures; T8 rejection; T10 in a fresh interpreter (store loaded
from bytes, all tools on all services, no `sentinelops.simulation`,
`evaluation`, `api`, `investigation`, LangGraph, LangChain, FastAPI, Starlette,
httpx, requests, Ollama, OpenAI or Anthropic module loaded).

**Mutation checks** (production file changed, tests run, file restored and
compared byte for byte): 24 mutants of the tools, 23 killed. Killed include
missing → healthy, exclusive range end, regex search, dropping zero values,
skipping the applicability check, double-counting a bucket edge, counting
`bool` as an integer and summarising the wrong service's liveness. The first
run left the `None`-last ordering alive (the test's groups had different
counts); a dedicated test now kills it. The survivor, dropping the evidence-ID
tie-break, is equivalent for a real store: its tuples are already in ID order
and the sort is stable. Boundary plants: `import langgraph` in a diagnostics
module fails T1; `from sentinelops.simulation import run` fails T1 and T10; a
`role` field on `LogRecord` fails T2 (3 tests); an `importlib` load of
`simulation.labelling` passes T1 (static) and fails T10.

| Command (from `backend/`) | Result |
|---|---|
| `pytest -q tests/test_diagnostics.py` | 187 passed |
| related evidence/domain/simulation tests (11 files) | 920 passed |
| `pytest -q tests/test_import_boundaries.py tests/test_schema_label_leakage.py` | 305 passed |
| `pytest -q` | **3129 passed** (2836 + 187 + 20 T1 + 86 T2) |
| `ruff check .` (repo root) | All checks passed! |
| `ruff format --check .` | 122 files already formatted |
| `git diff --check` | clean |

**Performance** (one measurement on the development machine, mean of 200
calls each, `order-service`, whole window, default limits): incident 0.005 ms,
health 0.55 ms, logs 0.12 ms, metrics 0.30 ms, dependencies 0.40 ms, error
patterns 0.21 ms. Every service tool scans the store once per call (including
the topology-agreement check); at 653 items that is negligible, and no index
was added.

### Compromises and deferred items

- **Topology is an input to every service tool**, although the brief listed
  only the store for some. §5.3 requires `service_id` validation against the
  topology, and the sealed store does not carry one.
- **Truncation keeps the earliest items**; summaries and statistics still cover
  the whole range. A "latest N" option is not provided.
- **`shared_traces` looks across the whole incident**, not only the range, so a
  trace that crosses the range edge is still linked.
- **Not done here:** T9 (canary labels end to end; needs canary scenarios and
  the investigator), the rules engine and the evidence validator, metric
  "normal bounds" (Q-M7), and output-size limits in characters (messages are
  bounded only by `LogEvent`'s 2,000 characters times the page size).
- **Docs not updated:** DOMAIN_MODEL.md §0 still lists the diagnostic tools as
  "Not implemented" and T2 as pending for tool models; AI_INVESTIGATOR.md §5.2
  still says argument names are fixed "when the tools are built". Left for the
  reviewer rather than changing architecture documents in this milestone.
- The known transitive api import-boundary gap (S6.1) remains deferred.

## 2026-12-17 — S8: Evidence validator and rules-based investigator

A deterministic evidence validator and a deterministic, rules-based baseline
investigator (`rules-v1`) for the Redis outage. **This is not an AI
investigator**: no LLM, LangGraph, Ollama, FastAPI or Flutter. It is the
baseline the AI investigator will later be compared with, using the same
tools, validator and result/trace contracts. No S1–S7 contract, generator or
fingerprint changed. Uncommitted.

**Files created:**

- `domain/claims.py`: evidence claims, a discriminated union on `kind`:
  `HealthObservationClaim`, `LogObservationClaim` (with `AttributeMatch`),
  `MetricObservationClaim`, `MetricChangeClaim` (baseline → later, with
  direction); `ProposedDiagnosis` (root cause + at most 200 claims).
- `domain/investigation.py`: `InvestigationResult` (§5.8), `InvestigationTrace`
  (§5.9: `TraceStep`, `RuleEvaluation`), `InvestigationRecord` (result + trace),
  `ValidationReport` (`ValidationRejection`, `Contradiction`, `EvidenceCoverage`),
  `ConfidenceBasis`, and the enums (`InvestigationOutcome`, `AbstentionReason`,
  `FailureReason`, `ValidationVerdict`, `RejectionCode`, `SignalAssessment`).
- `diagnostics/validator.py`: `validate_diagnosis(proposal, *, store, topology)`.
- `diagnostics/rules.py`: rules R1–R6, group combination, decision, confidence.
- `diagnostics/investigator.py`: `investigate_incident(request, *, store, topology)`.
- `tests/test_investigation.py`: 65 tests.

**Files modified:**

- `diagnostics/context.py`: `require_store_and_topology` and
  `require_topology_agreement` split out of `require_context` (same checks,
  same order; the six tools behave identically).
- `diagnostics/__init__.py`: exports `validate_diagnosis`,
  `investigate_incident`, `RulesInvestigationRequest`.
- `tests/test_import_boundaries.py`: T1 scan coverage includes the five new modules.
- `tests/test_schema_label_leakage.py`: `RulesInvestigationRequest` and
  `ValidationReport` join the strict list; `CLAIM_MODELS` (below); the
  six-tool coverage test names the six tools explicitly, and a new test covers
  every model in the signature of every public diagnostics function.

### Contract conflicts found, and how they were resolved

The S8 brief and the approved documents disagree in four places. In each case
the approved document wins; none was edited.

1. **Location.** The brief says that investigation depends "only on domain,
   evidence and diagnostics abstractions". DOMAIN_MODEL.md §2.1 puts "tools,
   rules engine, evidence validator" in `diagnostics/`, ADR-012 puts
   deterministic validation there, and T1 forbids `investigation/` →
   `diagnostics/`. The validator, rules and investigator are therefore in
   `diagnostics/`, and the result/trace/claim models are in `domain/`.
   `investigation/` stays reserved for LangGraph.
2. **Failed validation.** The brief lists it as a cause of abstention. R2 /
   ADR-011 and §5.8 make it `failed / validation_rejected`, never
   `abstained`. Implemented per R2.
3. **Unsupported category.** §5.8 allows only two abstention reasons. A
   failure that rules-v1 cannot assess is `abstained / insufficient_evidence`;
   the explanation says that only redis_outage is supported.
4. **Trace fields.** §5.9 names `duration`. A wall-clock time makes traces
   non-deterministic, so `duration_ms` exists but rules-v1 leaves it `None`.
   `rule_evaluations` is an additive trace field. `confidence` and
   `supporting/contradicting_evidence_ids` are the additions §5.8 already
   planned, plus a `confidence_basis`.

### Evidence validator

`validate_diagnosis` type-guards the proposal, the store and the topology
(T8), checks that the topology covers the store, and returns a
`ValidationReport`. It never raises for bad claims; every problem becomes a
rejection with a code, a message and the evidence IDs involved. The verdict
is `rejected` iff there is at least one rejection.

Diagnosis level:

- `unknown_component` / `incompatible_component`: the §5.4 component rules
  (`validate_root_cause_component`); redis_outage needs a cache-kind service.
- `no_supporting_evidence`: no claim survived.
- `missing_category_signal` (redis_outage): no surviving unhealthy
  liveness/readiness claim about the cache, and no unhealthy dependency check
  that targets it.
- `missing_dependency_health_evidence` (application_latency_regression,
  §5.4.1): no surviving healthy dependency-check claim from the component to
  one of its direct dependencies. "Normal bounds" stays open (Q-M7), so the
  latency half is not checked.

Per claim, after de-duplication (a set of frozen claims; duplicates are
counted, not re-checked), in this order, stopping at the first failure:

1. `foreign_incident_evidence` (ID prefix is not this incident) /
   `unknown_evidence_id`. A forged ID is rejected, never ignored.
2. `evidence_outside_window`. A sealed store cannot hold such evidence, so
   this is defence in depth and no test reaches it.
3. `evidence_type_mismatch`: e.g. a health claim citing a log.
4. `claim_not_supported`: the content does not match the record (service,
   check type, target, status; level, error type, attribute values; metric
   present and value exactly equal; for a change, same service, baseline
   strictly earlier, and the direction holds). An ID that exists but says
   something else is not support.
5. `unrelated_to_component`: evidence must be about the component, a check
   targeting it, a direct dependent, or a dependency of a direct dependent
   (the database a fallback lands on).
6. `contradicted_claim`: another observation of the same signal at the same
   instant disagrees (same check and time with a different status; same
   service and time with a different metric value). It is recorded as a
   `Contradiction`.
7. `claim_contradicts_diagnosis` (redis_outage): a healthy observation of the
   cache cited as support. Also recorded as a `Contradiction`.

`EvidenceCoverage` reports cited, unique, duplicate, valid and rejected
counts, plus the evidence types and services covered. Indexes (checks by
service/type/target/time, snapshots by service/time) are built once per call
from the immutable store, and are local to that call.

### Rules (rules-v1)

The constants are `MIN_REPEATED = 2`, `MAX_CLAIMS_PER_SOURCE = 3`,
`HIT_RATIO_DROP_FACTOR = 0.5` and `LOAD_INCREASE_FACTOR = 1.1`. Rules know
service kinds, check types, metric names and the `dependency` log attribute.
They know no evidence ID, position, scenario or label.

| Rule | Signal group | Supports when | Contradicts when |
|---|---|---|---|
| R1 `cache_reported_unhealthy` (anchor) | `component_health` | the cache's own liveness+readiness checks are `unhealthy` ≥ 2 times | checked and never unhealthy |
| R2 `caller_dependency_unhealthy` | `caller_dependency_checks` | a caller's dependency checks on the cache are `unhealthy` ≥ 2 times in the fault period | callers' checks in the period are healthy (both kinds → `mixed`) |
| R3 `caller_cache_error_logs` | `caller_error_logs` | an error type with the repeated attribute `dependency=<cache>` (from `analyse_error_patterns`), confirmed on warning+ events from `query_service_logs` | never |
| R4 `cache_hit_ratio_drop` | `caller_cache_metrics` | the lowest `cache_hit_ratio` in the period is < 0.5 × the last value before it | observed on both sides, no drop |
| R5 `cache_fallback_increase` | `caller_cache_metrics` | the highest `cache_fallback_requests_per_s` in the period is above the last value before it, and > 0 | observed on both sides, no rise |
| R6 `database_load_increase` | `downstream_load` | a database the callers use serves > 1.1 × its last `db_queries_per_s` before the period | never |

The **fault period** runs from R1's first to its last unhealthy check. A
metric rule with no point on one side is `not_observed`. Groups combine
their rules as follows: support plus contradiction gives `mixed`; otherwise
the strongest of supports > mixed > contradicts > neutral > not observed.

### Decision and abstention

The investigator never forces an answer:

- no cache anchored by R1 → `abstained / insufficient_evidence`; the
  explanation says that only redis_outage is assessed.
- more than one cache anchored → `abstained / contradictory_evidence`.
- `corroborating` = supporting groups other than the anchor;
  `contradicting` = contradicting or mixed groups.
- `contradicting > 0` and `contradicting >= corroborating` →
  `abstained / contradictory_evidence`.
- `corroborating == 0` → `abstained / insufficient_evidence`.
- otherwise propose: the root cause plus the claims of the supporting rules
  in fully supporting groups, then `validate_diagnosis`. Accepted gives
  `diagnosed`. Rejected gives `failed / validation_rejected`, and the trace
  keeps the proposal and the rejections.
- a `DiagnosticError` from a tool gives `failed / tool_error`, with the error
  recorded on its step.

### Confidence

```
score = supported / (groups_total + 1)            # coverage, smoothed: never 1.0
      × valid_claims / unique_claims              # validator acceptance
      × supported / (supported + contradicting)   # agreement
```

The score is rounded to 4 decimals. It counts independent signal groups,
not rules: R4 and R5 share a group, and adding rules to a group cannot raise
the score (this is tested). On a diagnosis, the validation factor is always
1, because any rejection gives `failed`. It is in the formula, and recorded
in `ConfidenceBasis`, so that the LLM investigator, which may be partially
correct, is scored the same way. The score is a documented heuristic, not
a calibrated probability.

### Trace

Every tool call is a real call, recorded as a `TraceStep` with these fields:

- `tool_name`
- `input_json`: the request exactly as sent
- a generic `output_summary`
- `evidence_ids`: sorted IDs from output fields named `*evidence_id(s)`,
  collected by key and never by scanning free text, since log messages are
  untrusted
- `error`
- `duration_ms`: `None`

A test replays every step's input through the tool and gets the same IDs.
`rule_evaluations` holds one entry per rule per candidate, with its
assessment, supporting and contradicting IDs, and detail. The trace also
holds the proposal, the `ValidationReport` and `final_outcome`.
`InvestigationRecord` cross-checks the result and the trace: same IDs and
outcome; `validation_rejected` only with a rejected validation; a diagnosis
equal to the accepted proposal; supporting IDs ⊆ validated IDs.

Excerpt from the real run (12 steps):

```
0 get_incident_details   {"incident_id":"INC-AB4B24"}                          0 IDs
1 get_service_health     {"…","service_id":"redis-cache","max_observations":200}  50 IDs
2 inspect_dependencies   {"…","service_id":"redis-cache"}                     0 IDs
3 get_service_health     inventory-service                                    100 IDs
4 analyse_error_patterns inventory-service                                    12 IDs
5 query_service_logs     inventory-service, warning+, "CacheUnavailableError" 28 IDs
6 get_service_metrics    inventory-service, hit ratio + fallback              25 IDs
7–10                     the same four for order-service
11 get_service_metrics   database, db_queries_per_s                           25 IDs
R1 supports: 38 of 50 liveness/readiness checks unhealthy, 10:30 to 12:00
R2 supports: 38 caller checks on redis-cache in the fault period; 0 healthy
R3 supports: CacheUnavailableError attributed to redis-cache
R4 supports: cache_hit_ratio: 2 services compared, 2 decreased
R5 supports: cache_fallback_requests_per_s: 2 services compared, 2 increased
R6 supports: db_queries_per_s: 1 service compared, 1 increased
```

### Real Redis result (`INC-AB4B24`)

- outcome `diagnosed`; root cause `redis_outage` on `redis-cache`. This
  matches the GroundTruth, which the test reads only after the run returns.
- confidence 0.8333: basis 5 of 5 groups supported, 0 contradicting, 23 of
  23 claims valid, so 5/6 × 1 × 1.
- 24 supporting evidence items: 12 HC, 6 LOG, 6 MET, across redis-cache,
  order-service, inventory-service and database. There are no contradicting
  IDs.
- the store fingerprint is unchanged (`3dd2dd35…`).
- the investigation ID `INV-B24046306894` is a SHA-256 of the incident and
  the investigator name. Repeated runs and a freshly simulated store give
  byte-identical records.

### Security and isolation

- No GroundTruth, simulation or registry import (T1 covers the new modules).
  The T10 fresh-interpreter run loads no `simulation`, `evaluation`, `api`,
  `investigation`, LangGraph, LangChain, FastAPI, Ollama or httpx module.
- T8: `GroundTruth`, `SimulationOutput`, `ObservableEvidence`, look-alikes
  and dicts are rejected as store, topology or request. T4: the signatures
  admit only the request or proposal, the store and the topology.
- T2: `RulesInvestigationRequest` and `ValidationReport` are strict. The
  `CLAIM_MODELS` (`ProposedDiagnosis`, `InvestigationResult`,
  `InvestigationTrace`, `InvestigationRecord`) carry the investigator's own
  claim, so they may use the `root_cause` name and the `RootCauseCategory`
  values, and nothing else on the label list: no roles, no `diagnose`/
  `abstain`, and no other forbidden name. A test confirms that the allowance
  is needed (matching is by exact token, so `diagnosed` ≠ `diagnose`).
- The real record contains no scenario ID, no GroundTruth or store
  fingerprint, and no evidence-role value.
- There is no execution, network or file I/O, and the store is read only.

### Tests and mutation check

`test_investigation.py` (65) covers:

- validator acceptance, and each rejection code except the unreachable
  window code
- duplicates; same-time contradictions in checks and metrics
- the §5.4.1 rule, and T8 on the validator
- the decision table and the confidence formula
- the group rule ("more rules ≠ more confidence")
- the real diagnosis, with independent claim re-checks, and the replay of
  trace steps
- determinism, the store being unchanged, and leakage
- synthetic abstentions: cache down alone; a database failure with the
  cache healthy; an empty store; healthy callers; callers disagreeing; a
  single blip; two unhealthy caches; unchanged metrics → diagnosed with
  reduced confidence (0.375)
- a forged claim injected through a rule → `failed / validation_rejected`
- a tool error → `failed / tool_error`
- the result and record invariants, T4, T8 and T10

Mutation check:

- 21 hand-made mutants over the rules, investigator and validator; 20 were
  killed.
- the `MIN_REPEATED` mutant survived at first, and a single-blip test was
  added to catch it.
- one survivor is equivalent: using `cited_evidence_ids()` instead of
  `valid_evidence_ids` for support. These are equal whenever the verdict is
  accepted, which is the only case that reaches a diagnosis.

### Validation

- `test_investigation.py`: 65 passed.
- investigation + diagnostics + boundaries + leakage: 586 passed.
- full suite: 3223 passed (3129 before S8, plus 94).
- `ruff check .`: clean; `ruff format --check .`: 128 files formatted;
  `git diff --check`: clean.

### Performance (real store, this machine, Python 3.13)

- 12 tool calls per investigation.
- 431 distinct evidence IDs returned by those calls, of 653 in the store.
- 23 claims and 24 evidence items checked by the validator.
- `investigate_incident` wall time: median 4.16 ms, min 4.05 ms, max 4.80 ms
  over 50 runs.
- `tracemalloc` peak: 639 KiB for one run. This counts Python allocations
  only, and is a rough figure rather than RSS.
- Each tool still filters the store's per-type tuples on every call. There
  is no shared index across calls, which keeps the tools independent; at 12
  calls over 653 items this is not worth optimising. The validator builds its
  two indexes once per call.

### Compromises and limitations

- One category only. Database exhaustion, dependency latency and
  application regression are not assessed; rules-v1 abstains on them.
- The thresholds are fixed heuristics, chosen in advance and not fitted.
  They work on one scenario, and generalisation is untested until more
  scenarios exist.
- Callers are the topology's direct dependents of a cache. The rules trust
  the service kind from the topology.
- R3 depends on the `dependency` log attribute. A system that does not tag
  logs that way gives `neutral`, not support.
- The confidence formula is a heuristic and is not calibrated.
- `duration_ms` is not recorded, by choice (deterministic traces).
- Pending: review of the four contract resolutions; T9 canaries; Q-M7
  normal bounds. Nothing is staged or committed.

## 2026-12-18 — S9: LangGraph AI investigator with local Ollama

The first model-based investigator (`graph-v1`): one LangGraph workflow in
`sentinelops.investigation`. It calls the six diagnostic tools, keeps an
explicit JSON-safe state and hands its structured answer to the S8
deterministic validator. It runs locally against Ollama (`qwen2.5:3b`,
already installed; nothing was downloaded). Tests use injected model doubles
and never need Ollama. Not production-ready, and its confidence is not
calibrated. Uncommitted.

### Environment inspected first

- Branch `main` at `76d79d5`; S7/S8 still uncommitted, as reported.
- Python 3.13.18 in `.venv` (uv-managed, no pip). Apple M1 Pro, 16 GB.
- Ollama 0.40.0 installed (Homebrew); the server was not running. I started
  `ollama serve` on 127.0.0.1 for the real runs.
- Local models: `qwen2.5:3b` (3.1B, Q4_K_M, 1.93 GB, tools capability,
  32k context), `qwen2.5vl:3b` (3.8B, Q4_K_M, 3.2 GB), `nomic-embed-text`.
- LangGraph was not installed. I installed `langgraph` 1.3.4 with uv, which
  brought in `langchain-core` 1.9.5, `langsmith`, `httpx` and others: 32
  packages, all free. `langchain-ollama` and the `ollama` Python package
  were **not** added: the local HTTP API needs only `urllib`.

### Contract conflicts and how they were resolved

1. **T1 versus the architecture diagrams.** T1 allowed `investigation` to
   import only `domain` and `evidence`. AI_INVESTIGATOR.md §2 and
   DOMAIN_MODEL.md §2 both draw the agent calling the tools and the
   validator, and the §2.2 table forbids only `simulation` and
   `evaluation`. Resolution: T1 now allows `investigation → diagnostics`,
   and in return restricts `investigation`'s third-party imports to stdlib,
   pydantic and langgraph (LangChain, LangSmith, requests, httpx, Ollama,
   OpenAI and Anthropic clients are all rejected).
2. **"Validate claims → not enough → gather more"** in the S9 brief versus
   §3.3 / R2 (a validation rejection is terminal and not retried).
   Resolution: validation runs exactly once. The "enough evidence?" loop is
   a deterministic `evaluate_sufficiency` node *before* the diagnosis: if
   the model concludes without having seen any evidence ID, it is sent back
   once.
3. **Ollama unavailable** has no `FailureReason` in §5.8. Resolution:
   `ModelUnavailableError` is raised (before any step, by
   `check_available`), never turned into an outcome. Adding a
   `model_unavailable` reason would change §5.8 and needs review.
4. **Model calls in the trace.** `TraceStep` is "one diagnostic tool call";
   §3.3 says formatting attempts are trace steps. Resolution: additive
   `InvestigationTrace.model_turns` (one `ModelTurn` per model call: phase,
   parsed, unvalidated hypothesis, action, linked tool step, excerpt,
   tokens, duration) and `settings` (`InvestigatorSettings`: non-sensitive
   model and limit configuration). Tool steps stay tool steps.
5. **"Agent may only cite IDs it has seen" (§4)** had no enforcement point.
   Resolution: `validate_diagnosis(..., observed_evidence_ids=None)` with a
   new rejection code `evidence_not_observed`. It is optional: rules-v1
   behaviour and records are unchanged.

### Files

Created:
- `investigation/__init__.py`: the public surface.
- `investigation/model.py`: `ChatModel` protocol, `ChatMessage`,
  `ModelReply` (with `truncated`), `ModelIdentity`, and the errors
  `ModelUnavailableError`, `ModelTimeoutError` and `ModelResponseError`.
- `investigation/ollama.py`: `OllamaConfig` and `OllamaChatModel`
  (stdlib HTTP, loopback only).
- `investigation/tools.py`: the allowlist, argument validation, execution,
  rendering and fencing.
- `investigation/schemas.py`: `AgentAction` and `DiagnosisOutput`, plus the
  JSON schemas sent to the runtime.
- `investigation/prompts.py`: the system prompt and harness messages.
- `investigation/state.py`: `InvestigationState`, `Message`, `Observation`,
  `PendingCall` and `Terminal`.
- `investigation/graph.py`: nodes, routing, limits and record assembly.
- `investigation/investigator.py`: `investigate_with_model` and
  `ModelInvestigationRequest`.
- `backend/scripts/compare_investigators.py`: the evaluation harness. It
  writes `evaluation/reports/s9_redis_comparison.json`.
- Tests:
  - `tests/ai_doubles.py`: scripted model doubles.
  - `tests/test_ai_investigator.py` (71).
  - `tests/test_t9_canaries.py` (6).

Modified:
- `domain/investigation.py`: `ModelTurn`, `ModelTurnPhase`,
  `InvestigatorSettings`, the two additive trace fields and
  `RejectionCode.EVIDENCE_NOT_OBSERVED`.
- `diagnostics/validator.py`: the `observed_evidence_ids` check.
- `pyproject.toml`: adds `langgraph>=1.3,<2.0`.
- Tests:
  - `test_investigation.py`: the T4 hint for the new keyword, plus one
    test.
  - `test_import_boundaries.py`: the investigation rule and its
    allow-list.
  - `test_schema_label_leakage.py`: AI models covered.

### Graph

```
START → initialize → retrieve_incident → agent
agent ─┬─ terminal (limit, timeout, model error) → finalize
       ├─ call_tool / unparseable reply → select_tool
       └─ conclude → evaluate_sufficiency
select_tool ─┬─ valid → execute_tool
             ├─ rejected (counted) → agent
             └─ over the tool limit → finalize
execute_tool ─┬─ ok → store_evidence → agent
              ├─ DiagnosticInputError (§5.3) → agent
              └─ any other exception → finalize          (failed / tool_error)
evaluate_sufficiency ─┬─ nothing seen yet, first time → agent
                      └─ otherwise → diagnose
diagnose ─┬─ unparseable/truncated, retries left → diagnose   (format retry)
          ├─ diagnosis, supported category → validate_claims
          └─ abstention / unsupported category / retries spent / timeout → finalize
validate_claims → finalize → END
```

| Node | Kind | Responsibility |
|---|---|---|
| initialize | deterministic | system prompt; topology summary (domain fields only) |
| retrieve_incident | deterministic | `get_incident_details` (trace step 0, not counted against the model's budget); task message with fenced incident details |
| agent | LLM | wall-clock and iteration checks; one call with the action schema; hypothesis recorded as a model turn |
| select_tool | deterministic | counts the request; tool-call limit; allowlist; strict argument parsing; duplicate-call rejection |
| execute_tool | deterministic | runs the tool on the bound store and topology; input errors are counted rejections; any other exception is terminal |
| store_evidence | deterministic | appends the fenced result and the budget note; updates `evidence_ids_seen` |
| evaluate_sufficiency | deterministic | at most one push-back when no evidence has been seen |
| diagnose | LLM + parse | `DiagnosisOutput` with bounded format retries; unsupported category → abstention; abstention → abstention |
| validate_claims | deterministic | `validate_diagnosis` with `observed_evidence_ids` |
| finalize | deterministic | `InvestigationRecord` |

**Termination:**
- Every cycle passes through `agent` (iteration limit) or `diagnose`
  (`1 + max_format_retries`).
- `recursion_limit = 2 + 4·max_iterations + attempts + 13` is a second
  bound. A test runs the longest legal path.

**Limits** (`InvestigatorLimits`; values are configuration, Q6):

| Limit | Value |
|---|---|
| max_iterations | 12 |
| max_tool_calls | 10 |
| max_format_retries | 2 |
| max_wall_clock_s | 900 |
| max_observation_chars | 6000 |
| chars_per_token | 2.5 |

**Context guard.** Before each model call, if the prompt is larger than
`(context − max_output) × 2.5` characters, the run ends
`failed / step_limit_exceeded`. Ollama otherwise silently drops the oldest
messages, which could include the system rules.

### State (`InvestigationState`)

The fields are listed in the code. Their properties:
- Everything is JSON-safe: strings, numbers, lists and frozen domain models.
- No evidence objects, store, topology or model handle; those are bound into
  the node closures (`Dependencies`).
- `extra="forbid"`.
- There is no field for scenario, seed, roles, ground truth, expected outcome
  or fingerprint.
- A test validates, serialises, pickles and deep-copies the state after every
  node.
- T2 found a chat-message field named `role` (a reserved label name), so it
  is now called `author`.

### Model integration

- `OllamaConfig` defaults:

  | Setting | Default |
  |---|---|
  | model | `qwen2.5:3b` |
  | base URL | `http://127.0.0.1:11434` |
  | temperature | 0 |
  | sampling seed | 7 |
  | context | 32,768 tokens |
  | max output | 2,048 tokens |
  | request timeout | 180 s |
  | keep_alive | 10 m |

- Constructing a config fails for a non-loopback, https, path-bearing or
  credentialed URL.
- Requests ignore proxy environment variables.
- Only `GET /api/tags` and `POST /api/chat` are used; there is no pull. A
  missing model gives `ModelUnavailableError`, with the `ollama pull`
  command quoted as something that needs approval.
- Structured output uses Ollama `format` with a JSON schema (grammar
  constrained). The reply is still parsed strictly.
- `done_reason == "length"` sets `truncated`. The agent records it as an
  unparseable action; the diagnosis step uses a format retry.
- LangSmith tracing environment variables make the investigator refuse to
  run (`InvestigationConfigError`). A test refuses every socket connect
  during a full investigation, and none is attempted.

### Prompt injection protections

- Instructions are code. The system prompt is byte-identical in every call
  (tested under attack). Untrusted text (incident title, log messages,
  attributes, error types, check details) reaches the model only inside
  `BEGIN/END UNTRUSTED DATA <tag>` fences.
- The tag is `sha256(payload)[:16]`, and the payload is single-line JSON
  (newlines escaped). Content can neither add lines nor know its own tag. A
  forged `END UNTRUSTED DATA …` line in a log stays an inert string (tested).
- The allowlist is a dict lookup on six names. Unknown names
  (`run_shell`, `get_ground_truth`, `__import__`, `../etc/passwd`,
  `Get_Service_Health`, `remediate_restart`) are rejected, counted and
  never executed (a spy proves no tool function ran). `incident_id` cannot
  be overridden. Arguments are parsed by the strict request models.
- Limits, routing and validation are code. An injected "max_tool_calls=1000"
  changes nothing (tested).
- Out-of-scope categories proposed by the model are abstentions, never
  diagnoses. A redis diagnosis still needs records that match.
- Metric snapshots are enum-keyed floats and cannot carry text (tested).
  The injection channels are logs (message, error type, attributes) and
  health-check `detail`, and all of them are fenced.

### Confidence

The S8 formula and the same five signal groups apply, so the two
investigators are comparable.

| Input | Source |
|---|---|
| supported groups | groups with at least one **validated** claim (a claim → group mapping by type, check and metric) |
| contradicting groups | groups of the IDs the model itself cited against its answer, kept only if shown and existing |
| model-stated confidence | none is requested or used |

### Validation of S9

- `test_ai_investigator.py`: 71 passed. `test_t9_canaries.py`: 6 passed.
- Focused set (AI, T9, S8, S7, T1, T2): 702 passed.
- Full suite: 3339 passed (3223 before S9).
- `ruff check .`: clean. `ruff format --check .`: 140 files.
  `git diff --check`: clean.

### Known limitations

- Prompts were adjusted five times while running against the very scenario
  that is evaluated. The changes were general (method guidance, validator
  rules, how to fill a claim), but this is still tuning on the test set.
- Only redis_outage can be validated. The other categories become
  abstentions.
- Evidence reduction (head and tail of lists, 240- or 80-character
  strings, 6,000 characters) can hide items. Tools report what was left
  out, but the model must ask again.
- Real-model results are from one scenario and one machine, and are not
  statistically meaningful.
- An Ollama failure mid-run raises and loses the partial trace.
- T9 is an isolation check, not a sandbox: it shows that these channels
  stay clean, not that no channel exists.

## 2026-12-18 — S9.1: evidence-grounded claim construction

S9's model reached the right hypothesis but wrote its own claim fields. In the
inspected run it cited one real ID (`HC-0420`) seven times, each with invented
service, target and check type, and the validator rejected all of them. S9.1
changes **who writes the facts**. The model now names a record, the
observation and its reading; a deterministic constructor copies every fact
from the stored record; the unchanged S8 validator then judges the claims.
Validation is not weakened: a construction rejection is an extra way to fail,
never a way to pass. Uncommitted.

### Phase 1: the contract as implemented (not as reported)

- `domain/claims.py`: four claim types, frozen, strict, `extra="forbid"`.

  | Claim type | Fields |
  |---|---|
  | `HealthObservationClaim` | `evidence_id`, `service_id`, `check_type`, `target_service_id`, `status` |
  | `LogObservationClaim` | `evidence_id`, `service_id`, `level`, `error_type`, `attributes` (key/value pairs) |
  | `MetricObservationClaim` | `evidence_id`, `service_id`, `metric_name`, `value` |
  | `MetricChangeClaim` | `baseline_evidence_id`, `evidence_id`, `service_id`, `metric_name`, `direction` |

- **In S9 the model generated every one of these fields**, including `kind`.
  `DiagnosisOutput.claims` was the `EvidenceClaim` union itself (max 30),
  and the graph passed it to `ProposedDiagnosis` unchanged.
- The validator (`diagnostics/validator.py`) compares each field with the
  record (`claim_not_supported` names the mismatching fields), then checks
  relevance, contradictions and the category signal. It was correct, and it
  is unchanged in S9.1.
- One finding differed from the S9 report's wording. The S9 report said the
  model "restated" claims; in fact the model also chose the claim **kind**,
  so it could pair any ID with any claim type. The validator caught that too
  (`evidence_type_mismatch`).

### Phase 2: proposal contract (`domain/claims.py`, additive)

The fields come from the existing evidence models. There is no new
vocabulary: one observation per claim type.

| `observation` | Model gives | Applies to | Built claim |
|---|---|---|---|
| `health_status` | `evidence_id`, `asserted_status: HealthStatus` | `HealthCheckResult.status` | `HealthObservationClaim` |
| `log_level` | `evidence_id`, `asserted_level: LogLevel` | `LogEvent.level` | `LogObservationClaim`, `attributes=()` |
| `metric_value` | `evidence_id`, `metric_name: MetricName` | `MetricSnapshot.values[name]` | `MetricObservationClaim` |
| `metric_change` | `baseline_evidence_id`, `evidence_id`, `metric_name`, `asserted_direction` | two snapshots | `MetricChangeClaim` |

- All four models are frozen, strict and `extra="forbid"`, and form a
  discriminated union `ClaimProposal` on `observation`.
- IDs use the domain `EvidenceId` pattern.
- At most 20 proposals; the prompt asks for 12 or fewer.
- No dicts and no free text per claim.
- A test asserts the models have no factual field (service, target, check
  type, status, level, error type, attributes, message, timestamp, value,
  direction).
- **The "interpretation" is the asserted reading** (status, level,
  direction). It is *checked* against the record and never copied. This keeps
  the model committed to what it believes the record shows. Without it, any
  observed ID would become a faithful claim and the model's understanding
  would go untested.
- `metric_value` asserts nothing: the model only picks which metric.

### Phase 3: constructor (`diagnostics/claim_construction.py`)

`construct_claims(root_cause, proposals, *, store, observed_evidence_ids)` →
`Construction(report, proposal | None)`. It is plain Python: no model, no
ground truth. Its type checks follow T4.

Per proposal, in order, stopping at that proposal's first failure:

1. **Repeats.** The same `key()` again is `duplicate_proposal` (same
   reading) or `conflicting_proposals` (different reading), with
   `related_index` pointing at the first.
2. **ID checks.** `unknown_evidence_id` if the record does not exist;
   `evidence_not_observed` if it exists but was never shown.
3. **Applicability** (`property_not_applicable`): the record type must
   fit, the metric must be present, a series must be one service, and the
   baseline must be strictly earlier. Ordering uses the records'
   timestamps; the model provides none.
4. **Reading** (`interpretation_not_supported`): the asserted status, level
   or direction must match the record. A metric that did not change is also
   refused. A mismatch is never corrected.
5. **Build** the claim from the record's fields only.

**All or nothing.** If any proposal is refused, no claim is built and the
validator is not called. Validating the survivors would turn an invalid
answer into a smaller valid one, which is exactly the silent conversion the
brief forbids.

### Phase 4: flow and failure semantics

```
diagnose → construct_claims ─┬─ all grounded → validate_claims → finalize
                             └─ any refused ─→ finalize   (failed / validation_rejected)
```

- **New node `construct_claims`.** The graph now has 11 nodes, and
  `recursion_limit` gains one node. In restated mode the node only wraps the
  model's claims into `ProposedDiagnosis`, as S9 did.
- **Refused construction.** It ends `failed / validation_rejected`. It is
  not `invalid_model_output` (that means "did not parse") and never
  `abstained` (R2). No retry is made, and the model never sees the
  rejection codes.
- **Trace.** `InvestigationTrace.claim_construction`
  (`ClaimConstructionReport`: `root_cause`, `proposals`, `rejections`) is
  additive. It has two invariants:
  - a refused construction has no `proposed_diagnosis` or `validation`;
  - an accepted construction is the proposed diagnosis, claim by claim.
- **R2 in `InvestigationRecord`.** `validation_rejected` now accepts either
  form of auditable rejection: a validator rejection or a refused
  construction. **This relaxes a §5.9 invariant and needs review.**
  Without it, a refused construction would have to be faked as a validator
  report, or validated anyway.
- **Root cause.** It still goes only through `validate_diagnosis`:
  component fit, relevance, contradictions and category signal. Tests show
  that faithful but insufficient claims are rejected
  (`missing_category_signal`, `claim_contradicts_diagnosis`,
  `incompatible_component`).

### Modes and names

- **`ClaimMode.GROUNDED`** (default) → investigator `graph-v1.1`.
- **`ClaimMode.RESTATED`** → `graph-v1`, kept unchanged as the ablation
  baseline so both can be measured on the same data in the same session.
- `investigate_with_model(..., claim_mode=...)` takes the mode. The
  investigation ID hashes the investigator name, so the two modes never
  share an ID.
- The rules investigator (`rules-v1`) and the validator are unchanged.

### Files

Created:
- `src/sentinelops/diagnostics/claim_construction.py`
- `tests/test_grounded_claims.py` (48 tests)
- `evaluation/reports/s9_1_grounded_comparison.json`

Modified:
- Source:
  - `domain/claims.py`: proposal models.
  - `domain/investigation.py`: construction report, trace field, R2.
  - `diagnostics/__init__.py`: docstring.
  - `investigation/schemas.py`: `GroundedDiagnosisOutput` and its schema.
  - `investigation/prompts.py`: `GROUNDED_DIAGNOSIS_INSTRUCTIONS`.
  - `investigation/graph.py`: `ClaimMode`, the new node, routing and names.
  - `investigation/state.py`: `construction`, phase `constructing`.
  - `investigation/investigator.py`: `claim_mode`.
  - `investigation/__init__.py`: exports and docstring.
- Tests:
  - `tests/ai_doubles.py`: `competent_script(grounded=True)`.
  - `tests/test_ai_investigator.py`: pinned to restated mode; graph edges,
    signature and name updated.
  - `tests/test_t9_canaries.py`: both modes plus a refused construction.
  - `tests/test_schema_label_leakage.py`: new models covered.
  - `tests/test_import_boundaries.py`: new module listed.
- Scripts: `scripts/compare_investigators.py`, which now covers both modes,
  precision and aggregates.

### Results

- **Tests:**
  - `test_grounded_claims.py`: 48 passed. The 18 required cases are all
    covered, plus an exact-match test over all 425 health checks, 128 logs
    and 600 metric values of the redis store.
  - `test_ai_investigator.py`: 71, pinned to restated mode.
  - `test_t9_canaries.py`: 9 (was 6).
  - Full suite **3431 passed** (3339 after S9).
  - `ruff check .` clean; `ruff format --check .` 143 files; `git diff --check`
    clean.
- **Real model** (details in AI_EXPERIMENTS.md):

  | Investigator | Accepted | Mean time | Why it failed |
  |---|---|---|---|
  | rules-v1 | 1/1 | — | — |
  | graph-v1 (restated) | 0/3 | 67 s | validator |
  | graph-v1.1 (grounded) | 0/3 | 67 s | constructor: 30 misreadings and 6 unobserved IDs over 3 runs |

  No invented fact reached a claim. **No outcome improvement.**

### Known limitations

- **All or nothing** makes one misreading fatal. That is the deliberate
  trade-off (see CHALLENGES_AND_SOLUTIONS).
- **R2 relaxation.** `validation_rejected` without a `ValidationReport`
  (refused construction) is a §5.9 change pending review.
- **Log claims carry no attributes** in grounded mode, so a log's
  dependency attribute is never asserted. The validator never needed it.
- **`metric_value` asserts nothing.** The model only picks the metric; a
  meaningless choice is caught only by relevance and category rules.
- **The restated mode stays in production code** as an ablation baseline.
  Remove it once the comparison is no longer needed.
- **Tuning on the test set.** The redis scenario remains the only scenario,
  and it was used for tuning.

## 2026-12-18 — S9.2: rules-guided AI investigation

### Design (ADR-016)

The model's role changed from explorer and author to reviewer of
deterministic candidates. The S9 and S9.1 results motivated this: 0/3
accepted, with misread pre-outage records and IDs made up by counting.

### Files

- `diagnostics/investigator.py`: the cache evaluation was extracted to a
  module-level `evaluate_cache`, shared by rules-v1 and the candidate
  analysis. The rules-v1 record is byte-identical.
- `diagnostics/candidates.py` (new):
  - `analyse` runs R1–R6 for every cache;
  - `build_bundles` copies record fields into `EvidenceFact`s from the IDs
    the rules cited;
  - `observed_facts` builds facts for records a later tool call showed.
- `domain/investigation.py` (additive): `EvidenceFact`, `RuleSummary`,
  `GroupAssessment`, `OmittedFacts`, `CandidateBundle`, `CandidateAnalysis`,
  `ReviewVerdict`, `CandidateReview`; `FailureReason.MODEL_UNAVAILABLE`;
  `ModelTurnPhase.REVIEW`; `InvestigatorSettings.max_evidence_requests`;
  trace fields `candidate_analysis` and `reviews` (excluded when unused).
- `investigation/schemas.py`:
  - `EvidenceRequest` and `ReviewOutput` (decoding order: reasoning first,
    decision last), with the `diagnoses`, `consistent` and `abstention()`
    helpers;
  - `REVIEW_SCHEMA` and `REVIEW_CONCLUDE_SCHEMA`.
- `investigation/review.py` (new): `review_problems` (unknown candidate,
  unknown or unshown IDs) and `review_record`.
- `investigation/prompts.py`:
  - `DATA_SAFETY` and `EVIDENCE_RULES` were extracted; the S9 prompts are
    byte-identical (hash-checked);
  - new: `GUIDED_SYSTEM_PROMPT`, `guided_task_message`,
    `evidence_update_message`, `guided_budget_note`,
    `review_retry_message`.
- `investigation/graph.py`:
  - `Strategy` (RULES_GUIDED default, EXPLORATORY), `GUIDED_INVESTIGATOR =
    "graph-v2"`, `InvestigatorLimits.max_evidence_requests = 3`;
  - nodes `analyse_evidence` and `review`;
  - guided routing back through `select_tool`, `execute_tool` and
    `store_evidence`;
  - `ModelUnavailableError` mid-run becomes FAILED;
  - the competing and rules-abstention gates.
- `investigation/state.py`: `Phase.REVIEWING`, `ReviewAction`, and the
  review counters.
- `investigation/investigator.py` and `__init__.py`: the `strategy`
  parameter (RULES_GUIDED requires GROUNDED) and the export.
- `scripts/compare_investigators.py`:
  - covers all 4 investigators and the 6 injection variants;
  - records timings, records examined and presented, and harness RSS;
  - adds an evaluation-only counterfactual for graph-v2's final claims.

### Exact graph

```
START → initialize → retrieve_incident → analyse_evidence
analyse_evidence → review | finalize (tool error, no candidate)
review → select_tool (request) | review (retry) | construct_claims (diagnosis)
       | finalize (abstention, withheld, limit, model error)
select_tool → execute_tool | review | finalize
execute_tool → store_evidence | review | finalize
store_evidence → review
construct_claims → validate_claims | finalize
validate_claims → finalize → END
```

The exploratory path is unchanged (agent → … → diagnose).

### Results

- Real model: graph-v2 abstained in 3/3 runs, from an inconsistent
  verdict and recommendation. Its claims would have validated in all 3.
  Details are in `AI_EXPERIMENTS.md`.
- Tests: 3546 passed.

### Known limitations

- graph-v2 can never diagnose beyond rules-v1, because of the
  rules-abstention gate.
- Only `redis_outage` candidates exist.
- The verdict and recommendation fields are redundant.
- Injection was not exercised against the real model in graph-v2, because
  no log query succeeded.

---

## 2026-12-18 — S10: FastAPI backend and Flutter Web dashboard

**Repository state found:** `main` at `9f5a65c` ("feat: add diagnostics and AI
investigation pipeline"), working tree clean, up to date with `origin/main`.
S7–S9.2 were committed, although PROJECT_OVERVIEW and the ADR index still
called them uncommitted (corrected). There was no Flutter project, and FastAPI
was not installed.

### Backend (`backend/src/sentinelops/api/`)

| Module | Role |
|---|---|
| `settings.py` | `Settings.from_env()`: DB path, catalog dir, CORS origins, Ollama model and URL; loopback-only validation |
| `catalog.py` | `IncidentCatalog.load` / `write_catalog`: manifest, topology, canonical store files, SHA-256 check, file-name pattern (no path traversal) |
| `repository.py` | SQLite `InvestigationRepository`: schema v1, start/complete/fail, get (re-validates the record), list, interrupted-run recovery |
| `service.py` | `InvestigationService.run`: rules or AI, safe error codes, one AI run at a time |
| `schemas.py` | API request/response models (extra fields forbidden) |
| `views.py` | Store, record and trace mapping; trace event ordering |
| `routes.py` | `/api/v1` handlers |
| `errors.py` | Error envelope and handlers |
| `app.py` | `create_app(settings, model_factory)`, lifespan, CORS |

Routes:

- `GET /api/v1/health`
- `GET /api/v1/incidents`
- `GET /api/v1/incidents/{incident_id}`
- `POST /api/v1/investigations`
- `GET /api/v1/investigations` (`limit`, `incident_id`)
- `GET /api/v1/investigations/{run_id}`
- `GET /api/v1/investigations/{run_id}/trace`

Other backend changes:

- `scripts/export_incidents.py` (`--check` for drift).
- `pyproject.toml`: `fastapi`, `uvicorn`, and dev `httpx`.

### Frontend (`frontend/`)

- `core/`: `AppConfig` (`SENTINELOPS_API_URL`), `ApiClient` (timeouts,
  error mapping), `JsonReader` (typed, path-reporting parsing), formatters.
- `models/`: health, incident, investigation, trace.
- `data/sentinel_repository.dart`, `state/load_state.dart`.
- `features/`: `dashboard`, `incident` (with `InvestigationLauncher`, which
  ignores a second start while one is in flight), `investigation` (result
  and trace views).
- `test/`: models, API client and repository, widgets. Fixtures are real API
  responses.

### Results

- Live API with real Ollama:
  - rules-v1: `diagnosed` `redis_outage` / `redis-cache`, confidence 0.8333,
    7.7 ms.
  - graph-v2: `abstained / insufficient_evidence`, 150996 ms. The model
    answered "insufficient" with recommendation "diagnosis" (the S9.2
    inconsistency).
  - The live trace had 15 tool calls (3 refused model requests), 5 model
    turns, 1 format retry and 1 review refused for a fabricated evidence ID.
- The headless Chrome screenshot of the release build showed the incident and
  both runs fetched from the API.

### Known limitations

- One runnable incident. The AI investigator still abstains on it with the
  3B model.
- Synchronous AI runs hold an HTTP request for minutes. No cancellation.
- The incident lifecycle status is not advanced by runs.
- No authentication: local development only, loopback CORS.

---

## 2026-12-18 — S10.1: Asynchronous runs, recovery and browser E2E

**State found:** `main` at `9d59cdf` ("feat: build SentinelOps web dashboard
and API"), clean.

**Audit findings (before changes):**
- `POST /investigations` ran the investigator in the request thread and
  blocked for the whole run (about 151 s for AI). The client timeout was
  20 minutes.
- Concurrency was a non-blocking in-memory AI lock (409); rules runs had
  no bound.
- SQLite used one connection per operation (thread-safe) with the rollback
  journal.
- A crash inside the graph lost all recorded steps (BUG-008, reproduced).
- There was no `queued` state and no shutdown marking.
- The Flutter app had no URL routes (a refresh went to the dashboard) and
  no idempotency.
- No Selenium, Playwright or chromedriver was installed. Chrome and
  `websockets` 17.4 were.

**Backend changes:**
- `investigation/investigator.py`: `on_progress` callback and
  `InvestigationProgress` (graph `stream`, same execution as `invoke`).
- `api/repository.py`, schema v2:
  - lifecycle transitions with `InvalidTransitionError`;
  - `PartialTrace`, `record_progress`;
  - request keys, `outcome_reason`;
  - WAL and `busy_timeout`;
  - v1→v2 migration;
  - `interrupt_unfinished`.
- `api/service.py`: `submit` with a submit lock, slot reservation,
  `Idempotency-Key`, daemon worker threads, best-effort progress writes,
  `shutdown`, `wait_idle`.
- `api/schemas.py`, `views.py`: `queued` status and verdict, `terminal`,
  `created_at`, `updated_at`, `elapsed_ms`, `poll_after_ms`, `progress`,
  `trace_complete`; partial `TraceView` with `run_error`; API 0.2.0.
- `api/routes.py`: POST returns 202 (or 200 for a repeated key) and 409,
  422 or 503. The trace endpoint serves partial traces.
- `api/app.py`: the lifespan exit calls `shutdown()`; CORS allows the
  `Idempotency-Key` header.

**Frontend changes:**
- `core/routes.dart`: named routes `/incidents/INC-…` and
  `/investigations/RUN-…`.
- `features/investigation/run_monitor.dart`: polling, backoff, terminal
  stop, ticking elapsed time.
- `features/incident/investigation_launcher.dart`: one key per action,
  reused only after a lost answer.
- Result progress card, partial-trace notice, connection banner,
  active-run button.
- `widgets/common.dart`: semantics labels for `InfoRow` and `ReadableText`.

**Live results:**
- Browser rules run: diagnosed `redis_outage` / `redis-cache`, 8 ms on
  the server, 0.29 s from click to result.
- Browser AI run: `abstained / insufficient_evidence`, 151239 ms, 15 tool
  calls (3 refused), 5 model turns.
- Second AI run (performance script): abstained, 140242 ms.
- Live SIGINT during an AI run: the run was marked `interrupted`, its
  12-step partial trace kept, and the process exited in about 4 s.

## 2026-12-19 — S11: Multi-fault deterministic simulation

**State found:** `main` at `9d59cdf`, with the S10.1 work uncommitted. That
work was preserved.

**Why the database fixture could not be simulated** (inspection, before
changes):
1. `validate_fault_settings` accepted fault parameters for `redis_outage`
   only, so the fixture carried none.
2. `compute_redis_outage_propagation` raised for every other category.
3. The redis health planner rejected database utilisation ≥ 1.0.
4. The redis log planner rejected `error_rate` effects.
5. `PropagationRecord`, `GroundTruth` and labelling were redis-only.

**Simulation changes:**
- `scenarios/config.py`, `models.py`, `resolver.py`: `_TimedFault` and three
  fault models with disjoint fields; `FAULT_MODEL_BY_CATEGORY`; an open
  `end_at` resolves to `window_end`.
- `fault_propagation.py` (new): exact `Fraction` effects, log streams,
  change events and the hidden record.
  - Database: working = max − leaked; failure share = 1 − working ÷ demand.
    Caller failure shares are combined over independent edges.
  - Latency: the added latency is weighted by RPC request share up the
    callers. A p99 that reaches a caller's timeout is refused.
  - Payment: the error fraction on `payment-service`, and `order-service`
    errors through edge E1.
- `log_specs/streams.py` (new): stream logs (first-N individual events plus
  summaries, then recovery) and piecewise background summaries. An effect
  boundary inside a 300 s interval is refused.
- `health_specs/observed.py` (new): `health-profile-v1`; health is derived
  from observed values only.
- `ground_truth.py`: `ServiceImpact`, three records, category ↔ record
  consistency checks.
- `fault_labelling.py` (new): the 8-rule role policy.
- `run.py`: `simulate_fault_scenario`, and the `simulate_scenario`
  dispatcher, with redis going to the unchanged path.
- Fixtures: the database fault (72 leaked connections from 10:20), and new
  latency (seed 7310) and payment (seed 3301) scenarios.

**Diagnostics:**
- `validator.py`: category rules for the three new categories; BUG-014.
- `fault_rules.py`, `fault_evaluation.py` (new): R7–R22, a per-run request
  memo, `FaultCandidate`, `arbitrate`.
- `investigator.py`: `_assess_other_categories` runs only when no cache
  anchors. `_conclude` takes the group total and rule IDs; the redis text is
  unchanged.
- `candidates.py`: `_collect` and `_fault_bundle`.
- `domain/investigation.py`: `SignalGroup` gains seven groups;
  `competing_candidates`.
- `investigation/graph.py`: per-category confidence basis from the bundle
  facts, the tie text, and the no-candidate message.

**Product:**
- `scripts/export_incidents.py` uses `simulate_scenario`; four stores were
  exported.
- The API strategy description was updated.
- Flutter fixtures were recaptured and three test files updated.

**Evaluation:**
- `scripts/s11_multi_fault_matrix.py` (new).
- A leak-check bug in the first version counted the harness's own
  `scenario` label. It was fixed, and the flags were recomputed from the
  stored data.
- A category policy-note prompt experiment was measured and reverted.

**Verified:**
- Python: 3763 passed.
- Ruff: check and format clean.
- Flutter: 68 passed; `flutter analyze` clean.
- Export: `--check` is up to date.
- `git diff --check`: clean.

## 2026-12-19 — S11 audit corrections

- `diagnostics/validator.py` (BUG-015):
  - `_onset`: the earliest observation among the category's valid signal
    claims (a metric change's later snapshot), from claims and stored
    records only.
  - `_require_healthy_dependencies(health, onset)`: counts a healthy
    dependency check only at or after the onset; stale ones are named in
    the rejection's evidence IDs.
  - `_database_contradictions`: moved out of the per-claim step (which needs
    the onset of all claims); a healthy database claim at or after the
    earliest valid unhealthy one is rejected as `claim_contradicts_diagnosis`
    with a contradiction; earlier ones stay valid. Redis's per-claim rule is
    unchanged.
- `diagnostics/investigator.py`: docstring names R7–R22, not D/P/L.
- Tests: `test_validator_temporal.py` (new, 8);
  `test_multi_fault_diagnostics.py` (+6, pins relaxed).
- Docs: ADR-019, `MULTI_FAULT_SIMULATION.md` §6.1, §8, §9.3, §9.4, §9.6;
  BUG-015; INTERVIEW_NOTES, TEST_RESULTS, DAILY_PROGRESS.

**Verified:**
- Python: 3777 passed.
- Ruff: check and format clean.
- Flutter: 68 passed; analyze and `dart format` clean.
- Export: `--check` up to date.
- `git diff --check`: clean.

- **Follow-up:** `validator._database_onset` reads the earliest unhealthy
  database readiness or dependency record in the sealed store (window
  bounded); `_database_contradictions` uses it instead of the cited claims.
  A valid unhealthy claim is still required for the pre-onset exemption.
  Python: 3781 passed.
