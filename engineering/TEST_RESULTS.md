# Test Results

Actual results of executed commands only.

---

## 2026-11-27 — Incident domain model

Environment: Python 3.13.18 (`.venv`), pytest 9.2.0, ruff 0.17.6, pydantic 2.14.4.
Commands run from `backend/`.

**Baseline before changes:**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | 14 passed |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | 5 files already formatted |

**After implementation, first run:**

| Command | Result |
|---|---|
| `pytest -q` | 98 passed in 0.18s |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **2 files would be reformatted** (`domain/incident.py`, `tests/test_incident.py`), layout only |

Fixed by running `ruff format .` (2 files reformatted, no logic change).

**Final run:**

| Command | Result |
|---|---|
| `pytest -v` | **98 passed in 0.09s** (14 identifier + 84 incident) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 9 files already formatted |

Lifecycle coverage: 7/7 permitted and 18/18 forbidden transition pairs, each a
separately named test case.

---

## 2026-11-27 — Identifier type tests (TypeAdapter)

Commands run from `backend/`.

**First run of the new file only** (`pytest -q tests/test_identifier_types.py`):
2 failed, 58 passed. Both failures were `bytes` inputs accepted (BUG-001).

**After fix (`Strict()` on both types), full suite:**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | **158 passed in 0.08s** |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | 10 files already formatted |

Per file: `test_identifier_types.py` 60, `test_identifiers.py` 14, `test_incident.py` 84.

---

## 2026-11-27 — Service, Dependency, and Topology Tests

Commands run from the repository root with `.venv` activated.

| Test group | Result |
|---|---:|
| `test_service.py` | 15 passed |
| `test_dependency.py` | 7 passed |
| `test_topology.py` | 20 passed |
| Complete backend test suite | **200 passed** |

Topology coverage includes:

- Valid five-service, seven-edge topology.
- Tuple storage and immutability.
- Duplicate service IDs and dependency edges.
- Unknown dependency source and target.
- Incompatible dependency target kinds.
- Cycle rejection.
- Outgoing and incoming dependency queries.
- Direct and indirect transitive dependents.
- Unknown service ID rejection.
- Exact approved E1–E7 edge semantics.

Final validation:

| Command | Result |
|---|---|
| `pytest -v` | **200 passed in 0.12s** |
| `ruff check backend` | All checks passed |
| `ruff format --check backend` | 16 files already formatted |

The topology-specific test run also passed: 20 tests.

---

## 2026-11-27 — LogEvent evidence model

Commands run from the repository root. Environment unchanged (Python 3.13.18,
pytest 9.2.0, ruff 0.17.6, pydantic 2.14.4).

**Baseline before changes** (from `backend/`): `pytest -q` 276 passed; ruff check passed; 26 files already formatted.

**First run** of `pytest -v backend/tests/test_log_event.py`: 1 failed, 158
passed. The failure was `[decimal]`, i.e. BUG-002.

**Final run:**

| Command | Result |
|---|---|
| `ruff format backend` | 1 file reformatted, 27 files left unchanged |
| `pytest -v backend/tests/test_log_event.py` | **159 passed in 0.07s** |
| `pytest -v backend/tests` | **435 passed in 0.16s** |
| `ruff check backend` | All checks passed! |
| `ruff format --check backend` | 28 files already formatted |
| `git diff --check` | no output (exit 0). Covers tracked files only; the new untracked files were checked separately for trailing whitespace (0 matches). |

Per file: dependency 7, evidence 9, evidence_identifier 25, health_check 22,
health_check_validation 11, health_enums 9, identifier_types 60, identifiers 14,
incident 84, **log_event 159**, service 15, topology 20.

---

## 2026-11-28 — Evidence Domain Models milestone cleanup

Commands run from `backend/`. Environment: Python 3.13.18 (`.venv`), pytest
9.2.0, ruff 0.17.6, pydantic 2.14.4. The 2026-11-27 results above (435 passed)
are historical and unchanged.

**Baseline before changes (inspection):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | 437 passed in 0.12s |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | 28 files already formatted |

437 = 435 + 2 tests added to `test_evidence.py` since the previous run
(`test_health_check_rejects_log_evidence_id`,
`test_log_event_rejects_health_check_evidence_id`).

**Change:** test rename only (`test_transitive_dependents_of_redis` →
`test_transitive_dependents_of_redis_cache`). The test count is unchanged.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | **437 passed in 0.13s** |
| `../.venv/bin/python -m pytest -q tests/test_topology.py` | 20 passed in 0.01s (includes `test_transitive_dependents_of_redis_cache` PASSED) |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | **28 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. Tracked files only; edited journal files also scanned for trailing whitespace: 0 matches. |

Per file: dependency 7, evidence 11, evidence_identifier 25, health_check 22,
health_check_validation 11, health_enums 9, identifier_types 60, identifiers 14,
incident 84, log_event 159, service 15, topology 20.

**Manual probes (not part of the suite), pydantic 2.14.4:**

| Probe | Observed |
|---|---|
| `HealthCheckResult` with `LOG` / `MET` ID | rejected (`ValidationError`) |
| bare `Evidence` with `MET` ID | accepted (`EVIDENCE_TYPE = None`) |
| `LogEvent` JSON / Python round trip `==` original | `True` / `True` |
| `HealthCheckResult` JSON round trip `==` original | `True` |
| `hash` / `pickle.dumps` / `copy.deepcopy` / `model_copy(deep=True)` on `LogEvent` | all `TypeError` |
| `model_copy(update=...)` with invalid values | succeeds, no validation (see IMPLEMENTATION_LOG) |
| `HealthCheckResult.response_time_ms` = `"12.5"` / `True` / `inf` | accepted as `12.5` / `1.0` / `inf` (BUG-003, Open) |

---

## 2026-11-28 — BUG-003 fix (HealthCheckResult)

Commands run from `backend/`. Environment unchanged (Python 3.13.18, pytest
9.2.0, ruff 0.17.6, pydantic 2.14.4). Previous results above are unchanged.

**Baseline:** 437 passed (previous section).

**Regression tests against the unfixed code** (`pytest -q tests/test_health_check.py`):
**12 failed, 46 passed in 0.06s**. Failed cases: `test_non_finite_response_time_is_rejected[inf]`,
`test_non_numeric_response_time_is_rejected[numeric-string|inf-string|true|false|bytes]`,
`test_non_string_detail_is_rejected[bytes|bytearray]`,
`test_json_rejects_invalid_response_time[Infinity|"12.5"|"inf"|true]`.

**After the fix, first full run:**

| Command | Result |
|---|---|
| `pytest -q tests/test_health_check.py` | 58 passed in 0.02s |
| `pytest -q` | 473 passed in 0.13s |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **1 file would be reformatted** (`tests/test_health_check.py`, layout of two `.replace()` chains), 27 files already formatted |

Fixed by `ruff format tests/test_health_check.py` (1 file reformatted, layout only).

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | **473 passed in 0.14s** |
| `../.venv/bin/python -m pytest -q tests/test_health_check.py` | 58 passed in 0.02s |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | **28 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0 |

Per file: dependency 7, evidence 11, evidence_identifier 25, **health_check 58**,
health_check_validation 11, health_enums 9, identifier_types 60, identifiers 14,
incident 84, log_event 159, service 15, topology 20. Total 473 (437 + 36).

**Manual probe after the fix:** `response_time_ms=Decimal("1.5")` → accepted as
`1.5`; `Decimal("Infinity")` → rejected. Not covered by BUG-003 (see BUG_TRACKER).

---

## 2026-11-28 — BUG-003 refinement (reject Decimal)

Commands run from `backend/`. Environment unchanged. Previous results above are unchanged.

**New tests against the code before the refinement** (`pytest -q tests/test_health_check.py`):
**3 failed, 61 passed in 0.05s**. Failed: `test_decimal_response_time_is_rejected[finite|zero|integral]`.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q tests/test_health_check.py` | 64 passed in 0.03s |
| `../.venv/bin/python -m pytest -q` | **479 passed in 0.15s** |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | **28 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0 |

Total 479 = 473 + 6. Per file: health_check 64; all other files unchanged.

Manual spot-checks: `response_time_ms=None` → `None`; `-1` → `ValidationError`;
JSON round trip of `12` → `12.0`.

---

## 2026-11-28 — Strict text validation policy

Commands run from `backend/`. Environment unchanged (Python 3.13.18, pytest
9.2.0, ruff 0.17.6, pydantic 2.14.4). Previous results above are unchanged.

**Baseline:** `pytest -q` 479 passed in 0.14s; `ruff check .` All checks passed!; `ruff format --check .` 28 files already formatted.

**New tests against the unfixed code** (`pytest -q tests/test_service.py tests/test_incident.py tests/test_log_event.py`):
**4 failed, 290 passed in 0.14s**. Failed: `test_non_string_display_name_is_rejected[bytes|bytearray]`,
`test_non_string_title_type_is_rejected[bytes|bytearray]`.

**After the fix, first run:** `pytest -q` 515 passed in 0.14s; `ruff check .`
passed; `ruff format --check .` **1 file would be reformatted** (`tests/test_incident.py`,
one `.replace()` chain). Fixed with `ruff format tests/test_incident.py` (1 file reformatted, layout only).

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | **515 passed in 0.15s** |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | **28 files already formatted** |
| `git diff --check` | no output, exit 0. Tracked files only; untracked `tests/test_log_event.py` scanned separately for trailing whitespace: 0 matches. |

Total 515 = 479 + 36. Per file: dependency 7, evidence 11, evidence_identifier 25,
health_check 64, health_check_validation 11, health_enums 9, identifier_types 60,
identifiers 14, **incident 98** (+14), **log_event 166** (+7), **service 30** (+15), topology 20.

---

## 2026-11-28 — Domain error consistency (health-check topology validation)

Commands run from `backend/`. Environment unchanged. Previous results above are unchanged.

**Baseline:** `pytest -q` 515 passed in 0.14s; `ruff check .` All checks passed!; `ruff format --check .` 28 files already formatted.

**Tests written first** (`pytest -q tests/test_health_check_validation.py`): collection error,
`ImportError: cannot import name 'HealthCheckTopologyError' from 'sentinelops.domain.errors'`.

**After the fix:** `ruff format` on the three changed files: 1 file reformatted
(`domain/errors.py`, one signature joined onto a line), 2 unchanged.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q tests/test_health_check_validation.py` | 29 passed in 0.02s |
| `../.venv/bin/python -m pytest -q` | **533 passed in 0.16s** |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | **28 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. Untracked changed files also scanned for trailing whitespace: 0 matches. |

Total 533 = 515 + 18. Per file: **health_check_validation 29** (+18); all other files unchanged.

---

## 2026-11-28 — Evidence mutation safety review

Commands run from `backend/`. Environment unchanged. Previous results above are unchanged.

**Baseline:** `pytest -q` 533 passed in 0.15s; `ruff check .` All checks passed!; `ruff format --check .` 28 files already formatted.

**New file only:** `pytest -q tests/test_evidence_mutation_safety.py` → 21 passed in 0.02s;
`ruff check` passed; `ruff format --check` 1 file already formatted.

**Check that the tests can fail (manual, not in the suite):** `assert_deeply_immutable`
on `model_construct` instances: plain-dict `attributes` → detected
(`field 'attributes' holds mutable dict`); list inside the proxy → detected
(`attributes['k'] is mutable list`). The scanner's ability to fail is covered in-suite by 7 self-tests.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `../.venv/bin/python -m pytest -q` | **554 passed in 0.16s** |
| `../.venv/bin/ruff check .` | All checks passed! |
| `../.venv/bin/ruff format --check .` | **29 files already formatted** (one new test file) |
| `git diff --check` (repo root) | no output, exit 0. New untracked test file scanned separately for trailing whitespace: 0 matches. |

Total 554 = 533 + 21. Per file: **evidence_mutation_safety 21** (new); all others unchanged.

---

## 2026-12-02 — Phase 1 documentation cleanup

Documentation-only change; no production code or tests modified. Commands run
from the repository root with `.venv` activated. Environment unchanged.
Previous results above are unchanged.

**Baseline (before changes):** `pytest -q` 554 passed in 0.23s.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q` | **554 passed in 0.20s** |
| `ruff check backend` | All checks passed! |
| `ruff format --check backend` | **29 files already formatted** |
| `git diff --check` | no output, exit 0. New untracked `docs/architecture/AI_INVESTIGATOR.md` scanned separately for trailing whitespace: 0 matches. |

Total unchanged at 554.

---

## 2026-12-03 — Investigator workflow defaults (documentation)

Documentation-only change; no production code or tests modified. Commands run
from the repository root with `.venv` activated. Environment unchanged.
Previous results above are unchanged.

| Command | Result |
|---|---|
| `pytest -q` | **554 passed** |
| `ruff check backend` | All checks passed! |
| `ruff format --check backend` | **29 files already formatted** |
| `git diff --check` | no output, exit 0. Untracked `docs/architecture/AI_INVESTIGATOR.md` scanned separately for trailing whitespace: 0 matches. |

## Scenario Foundation and Fixture Loader

### Test Results
- FaultCategory tests: 6
- ScenarioDefinition tests: 24
- ScenarioRegistry tests: 12
- Scenario fixture validation: 1
- Scenario loader tests: 10

### Full Regression Suite
- Total: 601 passed
- Failed: 0

### Quality Checks
- Ruff check: passed
- Ruff format check: passed
- Git diff check: passed

### Atomic Loading Regression Coverage
- Invalid fixture does not partially register scenarios.
- Duplicate fixture does not partially register scenarios.

---

## 2026-12-04 — Deterministic simulation metric generation

Commands run from `backend/` (`../.venv/bin/...`), plus `git diff --check` from
the repository root. Environment: Python 3.13.18, pydantic 2.14.4. Previous
results above are unchanged.

**Baseline before changes:**

| Command | Result |
|---|---|
| `pytest -q` | 688 passed in 0.22s |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **4 files would be reformatted**, 44 files already formatted |

**After `ruff format` on the 4 files and the `redis` → `redis-cache` rename:**
`pytest -q` 688 passed in 0.28s.

**New test files (targeted runs):**

| File | Result |
|---|---|
| `tests/test_metric_baseline.py` | 39 passed in 0.02s |
| `tests/test_metric_effects.py` | 43 passed in 0.02s |
| `tests/test_metric_generator.py` | 81 passed in 0.45s (includes 3 subprocess runs with `PYTHONHASHSEED` 0, 1, 12345) |

**Mutation check (manual, not in the suite).** Each change was made to
`generator.py`, run against `test_metric_generator.py`, then reverted. The file
was restored (verified with `diff`).

| Mutation | Result |
|---|---|
| Service-major instead of timestamp-major order | 2 failed |
| ID limit off by one (`> 9999 + 1`) | 2 failed |
| Force an irregular final `window_end` timestamp | 2 failed |
| Skip the effect-outside-window check | 2 failed |
| Services not sorted | 4 failed |

**First lint run:** `ruff check .` found 3 issues in `test_metric_generator.py`
(unused `hashlib` import, 2 × B905 `zip()` without `strict=`). Fixed with
`itertools.pairwise`, `zip(..., strict=True)`, and import sorting
(`ruff check --fix`, I001).

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q` | **851 passed in 0.72s** |
| `pytest -q tests/test_metric_registry.py tests/test_metric_definition_loader.py tests/test_evidence_mutation_safety.py` | 70 passed in 0.05s |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **54 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. New untracked files scanned separately for trailing whitespace: 0 matches. |

Total 851 = 688 + 39 + 43 + 81.

---

## 2026-12-04 — M1: T1 import-boundary test

Commands run from `backend/` unless noted. Environment unchanged.

**Baseline:** `pytest -q` 851 passed (end of the previous milestone; M0 was documentation only).

**First run** of `pytest -q tests/test_import_boundaries.py`: **16 failed, 67 passed**.
This was an analyser defect, not a boundary violation: `from X import Y` reported
both `X` and `X.Y`. Fixed so that each imported name gives at most one violation.

**Checks that the test can fail (manual; not in the suite):**

- In a scratch **copy** of `src/sentinelops`, three violations were planted:
  - `evidence → ..simulation.metrics.models` (relative import);
  - `domain → numpy`;
  - `simulation → sentinelops.evaluation`.
- `analyse_package` scanned 29 modules and reported exactly those 3 violations.
- The copy was then deleted.
- `pytest -q backend/tests/test_import_boundaries.py` from the repository root and from `/`: 83 passed each time.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q tests/test_import_boundaries.py` | 83 passed in 0.15s (T1 on production code: 0 violations) |
| `pytest -q` | **934 passed in 0.83s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **55 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. The new untracked test file was scanned separately for trailing whitespace: 0 matches. |

Total 934 = 851 + 83.

---

## 2026-12-04 — M2: MetricSnapshot moved to domain

Commands run from `backend/`. Environment unchanged. Baseline: 934 passed.

**Behaviour fingerprint** (scratch script; not in the suite): before and after
the move, 30 lines each, `diff` empty. The generator digest over 125 snapshots
is `e98023dc050d52e99b887e9da3dfe0e0abafb895f5c3e9a71ff14e7c3b1fa2e7` both times.

**First lint run after the move:** `ruff check .` gave 1 error, E501 on the new
module docstring (101 > 100). Shortened; the fingerprint was re-run and is
still identical.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q tests/test_metric_snapshot.py` | 16 passed |
| `pytest -q tests/test_evidence.py tests/test_evidence_mutation_safety.py tests/test_evidence_identifier.py` | 70 passed |
| `pytest -q tests/test_import_boundaries.py` | 83 passed. T1: 28 modules scanned (`domain.metric_snapshot` in, `simulation.metrics.models` gone), 0 violations. |
| `pytest -q` | **947 passed in 0.88s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **55 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. The new untracked module was scanned separately for trailing whitespace: 0 matches. |

Total 947 = 934 + 13 (test_evidence +7, test_evidence_mutation_safety +6).

---

## 2026-12-04 — M3: domain MetricName and metric registry

Commands run from `backend/`. Environment unchanged. Baseline: 947 passed.

**New tests:** `tests/test_metric_name.py` and `tests/test_metric_spec_registry.py`,
87 tests. They passed on the first run.

**Checks that the tests can fail (manual; not in the suite).** Each mutation
was made to `metric_registry.py`, run against `test_metric_spec_registry.py`,
then reverted (restore verified with `diff`):

| Mutation | Result |
|---|---|
| Invent applicability: `request_rate_rps` application = applicable | 1 failed |
| Invent bounds: `db_queries_per_s` maximum = 1e6 | 1 failed. A first attempt used a GNU-only `sed` address that did nothing on macOS (66 passed); it was redone with Python and the mutation confirmed applied. |
| Drop the D5 dependency condition | 2 failed |
| TBD → not applicable: `latency_p99_ms` database | 1 failed |

**MetricSnapshot and generator unchanged:** the M2 behaviour fingerprint script
was re-run, and its output is identical to the pre-M2 baseline (30 lines, same
generator SHA-256).

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q tests/test_metric_name.py tests/test_metric_spec_registry.py` | 87 passed in 0.11s |
| `pytest -q` (all 7 existing metric test files) | 250 passed in 0.55s |
| `pytest -q tests/test_import_boundaries.py` | 83 passed. T1: 30 modules scanned, 0 violations. |
| `pytest -q` | **1034 passed in 0.96s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **59 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. The 4 new untracked files were scanned separately for trailing whitespace: 0 matches. |

Total 1034 = 947 + 87.
