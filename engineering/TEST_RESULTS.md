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

---

## 2026-12-04 — M4: metric validation and registry integration

Commands run from `backend/` (`../.venv/bin/...`), plus `git diff --check` from
the repository root. Environment: Python 3.13.18, pydantic 2.14.4.

**Baseline before changes:** `pytest -q` 1034 passed; `ruff check .` passed; 59 files already formatted; `git diff --check` clean.

**Tests written first, run against the unchanged code**
(`pytest -q --continue-on-collection-errors`):

- **137 failed, 879 passed.**
- 3 modules could not be collected, because the new errors and functions did
  not exist yet: `test_metric_snapshot_topology.py`, `test_metric_baseline.py`
  and `test_metric_generator.py`.

**Implementation in steps (targeted runs):**

| Step | Command | Result |
|---|---|---|
| Registry metadata (D11, D14) | `pytest -q tests/test_metric_spec_registry.py tests/test_metric_name.py` | 96 passed |
| Snapshot model | `pytest -q tests/test_metric_snapshot.py tests/test_evidence.py tests/test_evidence_mutation_safety.py` | 164 passed |
| Topology validator | `pytest -q tests/test_metric_snapshot_topology.py tests/test_health_check_validation.py` | 77 passed |
| Effects + old registry | `pytest -q tests/test_metric_effects.py tests/test_metric_registry.py` | first run **1 failed** (`bytes-metric-name`: lax enum validation decoded bytes); after the string check, `test_metric_effects.py` 47 passed |
| Baseline | `pytest -q tests/test_metric_baseline.py` | 43 passed |
| Generator | `pytest -q tests/test_metric_generator.py` | 89 passed |

**First lint run:** 3 errors:

- E501 in the generator docstring;
- E501 in `test_metric_snapshot_topology.py`;
- I001 in `test_metric_generator.py`.

`ruff format --check` reported 4 files that would be reformatted. Fixed by
re-wrapping the docstring, `ruff check --fix --select I` and `ruff format .`
(4 files reformatted, layout only).

**Checks that the tests can fail (manual; not in the suite).**

- Each mutation was applied to the source and run against the four metric test
  files, then the file was restored from a copy.
- The final full suite run below confirms that every file was restored.

| Mutation | Result |
|---|---|
| D5 cache-dependency condition dropped | 47 failed |
| TBD treated as applicable | 76 failed |
| Missing-metric check removed | 10 failed |
| Utilisation consistency check removed | 3 failed |
| Whole-number check removed | 8 failed |
| Minimum bound check removed | 18 failed |
| `int` not normalised to `float` | 3 failed |
| D16 skip removed (all services emit) | 36 failed |

**Generator fingerprint.**

- Scratch script, not in the suite. It covers the approved topology,
  `INC-A1B2C3`, 10:00–12:00 UTC, a 5-minute interval and no effects.
- SHA-256 is taken over the newline-joined `model_dump_json()`.
- This hash method differs from the M2 script, so it is not comparable with `e98023dc…`.

| | Before M4 | After M4 (two runs, identical) |
|---|---|---|
| Snapshots | 125 (`MET-0001`…`MET-0125`) | 100 (`MET-0001`…`MET-0100`) |
| Services | 5 | 4 (`redis-cache` has none, D16) |
| Payload SHA-256 | `7c43e27182b45ae524a676091302951192d6065e7faffd7b4775bca0d45bd717` | `c5fd56eae757867af2c5d1d3752dfcb6638be39610e382861fe59ed1946bd4bf` |
| (timestamp, service) SHA-256 | `4a1cd2aa…` | `c91b9e61…`, equal to the before-sequence with `redis-cache` rows removed |

**Domain import isolation:** importing `sentinelops.domain.metric_snapshot`
loads only `sentinelops.domain.*` modules (9 modules).

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q` on the 10 metric test files | 508 passed in 1.00s |
| `pytest -q tests/test_import_boundaries.py tests/test_evidence.py tests/test_evidence_mutation_safety.py` | 128 passed (T1: 0 violations) |
| `pytest -q` | **1205 passed in 1.31s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **60 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. The new untracked `tests/test_metric_snapshot_topology.py` was scanned separately for trailing whitespace: 0 matches. |

Total 1205 = 1034 + 171. Current per-file counts:

- metric_snapshot 119;
- metric_snapshot_topology 48 (new);
- metric_spec_registry 75;
- metric_baseline 43;
- metric_effects 47;
- metric_generator 89;
- metric_registry 30;
- evidence 18;
- evidence_mutation_safety 27.

---

## 2026-12-04 — M4 audit fixes

Commands run from `backend/`, plus `git diff --check` from the repository root.
Environment unchanged. Baseline: 1205 passed (M4).

**Regression tests first** (`pytest -q` on the 5 affected test files, unchanged code): **12 failed, 355 passed**.

- 1 failure: M1 (`OverflowError` instead of `ValidationError`).
- 4 failures: non-`str` service IDs (L5).
- 6 failures: invalid name collections (L5).
- 1 failure: unknown baseline service (L6).

After the fixes: 367 passed in the same files.

**First format check:** 3 files would be reformatted. `ruff format .`
reformatted them, layout only.

**Final run (latest verified result):**

| Command | Result |
|---|---|
| `pytest -q` on 13 metric, evidence and health-check validation test files | 603 passed in 1.06s |
| `pytest -q tests/test_import_boundaries.py tests/test_metric_generator.py::test_output_is_identical_across_hash_seeds` | 84 passed (T1: 0 violations; hash seeds 0, 1, 12345 give the same output) |
| Generator fingerprint script, two runs | 100 snapshots, SHA-256 `c5fd56eae757867af2c5d1d3752dfcb6638be39610e382861fe59ed1946bd4bf` both times, unchanged from M4 |
| `pytest -q` | **1226 passed in 1.37s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | **60 files already formatted** |
| `git diff --check` (repo root) | no output, exit 0. Untracked `tests/test_metric_snapshot_topology.py`: 0 trailing-whitespace lines. |

Total 1226 = 1205 + 21.

---

## 2026-12-05 — M5: final metric semantics and T2

Environment: Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff 0.17.6.
Commands were run from `backend/`; `git diff --check` from the repository root.
Baseline: 1226 passed (M4, commit `7cf9c7e`).

**Tests first (before each implementation step):**

| Stage | Result on unchanged code | After the change |
|---|---|---|
| Stage 1, registry units, bounds, N/A cells | 21 failed, 276 passed (3 files) | 297 passed (3 files); full suite 1264 |
| Stage 2, applicable cells, baseline v3 | 59 failed, 1222 passed (full suite) | 1281 passed |
| T2 (new file) | n/a (no implementation under test) | 91 passed; full suite 1372 |

T2 mutation check (scratch copies, not committed):

| Broken checker | Result |
|---|---|
| no recursion | 22 failed |
| substring matching | 2 failed |
| extra-fields check skipped | 2 failed |

**Final M5 verification (latest verified result, 2026-12-05):**

| Command | Result |
|---|---|
| `pytest -q` | **1372 passed in 1.30s** |
| `pytest -q tests/test_metric_spec_registry.py` | 81 passed |
| `pytest -q tests/test_metric_snapshot.py` | 150 passed |
| `pytest -q tests/test_metric_snapshot_topology.py` | 68 passed |
| `pytest -q tests/test_metric_baseline.py` | 54 passed |
| `pytest -q tests/test_metric_generator.py` | 95 passed |
| `pytest -q tests/test_schema_label_leakage.py` | 91 passed |
| `pytest -q tests/test_import_boundaries.py` | 83 passed (T1: 0 violations) |
| `pytest -q tests/test_metric_generator.py::test_output_is_identical_across_hash_seeds` | 1 passed |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 61 files already formatted |
| Generator fingerprint script, `PYTHONHASHSEED` = 0, 1, 12345, random | 100 snapshots, `INC-A1B2C3-MET-0001` to `-MET-0100`, SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` every time |
| `git diff --check` (repo root) | no output, exit 0 |

**Generator fingerprint:**

- **M5:** `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6`.
- **M4:** `c5fd56eae757867af2c5d1d3752dfcb6638be39610e382861fe59ed1946bd4bf`.
- **Why it changed:** the change was intended (D22, D23). Each snapshot now
  holds more metrics, and `db_queries_per_s` is 248.88.
- **What didn't change:** the snapshot count (100) and the (timestamp, service)
  order (`c91b9e61…`).
- **Reference input:** the approved E1–E7 topology, window 2026-12-03
  10:00–12:00 UTC, 5-minute interval, no effects, `DEFAULT_HEALTHY_BASELINE`.
- **Payload hashed:** each snapshot's `model_dump_json()`, joined by newlines.

Total 1372 = 1226 + 38 (Stage 1) + 17 (Stage 2) + 91 (T2).

---

## 2026-12-05 — M6: legacy metric definitions retired

Environment unchanged: Python 3.13.18, pydantic 2.14.4, pytest 9.2.0,
Ruff 0.17.6. Commands were run from `backend/`; `git diff --check` from the
repository root. Baseline: 1372 passed (M5, commit `646523a`).

**Guard tests first** (`pytest -q tests/test_legacy_metric_retirement.py`,
before any deletion): **14 failed, 2 passed**. The 2 passes are the
path-sanity and fresh-interpreter sanity checks, as intended.

**After the deletion, first run:** 1 failed, 15 passed. The failure was a
mistake in the new test (it expected the scenario ID to equal the directory
name). After the fix: 16 passed.

**Final M6 verification (latest verified result, 2026-12-05):**

| Command | Result |
|---|---|
| `pytest -q tests/test_legacy_metric_retirement.py` | 16 passed; also 16 passed when run from a different working directory |
| `pytest -q` on the scenario definition, registry, loader and fixture tests | 41 passed |
| `pytest -q` on the metric spec registry, name, snapshot, topology, baseline, effects and generator tests | 518 passed |
| `pytest -q` | **1322 passed in 1.32s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 56 files already formatted |
| `pytest -q tests/test_import_boundaries.py tests/test_metric_generator.py::test_output_is_identical_across_hash_seeds` | 84 passed (T1: 0 violations) |
| Generator fingerprint script, `PYTHONHASHSEED` = 0, 1, 12345, random | 100 snapshots, `INC-A1B2C3-MET-0001` to `-MET-0100`, SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` every time, unchanged from M5 |
| `git diff --check` (repo root) | no output, exit 0 |

**Test count:** 1372 − 66 + 16 = **1322**.

- **Retired (66):** `test_metric_definition.py` 22,
  `test_metric_definition_loader.py` 14, `test_metric_registry.py` 30. They
  exercised only the deleted modules.
- **Where that behaviour is covered now:** the domain registry, snapshot and
  topology-validation tests, or nowhere because it was dropped by decision (D2).
- **Added (16):** the retirement guard tests.
- **Ruff file count:** 61 at M5 − 3 deleted modules − 3 deleted test files + 1
  new test file = 56.

---

## 2026-12-05 — M7 Stage 2: scenario configuration schema and resolver

Environment unchanged (Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands were run from `backend/`; `git diff --check` from the repository
root. Baseline: 1322 passed (M6, commit `bdafb88`).

**During implementation:**

- With the first version of the model rule, the full suite gave **9 failed,
  1313 passed**, all in `test_scenario_registry.py`.
- Cause: an unapproved "redis_outage requires a fault" rule. The rule was
  removed and the tests were left unchanged.
- After that: 1322 passed before the new tests were added.

**Mutation check** (9 broken copies of the code, run against
`tests/test_scenario_config.py`): every one caught, with 1 to 24 failures each.
Details in IMPLEMENTATION_LOG.

**Final Stage 2 verification (latest verified result, 2026-12-05):**

| Command | Result |
|---|---|
| `pytest -q tests/test_scenario_config.py` | 151 passed |
| `pytest -q` on the import-boundary, schema-leakage, retirement and 4 scenario test files | 231 passed |
| `pytest -q` | **1473 passed in 1.71s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 60 files already formatted |
| Generator fingerprint script, `PYTHONHASHSEED` = 0, 1, random | SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` each time (unchanged) |
| `git diff --check` (repo root) | no output, exit 0 |

**Counts:**

- **Tests:** 1322 + 151 = **1473**.
- **Ruff file count:** 56 + 3 new modules + 1 new test file = 60.

---

## 2026-12-05 — M7 Stage 2 review corrections

Baseline: 1473 passed (Stage 2). Commands run from `backend/`; `git diff --check`
from the repository root.

| Command | Result |
|---|---|
| `pytest -q tests/test_scenario_config.py` | 191 passed (151 + 40) |
| `pytest -q tests/test_scenario_loader.py` | 22 passed (10 existing + 12 new) |
| `pytest -q` on the scenario loader, registry, definition and fixture tests | 53 passed |
| `pytest -q tests/test_import_boundaries.py tests/test_schema_label_leakage.py` | 174 passed |
| `pytest -q` | **1525 passed in 1.64s** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 60 files already formatted |
| Generator fingerprint script, `PYTHONHASHSEED` = 0, 1, random | 100 snapshots, `MET-0001` to `MET-0100`, SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` each time (unchanged) |
| `git diff --check` | no output, exit 0 |

**Mutation check** (each correction reverted in a scratch copy): 9, 9, 2, 7 and
5 failures. Every reverted correction was caught.

**Test count:** 1473 + 40 + 12 = **1525**.

---

## 2026-12-05 — M7 Stage 3: redis outage propagation

Environment unchanged (Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands run from `backend/`; `git diff --check` from the repository
root. Baseline, re-run before any change: **1525 passed**, Ruff clean (60 files),
healthy fingerprint `6d1b1f26…`.

**During implementation:** the first run of `tests/test_propagation.py` gave
1 failed, 81 passed (with the loader tests). The failure was a wrong
assumption in my own test (`72 × 0.90 × 0.90` does not drift in float); the
test was corrected. Ruff then reported 1 E501 and 1 file to reformat
(layout only).

**Mutation check** (scratch copy of `backend/` and the fixtures, run against
`tests/test_propagation.py`; a sanity run of the unmutated copy gave 60 passed
plus a check that the copy was loaded):

| Mutation | Failures |
|---|---|
| G1 added = fallback × (1 − hit) | 15 |
| G1 fallback ignores failing fraction | 2 |
| G2 hit ratio unchanged by outage | 3 |
| G3 `end_at` always the fault end | 4 |
| G4 missing-fault check removed | 1 |
| G5 baseline check not called | 14 |
| G5 tolerance 1e-6 instead of exact | 1 |
| G6 `>=` becomes `>` | 2 |
| ceiling `>` becomes `>=` | 1 |
| ceiling clamps instead of rejecting | 1 |
| G7 binary `Fraction(float)` | 42 |
| G7 plain float arithmetic | 30 |
| D26 floor instead of ceil | 10 |
| D30 cache errors = 0 | 2 |
| effect order unsorted | 1 |

A first harness run showed every mutant passing: pytest's `pythonpath = ["src"]`
loaded the real code. That run was discarded; the table is from the corrected harness.

**Final Stage 3 verification (latest verified result, 2026-12-05):**

| Command | Result |
|---|---|
| `pytest -q tests/test_propagation.py` | 60 passed |
| `pytest -q tests/test_scenario_loader.py` | 22 passed |
| `pytest -q` | **1585 passed** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 62 files already formatted |
| Healthy fingerprint script, `PYTHONHASHSEED` = 0, 1, 12345, random | 100 snapshots, `MET-0001` to `MET-0100`, SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` each time (unchanged) |
| Redis fixture pipeline, same four hash seeds | 100 snapshots, `MET-0001` to `MET-0100`, SHA-256 `93ff90ab7ede630be4c1e569de86e0b3ff02ad080cc3dc820134ed8aa6d3b78a` each time; propagation output JSON SHA-256 `e5add893ed6467615d27b195b9805db22a26cb419bfafac6998646589817abaf` each time |
| `git diff --check` | no output, exit 0 |

**Redis fingerprint reference input:** the fixture loaded from
`simulation/scenarios/`, resolved, propagated with `DEFAULT_HEALTHY_BASELINE`,
then generated over the approved E1–E7 topology as `INC-A1B2C3` at the 5-minute
interval. Payload: each snapshot's `model_dump_json()`, joined by newlines.

**Counts:**

- **Tests:** 1525 + 60 = **1585** (the loader test changed its assertions, not its count).
- **Ruff file count:** 60 + `propagation.py` + `test_propagation.py` = 62.

---

## 2026-12-06 — M7 Stage 3 close-out audit and documentation sync

Environment unchanged (Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands run from `backend/`; `git diff --check` from the repository
root. No source, test or fixture file was changed. Runs used
`PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider` and
`ruff --no-cache`, so no cache files were written.

**Run during the read-only audit, and again after the documentation edits:**

| Command | Result |
|---|---|
| `pytest -q` | **1585 passed** (unchanged from Stage 3) |
| `pytest -q tests/test_propagation.py tests/test_scenario_loader.py tests/test_scenario_config.py` (audit run only) | 273 passed (60 + 22 + 191) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 62 files already formatted |
| Healthy fingerprint (scratch script, outside the repository), `PYTHONHASHSEED` = 0, 1, 12345 | 100 snapshots, `MET-0001` to `MET-0100`, SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` each time |
| Redis fixture pipeline, same three hash seeds | 100 snapshots, SHA-256 `93ff90ab7ede630be4c1e569de86e0b3ff02ad080cc3dc820134ed8aa6d3b78a`; propagation JSON SHA-256 `e5add893ed6467615d27b195b9805db22a26cb419bfafac6998646589817abaf`; each time |
| Hidden record (redis fixture) | E6 64.8 / 58.32, E7 48.0 / 33.6, added 91.92 queries/s, 13 added connections, peak utilisation 0.48, ceiling 0.85 |
| `git diff --check` | no output, exit 0 |

**Not re-run:** the 15 Stage 3 mutation checks. The 2026-12-05 table above is
the only record of them.

**Reference inputs** are the same as in the Stage 3 entry. The healthy run uses
the approved E1–E7 topology, `INC-A1B2C3`, 2026-12-03 10:00–12:00 UTC and the
5-minute interval. The redis run uses the fixture loaded from
`simulation/scenarios/`, resolved and propagated with `DEFAULT_HEALTHY_BASELINE`.

---

## 2026-12-06 — M7 Stage 4: T7 acceptance tests

Environment unchanged (Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands run from `backend/` with `PYTHONDONTWRITEBYTECODE=1`,
`-p no:cacheprovider` and `--no-cache`; `git diff --check` from the repository
root.

**Baseline before changes:** `pytest -q` 1585 passed.

**During implementation:**

- First run of the new file: 20 passed.
- `ruff check` reported 1 E501, and `ruff format --check` 1 file to reformat
  (one generator expression). Fixed with `ruff format` (layout only).
- The tests passed on first run because the behaviour already existed. Their
  sensitivity comes from the mutation check below.

**Mutation check.** Mirrored scratch copies of the repository, each with a
scratch-only sanity test that the copy's modules are the ones imported.
Unmutated copy: 21 passed. Sanity test: passed in every mutant run.

| Mutant | Result | Failing T7 tests |
|---|---|---|
| M1a ceiling check off (propagation) | 1 failed | `test_t7_6_scenario_with_ceiling_below_the_peak_is_rejected` |
| M1b ceiling check off (propagation + record) | 1 failed | `test_t7_6_scenario_with_ceiling_below_the_peak_is_rejected` |
| M2 added connections = 0 | 2 failed | `test_t7_1_…[db_connections_active]`, `test_t7_5_…` |
| M3 fallback effects dropped | 1 failed | `test_t7_4_every_cache_caller_falls_back_in_every_outage_sample` |
| M4 fault end always explicit | 5 failed | `test_t7_1_…` ×2, `test_t7_4_every_cache_caller…`, `test_observed_query_increase…`, `test_observed_connection_increase…` |
| M5 start at `window_start` | 4 failed | `test_t7_1_…` ×2, `test_observed_query_increase…`, `test_observed_connection_increase…` |
| M6 pool limit `>` | 1 failed | `test_t7_2_a_run_reaching_full_utilisation_is_rejected` |
| M7 record connections + 1 | 2 failed | `test_observed_connection_increase…`, `test_t7_2_a_run_reaching_full_utilisation_is_rejected` |
| M8 observed queries 2 × added | 1 failed | `test_observed_query_increase…` |
| M9 record peak halved | 3 failed | `test_maximum_observed_utilisation…`, both `test_t7_6_…` |
| M10 fallback metric without the cache condition | 1 failed, 17 errors | fixture setup errors (non-specific) |
| M10b M10 + payment fallback baseline value | 1 failed | `test_t7_4_services_without_a_cache_dependency_report_no_fallback_metric` |
| M11 third scenario fixture | 1 failed | `test_exactly_two_scenario_fixtures_are_loaded` |
| M12 4 × connections, ceiling checks off | 3 failed | `test_t7_2_every_utilisation_sample…`, `test_t7_5_…`, `test_t7_6_…below_the_peak…` |
| M13 final sample dropped | 1 failed | `test_pre_fault_and_outage_sample_sets…` |
| M14 random noise on queries | 2 failed | `test_two_runs_give_equal…`, `test_observed_query_increase…` |
| M15 fixture ceiling = peak (scratch fixture) | 1 failed | `test_observable_snapshots_do_not_report_the_configured_ceiling` |
| M16 extra `FaultCategory` | 1 failed | `test_fault_category_list_matches_the_enum` |

No production mutant for `test_incident_id_is_derived_from_scenario_id_and_seed`
(a wiring check) or `test_observable_snapshots_carry_no_scenario_labels`.
The scan's sensitivity was meant to be shown by
`test_leakage_check_detects_a_planted_label`. *Correction (review,
2026-12-06): that self-test did not call the scan, so it showed nothing about
it. The revised self-test and its mutation results are in the
review-corrections entry below.*

**Final Stage 4 verification (latest verified result, 2026-12-06):**

| Command | Result |
|---|---|
| `pytest -q` | **1605 passed** |
| `pytest -q tests/test_protected_fallback_t7.py tests/test_propagation.py tests/test_scenario_loader.py` | 102 passed (20 + 60 + 22) |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 63 files already formatted |
| Healthy fingerprint, `PYTHONHASHSEED` = 0, 1, 12345 | 100 snapshots, SHA-256 `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` each time (unchanged) |
| Redis fixture pipeline (`INC-A1B2C3`), same seeds | snapshots `93ff90ab7ede630be4c1e569de86e0b3ff02ad080cc3dc820134ed8aa6d3b78a`, propagation JSON `e5add893ed6467615d27b195b9805db22a26cb419bfafac6998646589817abaf` each time (unchanged) |
| `git diff --quiet HEAD -- simulation/scenarios/database_connection_exhaustion/scenario.json` | identical to HEAD |
| Scenario fixtures on disk | exactly 2 |
| `git diff --check` | no output, exit 0 |

**Counts:**

- **Tests:** 1585 + 20 = **1605**.
- **Ruff file count:** 62 + 1 new test file = 63.

---

## 2026-12-06 — M7 Stage 4 review corrections

Environment unchanged (Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands run from `backend/` with `PYTHONDONTWRITEBYTECODE=1`,
`-p no:cacheprovider` and `--no-cache`; git commands from the repository root.
Only `tests/test_protected_fallback_t7.py` changed (F1, F2, F4, F5; details in
IMPLEMENTATION_LOG). Test count unchanged.

**Mutation check** (`mutate_t7_corrections.py`, mirrored scratch copies with the
import sanity test; unmutated copy 21 passed; sanity test passed in every run):

| Mutant | Result | Failing T7 tests |
|---|---|---|
| C1 broken shared helper (`_find_labels` returns `[]`) | 1 failed | `test_leakage_check_detects_a_planted_label` |
| C2a `"adversarial"` removed from the constant | 1 failed | `test_leakage_check_detects_a_planted_label` |
| C2b configuration keys removed from the scan | 1 failed | `test_leakage_check_detects_a_planted_label` |
| M1a ceiling check off (propagation) | 1 failed | `test_t7_6_…below_the_peak…` |
| M1b ceiling check off (propagation + record) | 1 failed | `test_t7_6_…below_the_peak…` |
| M12 4 × connections, ceiling checks off | 3 failed | `test_t7_2_every_utilisation_sample…`, `test_t7_5_…`, `test_t7_6_…below_the_peak…` |
| C3 clamp to ceiling (4 × connections) | 3 failed | `test_observable_snapshots_do_not_report_the_configured_ceiling` (precondition), `test_observed_connection_increase…`, `test_t7_6_…below_the_peak…` |
| M15 fixture ceiling = peak | 1 failed | `test_observable_snapshots_do_not_report_the_configured_ceiling` (precondition) |
| M6 pool limit `>` (full pool accepted) | 1 failed | `test_t7_2_a_run_reaching_full_utilisation_is_rejected` |
| M7 record connections + 1 | 1 failed | `test_observed_connection_increase…` (the full-pool test no longer fails: it uses observed snapshots) |
| C4 observed peak one connection above the record | 4 failed | `test_t7_6_…equal_to_the_peak_is_accepted` (`assert 0.49 <= 0.48`), `test_maximum_observed_utilisation…`, `test_observed_connection_increase…`, `test_t7_2_a_run_reaching_full_utilisation_is_rejected` |

**Final verification (latest verified result, 2026-12-06):**

| Command | Result |
|---|---|
| `pytest -q` | **1605 passed** |
| `pytest -q tests/test_protected_fallback_t7.py` | 20 passed |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 63 files already formatted |
| `git diff --check` | no output, exit 0 |
| `git diff --quiet HEAD -- simulation/scenarios/database_connection_exhaustion/scenario.json` | identical to HEAD |
| Scenario fixtures on disk | exactly 2 |
| Files under `backend/src/` and `simulation/` modified on 2026-12-06 | none |
| `git diff --cached --name-only` | empty (nothing staged) |

**Not re-run:** the fingerprint scripts (no production or fixture file changed)
and the Stage 4 mutants not listed above.

---

## 2026-12-07 — M8.1: deterministic log evidence generator

Environment unchanged (Python 3.13.18, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands run from `backend/`; `git diff --check` from the repository
root.

**Baseline before changes:** `pytest -q` 1605 passed (verified 2026-12-07).

**During implementation:**

- First collection failed: `Annotated[...]` needs at least one metadata item,
  and `error_type` has none. Fixed by returning the bare annotation in that
  case.
- First test run: 102 passed, 1 failed
  (`test_attribute_insertion_order_does_not_change_output`). Attribute key
  order leaked into the JSON. Fixed in the generator (sorted keys; see
  IMPLEMENTATION_LOG).
- `ruff check`: 1 E501 in the new test file. `ruff format` fixed it (layout
  only).

**Coverage** (`tests/test_log_generator.py`, 104 tests):

- generation and field copying;
- incident ownership, the `LOG` prefix and the 0001-based sequence;
- ordering rules and tie-breaks;
- every permutation of the input gives identical output;
- attribute insertion order does not change the output;
- identical digests under `PYTHONHASHSEED` 0, 1 and 12345 (subprocess);
- duplicates are kept;
- unknown service;
- naive and non-UTC timestamps;
- one microsecond before and after the window;
- inclusive boundaries;
- empty, reversed, over-six-hour and non-UTC windows;
- exactly 9,999 events allowed and 10,000 rejected, with the limit checked
  before any event is built;
- invalid spec fields and extra label fields;
- spec constraints equal to LogEvent's;
- untrusted messages and attributes preserved verbatim;
- frozen events and read-only attributes;
- static checks for imports, execution and clock use, including a regression
  check that nothing from `sentinelops.simulation.metrics` (package or
  submodule, absolute or relative) is imported;
- the signature takes observable inputs only;
- no scenario labels in the evidence generated against the real fixture.

**Final verification (latest verified result, 2026-12-07):**

| Command | Result |
|---|---|
| `pytest -q tests/test_log_generator.py` | 104 passed |
| `pytest -q` | **1709 passed** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 66 files already formatted |
| `git diff --check` | no output, exit 0 |

**Counts:**

- **Tests:** 1605 + 104 = **1709**.
- **Ruff file count:** 63 + 3 new files (`logs/__init__.py`, `logs/generator.py`,
  `tests/test_log_generator.py`) = 66.

**Follow-up (2026-12-07, after review):**

- **Move:** `MAX_EVIDENCE_SEQUENCE` moved to `domain/identifiers.py`. Both
  generators and their test files import it from there. Changed:
  `domain/identifiers.py`, `simulation/metrics/generator.py`,
  `simulation/logs/generator.py`, `tests/test_metric_generator.py`,
  `tests/test_log_generator.py`.
  - Historical intermediate result after the move: `pytest -q
    tests/test_metric_generator.py tests/test_log_generator.py` 198 passed;
    `pytest -q` 1708 passed.
- **Regression test:** `sentinelops.simulation.metrics` added to the log
  generator's forbidden imports, with the import scanner extended to
  `from a import b` names and relative imports (+1 test).
- **Final:** `pytest -q tests/test_log_generator.py` 104 passed; `pytest -q`
  **1709 passed**; Ruff clean (66 files); `git diff --check` clean. The
  verification table above shows these final values.

## 2026-12-12 — M8.2: redis outage log planning and end-to-end run

Environment unchanged (Python 3.13, pydantic 2.14.4, pytest 9.2.0, Ruff
0.17.6). Commands run from `backend/` with `PYTHONDONTWRITEBYTECODE=1` and
`-p no:cacheprovider`; `git diff --check` from the repository root.

**Baseline before changes:** `pytest -q` 1709 passed (M8.1).

**During implementation:**

- `test_log_planner.py`, first run: 107 passed, 1 failed
  (`test_background_needs_baseline_rates`). The test's partial baseline
  omitted two services, so the planner reported a missing `request_rate_rps`
  before the intended missing `error_rate`. Fixed in the test (all three
  application services given `request_rate_rps` only). No production change.
- `ruff check`: one import-order fix (auto) in `simulation/run.py` and one
  E501 in `test_log_accounting.py` (line split). `ruff format` reformatted 5
  test files written or edited in M8.2 (layout only).
- Self-review: the first leakage self-test in `test_simulation_run.py`
  checked `label in planted` directly, so it tested Python's `in`, not the
  scan (the lesson already recorded in INTERVIEW_NOTES). Rewritten: one
  `_hidden_labels_in` helper is used by every leakage check, the self-test
  plants each of the 16 labels and calls it, and the label list is pinned.
  46 → 62 tests in that file; suite 2039 → 2055. Not mutation-checked.

**Per-file results:**

| File | Result |
|---|---|
| `tests/test_log_profile.py` (new) | 50 passed |
| `tests/test_log_accounting.py` (new) | 70 passed |
| `tests/test_trace_identity.py` (new) | 20 passed |
| `tests/test_log_planner.py` (new) | 108 passed |
| `tests/test_observable_bundle.py` (new) | 23 passed |
| `tests/test_simulation_run.py` (new) | 62 passed |
| `tests/test_import_boundaries.py` (+7 cases) | 89 passed |
| `tests/test_schema_label_leakage.py` (+6 cases, `ObservableEvidence`) | 98 passed |

**Coverage highlights:** literal accounting values for the fixture
(19,430/19,440, 14,390/14,400, totals 349,920 and 259,200, offsets
[0, 15432, 30864, 138888] and [0, 20833, 41666, 187500] µs); partial outages
(0.37, 0.5, 1/3) use the effect value once; off-grid start and early recovery
(3,597 − 10, 7,193, 7,192); per-interval invariant individuals + summary =
`N(b) − N(a)`; rate 10⁶/s accepted with distinct microsecond timestamps,
1,000,001/s rejected; every rejection of decisions 10–13; budget checked
before any spec is built; background counts per service; T7.3 log half (no
`PoolTimeoutError`, no database or redis lines); leakage of labels and the
ceiling; `SimulationRun` immutability and refusal by `TypeAdapter`, an
arbitrary-types model, `json`, `asdict`, pickle, copy, deepcopy and `vars`;
T5-style scans of the five `log_specs` modules; hash-seed subprocess tests
(seeds 0, 1, 12345 for trace IDs; 0, 1, 4242 for the run bundle); loading
an `ObservableEvidence` imports no `simulation` or `evaluation` module.

**Fingerprints (asserted in `test_simulation_run.py`):**

| Fingerprint | Value | Result |
|---|---|---|
| Healthy MET, `INC-A1B2C3` | `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` | unchanged |
| Redis MET, `INC-A1B2C3` | `93ff90ab7ede630be4c1e569de86e0b3ff02ad080cc3dc820134ed8aa6d3b78a` | unchanged |
| Propagation JSON | `e5add893ed6467615d27b195b9805db22a26cb419bfafac6998646589817abaf` | unchanged |

The run itself uses `INC-AB4B24`, so its MET JSON differs from the
`INC-A1B2C3` fingerprint by the IDs only; the test checks the run's snapshots
equal a direct `generate_metric_snapshots` call with the same inputs.

**Final verification (latest verified result, 2026-12-12):**

| Command | Result |
|---|---|
| `pytest -q` | **2055 passed** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 80 files already formatted |
| `git diff --check` | no output, exit 0 |

**Counts:** 1709 + 333 (six new files) + 13 (new T1/T2 cases) = **2055**.
Ruff files: 66 + 14 new = 80.

## 2026-12-12 — M8.3: health-check evidence for the redis outage

Environment unchanged. Commands run from `backend/` with
`PYTHONDONTWRITEBYTECODE=1` and `-p no:cacheprovider`; Ruff with `--no-cache`;
`git diff --check` from the repository root.

**Baseline before changes:** `pytest -q` 2055 passed (M8.2).

**During implementation:**

- `test_health_generator.py`, first run: 57 passed, 1 failed. The hash-seed
  test counted newlines (29 expected) but `print` adds a trailing one; fixed in
  the test to count lines (30). No production change.
- `test_health_planner.py`, first run: 61 passed, 1 failed. The test built an
  empty `HealthyBaseline`, which the baseline model rejects; the test now uses a
  baseline without the database. No production change.
- A test-file edit script failed its uniqueness check (an import line also
  occurs inside the subprocess script string) and wrote nothing; rerun with a
  unique anchor.
- `ruff check`: one import-order fix (auto) in `test_simulation_run.py`.
  `ruff format` reformatted 5 files written or edited in M8.3 (layout only).

**Per-file results:**

| File | Result |
|---|---|
| `tests/test_health_generator.py` (new) | 58 passed |
| `tests/test_health_planner.py` (new) | 62 passed |
| `tests/test_observable_bundle.py` (+13) | 36 passed |
| `tests/test_simulation_run.py` (+11) | 73 passed |
| `tests/test_import_boundaries.py` (+2) | 91 passed |
| `tests/test_schema_label_leakage.py` (unchanged; covers the new field) | 98 passed |
| `tests/test_health_check.py`, `test_health_check_validation.py`, `test_health_enums.py` (unchanged) | 64, 29, 9 passed |

**Health-check counts (fixture run, `INC-AB4B24`):** 425 = 25 rounds × 17;
`HC-0001`–`HC-0425`; 76 `unhealthy`, 349 `healthy`; unhealthy rounds
10:30–12:00 (19); database readiness `healthy` in all 25 rounds.

**Fingerprints:**

| Fingerprint | Value | Result |
|---|---|---|
| Healthy MET, `INC-A1B2C3` | `6d1b1f26884f49514982aaacfddcf1b6088ba8fd102ca41fdb89fd5c779820c6` | unchanged |
| Redis MET, `INC-A1B2C3` | `93ff90ab7ede630be4c1e569de86e0b3ff02ad080cc3dc820134ed8aa6d3b78a` | unchanged |
| Propagation JSON | `e5add893ed6467615d27b195b9805db22a26cb419bfafac6998646589817abaf` | unchanged |
| Bundle without `health_checks` (= M8.2 bundle) | `2807a48cf422e10e8308e4c949559f521e5a2cb6553d3646e49036b691f9fbc5` | unchanged |
| Health checks only (new) | `9d38b10d89eec3de71fa76a93247e7ca6697b8fa0cc1ffc9aeb412ba6ee78ef9` | recorded |
| Full bundle (new) | `ff934320baedf7c1087aebcfcd7159cf64a7069cce1da2d5c820339bcc6db70a` | recorded; identical under `PYTHONHASHSEED` 0, 1, 4242 |

All six are asserted in `tests/test_simulation_run.py`.

**Final verification (latest verified result, 2026-12-12):**

| Command | Result |
|---|---|
| `pytest -q` | **2201 passed** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 87 files already formatted |
| `git diff --check` | no output, exit 0 |

**Counts:** 2055 + 58 + 62 + 13 + 11 + 2 = **2201**. Ruff files: 80 + 7 new
(`health/__init__.py`, `health/generator.py`, `health_specs/__init__.py`,
`health_specs/errors.py`, `health_specs/planner.py`, two test files) = 87.

## 2026-12-12 — M8.3 audit corrections

Same environment and flags as M8.3. **Baseline before changes:** 2201 passed.

**During implementation:**

- After the planner change, `test_health_planner.py`: 60 passed, 2 failed, both
  expected: the tests asserted the planner emits readiness `unhealthy` at
  utilisation 1.0, which correction 3 now rejects. They were rewritten as
  described in IMPLEMENTATION_LOG (rule tested directly, per-sample wiring via a
  spy rule, planner-level rejection).
- `ruff check`: one import-order fix (auto) and one E501 in `planner.py`, fixed
  by `ruff format` (layout only); 3 files reformatted.

**Results:**

| Command | Result |
|---|---|
| `pytest -q tests/test_health_planner.py` | 80 passed (62 before) |
| `pytest -q tests/test_simulation_run.py` | 74 passed (73 before) |
| `pytest -q` | **2220 passed** |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 87 files already formatted |
| `git diff --check` | no output, exit 0 |

**Fixture under `PYTHONHASHSEED` 0, 7, 99999:** 425 health checks, 76
`unhealthy`, 349 `healthy`, 128 log events, 100 metric snapshots, identical in
all three.

**Fingerprints:** all unchanged: healthy MET `6d1b1f26…`, redis MET
`93ff90ab…`, propagation `e5add893…`, bundle without health checks
`2807a48c…`, health checks `9d38b10d…`, full bundle `ff934320…`.

**Audit reproduction:** the audit's zero-hit-ratio probe (E6/E7 hit ratio 0,
failing fraction 0.5, G5-consistent baseline) now raises `HealthPlanningError`
("cannot be distinguished from a partial one") instead of producing 76
`unhealthy` checks.

**Counts:** of the two failing planner tests, one was replaced by the rule and
spy tests and the other was renamed and now asserts rejection. Planner: 62 − 1
+ 19 new cases = 80; run: 73 + 1 = 74. Suite: 2201 + 18 + 1 = **2220**.

---

## 2026-12-18 — S9.1: evidence-grounded claim construction

Environment: Python 3.13.18 (`.venv`), pytest 9.2.0, ruff 0.17.6, pydantic
2.14.4, langgraph 1.3.4. Commands run from `backend/` unless noted.

Note: S7, S8 and S9 results were reported in IMPLEMENTATION_LOG and in the
review messages, but not recorded in this file. The S9 end state was **3339
passed** (IMPLEMENTATION_LOG, S9 entry).

**Baseline before S9.1:** `pytest -q`: 3339 passed.

**During implementation:**

- After the default became grounded, `test_ai_investigator.py` had 4
  failures, all expected:
  - the graph edge set (new `construct_claims` node);
  - the entry-point signature (`claim_mode`);
  - the default investigator name;
  - the state stream run with restated claims in grounded mode.

  The file was pinned to `ClaimMode.RESTATED`, and the three structure
  assertions were updated.
- `test_t9_canaries.py[competent]`: 1 failure. A restated answer in grounded
  mode failed to parse, so the model was called more often than scripted.
  Fixed by parametrising over both modes.
- First run of `test_grounded_claims.py`: 6 failures, all in the tests:
  - strict models built with plain strings;
  - a helper parameter named `status` swallowed the invented field;
  - a fixture-dependent metric pair;
  - a foreign ID that failed the ID pattern;
  - an injected log outside the first page of results.

  The first exact-match run also exceeded the 20-proposal bound, so batching
  was added. Then 48 passed.
- `ruff check`: E501 in prompts and tests, plus 3 auto-fixable import-order
  issues. Fixed.

**Results:**

| Command | Result |
|---|---|
| `pytest -q tests/test_grounded_claims.py` | 48 passed |
| `pytest -q tests/test_ai_investigator.py tests/test_t9_canaries.py` | 80 passed (71 + 9) |
| `pytest -q tests/test_investigation.py tests/test_diagnostics.py` | 253 passed |
| `pytest -q tests/test_import_boundaries.py tests/test_schema_label_leakage.py tests/test_evidence_mutation_safety.py` | 440 passed |
| `pytest -q` | **3431 passed** in 18.92 s |
| `ruff check .` (repo root) | All checks passed! |
| `ruff format --check .` (repo root) | 143 files already formatted |
| `git diff --check` | no output, exit 0 |

**Real-model runs:**
- Command: `scripts/compare_investigators.py --repeats 3`, Ollama 0.40.0,
  `qwen2.5:3b`.
- Exit 0, 8 model investigations, about 7 minutes.
- graph-v1 0/3 accepted; graph-v1.1 0/3 accepted; rules-v1 1/1.
- Report: `evaluation/reports/s9_1_grounded_comparison.json`.
- One more inspection run (scratch script, same defaults) kept the full
  trace.

## 2026-12-18 — S9.2: Rules-guided AI investigation

**New tests:**
- `tests/test_guided_investigator.py`: 69 tests over the 22 required
  areas, among them:
  - candidates, bundles, provenance (every fact equals its record);
  - hidden labels, contradictions and truncation;
  - agree, disagree, abstain and inconsistent conclusions;
  - evidence requests, invalid requests and arguments, repeats and the
    budget;
  - unknown candidates, unknown or unobserved IDs;
  - grounded construction and validator rejection;
  - 6 injection variants with an obedient model;
  - Ollama unavailable at start and mid-run (partial trace), other model
    errors, and a tool failure;
  - no candidate and competing candidates; limits;
  - determinism, the pinned rules-v1 SHA-256, and bundle memory.
- T9: 13 tests, up from 9. They add guided, guided-with-request and
  guided-refused paths, guided state after every node, and a guided
  fresh-interpreter run.
- T1 lists `diagnostics.candidates` and `investigation.review`. T2 covers
  `EvidenceFact`, `RuleSummary`, `GroupAssessment`, `OmittedFacts`,
  `CandidateReview` (strict), `CandidateBundle` and `CandidateAnalysis`
  (claim models), and `ReviewOutput` (strict, AI).

**Existing tests updated for the new default:**
- S9 and S9.1 runs are pinned to `Strategy.EXPLORATORY`.
- The graph-structure, signature and default-name tests changed.
- The FailureReason set now includes `model_unavailable`.

**Errors found while testing, and fixed:**
- New trace fields changed rules-v1's serialised record. They are now left
  out when unused, and the SHA-256 `dffc5730…` is restored and pinned.
- A model agreeing with a candidate the rules abstained on produced an
  accepted 1-of-5-groups diagnosis. The rules-abstention gate was added.
- An `EvidenceFact` shape check let a health fact carry a metric value.
  Tightened.

**Results:**

| Command | Result |
|---|---|
| `pytest -q tests/test_guided_investigator.py tests/test_t9_canaries.py` | 82 passed |
| `pytest -q` | **3546 passed** in 24.64 s |
| `ruff check .` (backend) | All checks passed! |
| `ruff format --check .` (backend) | 134 files already formatted |
| `git diff --check` | no output, exit 0 |
| rules-v1 record SHA-256 | `dffc5730ccfb55d53021b315b6a8a05ebf458b248fa6f38c7d2eac00d4ff22ff` (unchanged) |

**Real-model runs:**
- Command: `scripts/compare_investigators.py --repeats 3`, Ollama 0.40.0,
  `qwen2.5:3b`. Exit 0.
- 27 model investigations: 9 plain and 18 injected.
- Report: `evaluation/reports/s9_2_guided_comparison.json`.
- Three earlier inspection runs used a scratch script.

---

## 2026-12-18 — S10: FastAPI backend and Flutter Web dashboard

Environment: Python 3.13.18, pytest 9.2.0, ruff 0.17.6, pydantic 2.14.4,
fastapi 0.168.3, starlette 1.10.0, uvicorn 0.58.0, httpx 0.29.0;
Flutter 3.47.0 / Dart 3.13.0; Ollama (local), `qwen2.5:3b`.

**Baseline before changes:** `pytest -q` → 3546 passed in 21.74 s.

**New Python tests (111):**
- `test_api.py` (69):
  - routes, health, CORS, settings;
  - rules and AI runs, all endings;
  - safe errors, corrupted records, restart and interrupted runs;
  - isolation subprocess;
  - Flutter fixture contract.
- `test_api_persistence.py` (22): schema, round trip, UTC, constraints,
  migrations, corruption.
- `test_api_catalog.py` (20):
  - committed catalog equals a fresh export;
  - tamper and traversal refusals;
  - canary leakage scan of every response and the SQLite file.

**Results:**

| Command | Result |
|---|---|
| `pytest -q` (backend) | **3657 passed** in 24.80 s |
| `ruff check .` (backend) | All checks passed! |
| `ruff format --check .` (backend) | 149 files already formatted |
| `git diff --check` | no output, exit 0 (tracked files); new files checked separately for trailing whitespace: none |
| `scripts/export_incidents.py --check` | catalog is up to date |
| `flutter analyze` | No issues found! |
| `flutter test` | **44 passed** |
| `dart format --set-exit-if-changed lib test` | 0 changed |
| `flutter build web --release --no-web-resources-cdn` | Built `build/web` |

**Live end-to-end (uvicorn + Ollama, scratch database):**
- `GET /api/v1/health`: status ok, 1 incident, model available.
- CORS: preflight from `http://localhost:8080` allowed;
  `http://evil.example` got no `Access-Control-Allow-Origin`.
- Rules run: 201, `diagnosed`, `redis_outage` / `redis-cache`, confidence
  0.8333, 7.7 ms.
- AI run: 201, `abstained / insufficient_evidence`, 150996 ms. 15 tool calls
  (3 errors), 5 model turns, 5 reviews. No diagnosis shown.
- Flutter release build in headless Chrome at `http://localhost:8080`: the
  dashboard rendered the incident and both runs. The API log shows the
  browser's GET requests.

**Errors found while testing, and fixed:**
- A slice in the leakage test picked a trace response instead of the second
  run (test bug).
- One widget-test expectation used the wrong text for the model row (test
  bug).
- BUG-006 and BUG-007.

---

## 2026-12-18 — S10.1: Browser E2E and API reliability

**Baseline:** 3657 Python passed; 44 Flutter passed.

| Command | Result |
|---|---|
| `pytest -q` (backend) | **3709 passed** in 27.56 s |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 150 files already formatted |
| `flutter analyze` | No issues found! |
| `flutter test` | **68 passed** (run twice, both green) |
| `dart format --set-exit-if-changed lib test` | 0 changed |
| `git diff --check` | exit 0 |
| `export_incidents.py --check` | catalog is up to date |

**New or rewritten Python tests:**
- `test_api_lifecycle.py` (22): uses a gated model double.
  - accepted before execution; polling; partial trace while running;
  - concurrent rules runs; one AI at a time with rules responsive;
  - slot release after every ending; rules with the model down;
  - idempotent repeat, racing keys, reused key, malformed key;
  - client going away; crash mid-run keeps the partial trace;
  - model lost mid-run; failing progress writes;
  - shutdown with a live worker; restart recovery;
  - progress callback content and isolation.
- `test_api_persistence.py` (45):
  - every allowed and refused transition;
  - partial traces;
  - CHECK constraints;
  - v1→v2 migration;
  - 16-writer / 4-reader contention;
  - a write lock held by another connection.
- `test_api_catalog.py`: the canary leakage scan now covers queued,
  running, partial, completed, error and repeated-key responses, plus the
  database, WAL and SHM files.

**Flutter:** `test/lifecycle_test.dart` (24):
- models; start with URL routing; same key on retry;
- new key per action; active-run button;
- running state with ticking elapsed time and its semantics label;
- poll interval; stop at a terminal state; 4 terminal transitions;
- network failure with backoff and recovery; 404 stops polling;
- minimum interval; refresh reopens the run; unknown URL;
- previous run from the dashboard;
- partial → complete trace; crashed partial trace.

**Real-browser E2E** (headless Chrome 9223 via CDP, release build on
`localhost:8080`, live uvicorn with Ollama `qwen2.5:3b`, scratch DB). All
17 workflow steps passed; screenshots and `steps.json` are in the session
scratchpad.
- Steps 1–4: the dashboard and incident loaded from the API.
- Steps 5–7: a double click on Start sent 1 POST and created 1 run.
- Steps 8–11: diagnosed result; the trace showed 12 tool calls and
  validation "Accepted: 23 valid".
- Step 12: browser Back returned to the incident.
- Steps 13–14: the AI run opened at `#/investigations/RUN-…`; elapsed
  3 s → 11 s; the partial-trace tab opened mid-run.
- Step 17a: a reload during the run kept the URL and the run (elapsed
  11 s → 13 s, status running).
- Steps 15–16: abstained after 151 s; the trace showed model reviews and
  the final outcome.
- Step 17b: a reload after completion reopened the saved run.
- The dashboard listed both runs.
- API log: 2 POSTs in total, 80 status polls of the AI run, no errors.

**Performance** (live API, loopback, M-series Mac):

| Measurement | Median | p95 | n |
|---|---|---|---|
| Rules POST accept (202) | 3.45 ms | 4.36 ms | 30 |
| Rules server duration | 7.7 ms | 9.2 ms | 30 |
| Rules accept → result seen by a client polling every 50 ms | 71.6 ms | 79.2 ms | 30 |
| AI POST accept (202) | 2.25 ms | — | 1 |
| AI total run | 140.2 s (perf), 151.2 s (E2E) | — | 2 |
| GET run (completed) | 1.61 ms | 2.32 ms | 100 |
| GET run while an AI run executes | 3.64 ms | 4.55 ms | 71 |
| GET trace, rules / AI | 1.79 / 1.99 ms | 2.02 / 2.10 ms | 50 each |
| GET partial trace while running | 2.69 ms | 3.75 ms | 14 |
| SQLite create / mark_running / record_progress / complete / get | 0.69 / 0.62 / 0.71 / 0.82 / 0.73 ms | ≤ 1.01 ms | 200 each |

Notes on the measurements:
- The rules accept→result time is dominated by the 50 ms client sleep.
- The AI totals are the model's own time.
- Memory: the API process was 107 MB RSS after 32 rules and 3 AI runs.
  Ollama `llama-server` was about 3.56 GB.
- The peak API RSS during an AI run was **not** measured correctly: the
  script sampled the wrapper shell. No figure is claimed.

## 2026-12-19 — S11: Multi-fault deterministic simulation

**Baseline:** 3709 Python passed; 68 Flutter passed (S10.1, uncommitted).

| Command | Result |
|---|---|
| `pytest -q` (backend) | **3763 passed** in 35.00 s |
| `ruff check .` | All checks passed! |
| `ruff format --check .` | 160 files already formatted |
| `flutter analyze` | No issues found! |
| `flutter test` | **68 passed** |
| `dart format --set-exit-if-changed lib test` | 0 changed |
| `git diff --check` | exit 0 |
| `export_incidents.py --check` | catalog is up to date (4 incidents) |

**New Python tests (54):**
- `test_multi_fault_simulation.py` (29):
  - pins (incident, store and GroundTruth fingerprints);
  - byte-identical second run;
  - hash-seed subprocess (seeds 0 and 4242);
  - redis unchanged through the dispatcher;
  - GroundTruth and store consistency;
  - component roles;
  - unaffected services hold background evidence only;
  - each design value in §4, and the contradicting observations (database
    liveness healthy, no error-rate change in the latency scenario,
    payment's own database check healthy);
  - five refused configurations.
- `test_multi_fault_diagnostics.py` (7):
  - rules results and tool-call counts per incident;
  - the redis store runs only R1–R6;
  - R22, R14 and R15 contradict the symptomatic candidates;
  - the guided bundles propose exactly one candidate.
- `test_t9_multi_fault_canaries.py` (18, 6 per scenario): store bytes and
  incident details, rules record, guided run, graph state per node, fresh
  interpreter, non-vacuity.

**Changed expectations, each justified in a comment:** the scenario config,
loader, metadata, T7 fixture count, GroundTruth importers, simulation output
hidden modules, latency validator (BUG-014), the two rules tests that
expected an abstention on database evidence, and the API catalog (4
incidents). In Flutter, `models_test`, `api_client_test` and
`widgets_test` changed for 4 incidents.

**AI evaluation** (local `qwen2.5:3b`, digest `357c53fb659c`, 3 runs per
incident; `evaluation/reports/s11_multi_fault_matrix.json`):

| Incident | `rules-v1` | `graph-v2` |
|---|---|---|
| Database exhaustion | diagnosed, correct | abstained ×3 (disagreed with the correct candidate) |
| Latency regression | diagnosed, correct | failed ×3: validator `missing_category_signal` |
| Payment failure | diagnosed, correct | failed ×3: `missing_category_signal` and `missing_dependency_health_evidence` |
| Redis outage | diagnosed, correct | abstained ×3 (as in S9.2) |

- **Stages:** correct candidate reviewed 12 of 12; model agreed 6 of 12
  (latency, payment), disagreed 6 (database, redis); claims built 6;
  validator accepted 0.
- **Accepted diagnoses:** AI 0 of 12. No wrong diagnosis was proposed, so
  this does not show the validator rejects wrong diagnoses; the audit found
  it accepted temporally invalid evidence (BUG-015, fixed below).
- **AI runtime:** 143.8–217.3 s mean per incident; rules under 0.02 s.
- **Experiment, reverted:** a category policy note gave 0 of 12 again; on
  latency it caused claim-construction refusals for misread statuses
  (`s11_policy_note_experiment.json`).

## 2026-12-19 — S11 audit corrections

- **Python:** 3777 passed (3763 before; +14).
  - `test_validator_temporal.py` (8, new; BUG-015): the three audit cases
    (wrong payment and wrong latency diagnoses with pre-onset healthy checks
    are rejected with `missing_dependency_health_evidence`; a correct
    database diagnosis with a pre-fault healthy readiness check is accepted
    with no contradiction), the database onset boundary on a synthetic store
    that recovers, the no-onset case, correct payment and latency
    diagnoses needing checks from the onset on, and the unchanged redis
    rule.
  - `test_multi_fault_diagnostics.py` (+6 branch tests): the arbitration tie
    in either order, the tie through `rules-v1` (`contradictory_evidence`),
    R7 `mixed` and R7 `supports`, non-cache `competing_candidates`, and
    `graph._fault_groups`. Its scenario test no longer pins confidence
    values and tool-call counts; it asserts the diagnosis, validator
    acceptance and at least two supporting groups.
- **Rules:** `rules-v1` still diagnoses all four incidents with 0 validator
  rejections; redis fingerprints unchanged; `export_incidents.py --check`
  up to date.
- **Ruff:** check clean; format clean (161 files).
- **Flutter:** analyze clean; 68 passed; `dart format` 0 changed.
- **`git diff --check`:** clean.
- **Not re-run:** the AI matrix. The fix only tightens the validator, so it
  cannot raise the 0 of 12 accepted.

### Follow-up: database onset from the store

- **Python:** 3781 passed (+4 in `test_validator_temporal.py`: omitted
  earliest unhealthy record, uncited intervening record (accepted, by
  contract), genuine pre-fault healthy evidence, database liveness).
- Reproduced before the fix: citing only the later unhealthy record plus an
  intervening healthy check was **accepted**; with the earlier record cited,
  rejected. After: both rejected.
- `rules-v1` still diagnoses all four incidents with 0 rejections; the three
  audit cases behave as before; the sensitivity probe script
  (`audit_sensitivity.py`, 32 runs) is unchanged: 23 correct, 9 abstain, no
  wrong diagnosis.
- Ruff check and format clean; `export_incidents.py --check` up to date;
  `git diff --check` clean.
