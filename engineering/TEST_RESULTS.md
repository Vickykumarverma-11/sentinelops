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
