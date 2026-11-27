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
