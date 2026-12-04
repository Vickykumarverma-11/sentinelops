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
