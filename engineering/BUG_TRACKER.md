# Bug Tracker

---

## BUG-001: IncidentId and ServiceId accepted `bytes` input

- **Found:** 2026-11-27, by the new `tests/test_identifier_types.py`
- **Status:** Fixed (2026-11-27)
- **Symptom:** `TypeAdapter(IncidentId).validate_python(b"INC-ABCDEF")` and
  `TypeAdapter(ServiceId).validate_python(b"order-service")` succeeded instead
  of raising `ValidationError`.
  - Tests: `test_incident_id_non_string_is_rejected[bytes-incident-shaped]` and
    `test_service_id_non_string_is_rejected[bytes-service-shaped]`.
  - Result: 2 failed, 58 passed.
- **Root cause:** In lax mode, Pydantic v2 coerces `bytes` to `str` for `str`
  fields. The format check then ran on the decoded string and passed.
- **Fix:** Added `pydantic.Strict()` to both annotated types in
  `domain/identifiers.py`. JSON string input is still accepted, because strict
  mode allows JSON strings for `str`.
- **Verification:** the full suite gives 158 passed.
- **Lesson:** Pydantic's lax-mode coercions (bytes→str, int→datetime) are easy
  to miss. Domain identifier and datetime types use `Strict()`.

---

## BUG-002: Strict float attribute values accepted `Decimal`

- **Found:** 2026-11-27, by `test_unsupported_attribute_value_type_is_rejected[decimal]`
  during LogEvent development (never committed)
- **Status:** Fixed (2026-11-27)
- **Symptom:** `LogEvent(attributes={"k": Decimal("1.5")})` succeeded. The value
  was stored as float `1.5`.
- **Root cause:** In pydantic 2.14.4, `Annotated[float, Strict()]` still accepts
  `Decimal` and converts it, which can lose precision (`Decimal("0.1")` →
  `0.1000000000000000055…`). `Strict()` didn't block this, unlike `bytes→str`
  (BUG-001).
- **Fix:** a `BeforeValidator` on the float branch of `AttributeValue` requires
  `isinstance(value, float)`. Ints still match the strict int branch, and JSON
  numbers are unaffected.
- **Verification:** `test_log_event.py` 159 passed; full suite 435 passed.
- **Lesson:** `Strict()` does not mean "exact type" for every Pydantic type.
  Each accepted type needs a test against near-miss inputs.

---

## BUG-003: HealthCheckResult `response_time_ms` and `detail` accept lax coercions and infinity

- **Found:** 2026-11-28, by manual probing during the Evidence milestone cleanup
  (not by a test)
- **Status:** **Fixed** (2026-11-28, developer-authorized). Logged Open
  earlier the same day.
- **Symptom** (`domain/health_check.py:18-19`, observed with pydantic 2.14.4):
  - `response_time_ms="12.5"` → stored as `12.5` (str coerced to float).
  - `response_time_ms=True` → stored as `1.0` (bool coerced to float).
  - `response_time_ms=float("inf")` → accepted. `ge=0` rejects NaN but not `+inf`.
  - `detail=b"x"` → stored as `"x"` (bytes decoded to str, the BUG-001 pattern).
- **Impact:**
  - `model_dump_json()` emits `inf` as `null`, so a JSON round trip silently
    changes the value from `inf` to `None` without an error.
  - `json.dumps(..., allow_nan=False)`, the §6.5 canonical serialization rule,
    raises `ValueError: Out of range float values are not JSON compliant: inf`.
    A store holding such a result could not be fingerprinted.
- **Root cause:** both fields use lax-mode `float` / `str`. The `LogEvent`
  fields were made strict (BUG-001, BUG-002); these weren't.
- **Regression tests first:** 36 tests added to `tests/test_health_check.py`.
  Run against the unfixed code: **12 failed, 46 passed**. Failures: `+inf`;
  `"12.5"`, `"inf"`, `True`, `False`, `b"12.5"` for `response_time_ms`;
  `bytes`, `bytearray` for `detail`; JSON `Infinity`, `"12.5"`, `"inf"`, `true`.
  NaN and `-inf` already failed `ge=0`; those tests now guard them explicitly.
- **Fix** (`domain/health_check.py`, the `LogEvent` pattern):
  - `response_time_ms: Annotated[float, Strict(), Field(ge=0, allow_inf_nan=False)] | None = None`
  - `detail: Annotated[str, Strict(), StringConstraints(max_length=500)] | None = None`
  - Ints are still accepted and stored as `float` (strict float allows int).
    JSON numbers and strings are still accepted.
- **Verification:** `test_health_check.py` 58 passed; full suite **473 passed**;
  Ruff lint passed; 28 files already formatted; `git diff --check` clean.
  A JSON round trip preserves the value; `0.0` serializes as `0.0`, not `null`;
  invalid values can no longer be constructed, so they can't serialize as `null`.
- **Refinement (2026-11-28, developer-authorized): reject `Decimal`.** After
  the fix above, a finite `Decimal` was still accepted (`Decimal("1.5")` →
  `1.5`), as in BUG-002.
  - Tests first: `test_decimal_response_time_is_rejected` (6 cases: `1.5`, `0`,
    `12`, `Infinity`, `-Infinity`, `NaN`). Against the code at that point:
    **3 failed, 61 passed**. The 3 finite cases failed; the non-finite ones were
    already rejected.
  - Fix: `ResponseTimeMs` type alias with a `BeforeValidator(_require_int_or_float)`.
    It's adapted from BUG-002's `log_event._require_float`, which can't be
    reused as is because it rejects ints, and ints must stay accepted here.
    `bool` is rejected explicitly because it's an `int` subclass. `LogEvent` is unchanged.
  - Verification: `test_health_check.py` 64 passed; full suite **479 passed**;
    Ruff lint passed; 28 files already formatted; `git diff --check` clean.
    `None` is still accepted, `-1` rejected, and JSON `12` round-trips as `12.0`.
- **Lesson:** every float field that reaches canonical serialization needs
  `allow_inf_nan=False`. `ge=0` rejects NaN but not `+inf`.

---

## BUG-004: Healthy baseline v2 `db_queries_per_s` derivation was inconsistent

- **Found:** 2026-12-05, during the M5 review of healthy-baseline values.
- **Status:** Fixed (2026-12-05, ADR-013 D22, D23).
- **Symptom:** `healthy-baseline-v2` had `db_queries_per_s = 163.2`, derived as
  "order 120 + payment 36 + inventory cache misses 7.2 (72 × 0.10)".
- **Root cause:** the derivation applied the cache model inconsistently.
  - It counted all order requests at the database, but none of order's cache misses.
  - It counted only inventory's cache misses, although E5's request share is 1.00.
  - It applied the 10 % miss rate to all inventory requests, although only 90 %
    use the cache (E6 share 0.90).
  - The documents did not state whether a cache hit replaces the database
    access, so two consistent readings existed.
- **Fix:**
  - **Decision (D22):** the developer chose the cache-path read rule: an extra
    read per cache-using request, and a miss adds one database read.
  - **Value:** 248.88 queries/s, in `healthy-baseline-v3` (D23).
  - **History:** the old value and its reasoning are kept in DOMAIN_MODEL §5.6
    and ADR-013 D15.
- **Regression tests:**
  - `test_metric_baseline.py::test_database_query_rate_follows_cache_path_reads`
    recomputes the value from the §3.2 defaults and the baseline request rates.
  - `test_per_caller_query_contributions` checks 134.4, 36 and 78.48.
  - `test_metric_generator.py::test_healthy_database_query_rate_is_d22_value`
    checks every generated database snapshot.
- **Lesson:** a designed value needs its derivation written as a formula that
  a test can recompute, not as prose.

---

## BUG-005: Project status documents disagreed with Git about S7–S9.2

- **Found:** 2026-12-18, S10 repository inspection.
- **Status:** Fixed (2026-12-18).
- **Symptom:** PROJECT_OVERVIEW said S7–S9.2 were "implemented, not
  committed", and the ADR index omitted ADR-016. `git log` shows them in
  `9f5a65c` and the tree was clean.
- **Root cause:** status lines were written before the commit and not
  updated after it.
- **Fix:** status corrected with the commit hash. ADR-016 and ADR-017 added
  to the index.
- **Lesson:** verify status claims against `git log` at the start of a
  milestone.

## BUG-006: Expected "model unavailable" logged a full traceback

- **Found:** 2026-12-18, S10 smoke test with Ollama stopped.
- **Status:** Fixed (2026-12-18).
- **Symptom:** every AI run without Ollama printed a multi-screen urllib
  traceback in the server log. The client response was correct and safe.
- **Fix:** `ModelUnavailableError` and `InvestigationConfigError` are logged
  as one warning line. Tracebacks are kept for unexpected errors only.

## BUG-007: Incident detail lacked the strategy descriptions the UI needs

- **Found:** 2026-12-18, while building the Flutter incident screen.
- **Status:** Fixed (2026-12-18).
- **Symptom:** the investigator selector needed labels and descriptions that
  only `GET /incidents` returned. The alternative was hard-coding them in
  Flutter.
- **Fix:** `IncidentDetail.strategies` added, and the fixtures re-captured.
  The fixture contract test covers it.
