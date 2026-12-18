# Local Development Guide

Everything runs on this machine: FastAPI on `127.0.0.1:8000`, the Flutter Web
dashboard on `localhost:8080`, SQLite on disk and, for AI investigations
only, a local Ollama. Nothing needs a paid service, an account or a key.

## Prerequisites

- Python 3.13 with the project venv at `.venv`, and the backend installed:
  `uv pip install --python .venv/bin/python -e "backend[dev]"`.
- Flutter 3.47 / Dart 3.13 (verified). Web support is built in.
- Optional, for AI investigations: Ollama with `qwen2.5:3b` already installed.
  The API never downloads a model. If the model is missing, an AI run ends as
  `model_unavailable`; it is never replaced by the rules investigator.

## 1. Incident catalog

The API serves the incidents in `simulation/fixtures/incidents/`: each
incident's sealed evidence store (observable data only), the domain topology
and a manifest of SHA-256 digests. The catalog is committed. To re-export
it, or to check it against the simulator (from `backend/`):

```bash
../.venv/bin/python scripts/export_incidents.py          # rewrite
../.venv/bin/python scripts/export_incidents.py --check  # exit 1 if stale
```

Since S11 all four scenarios run end to end, so the catalog holds four
incidents: a redis outage, database connection exhaustion, an application
latency regression and a payment service failure.

To reproduce the S11 rules-versus-AI evaluation (`--ai` needs a local Ollama
with `qwen2.5:3b`; nothing is downloaded):

```bash
../.venv/bin/python scripts/s11_multi_fault_matrix.py            # rules only
../.venv/bin/python scripts/s11_multi_fault_matrix.py --ai --repeats 3
```

## 2. Backend

From `backend/`:

```bash
../.venv/bin/uvicorn sentinelops.api.app:create_app --factory --host 127.0.0.1 --port 8000
```

- Health: `curl http://127.0.0.1:8000/api/v1/health`
- OpenAPI UI: <http://127.0.0.1:8000/api/docs>

Settings (all optional, read at startup):

| Variable | Default |
|---|---|
| `SENTINELOPS_DB_PATH` | `backend/var/sentinelops.db` |
| `SENTINELOPS_INCIDENTS_DIR` | `simulation/fixtures/incidents` |
| `SENTINELOPS_CORS_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` (loopback `http://` only) |
| `SENTINELOPS_OLLAMA_MODEL` | `qwen2.5:3b` |
| `SENTINELOPS_OLLAMA_URL` | `http://127.0.0.1:11434` (loopback only) |

**SQLite.** The database file is created on first start, with schema
version 2 in `PRAGMA user_version` (a version-1 file from S10 is migrated in
place, runs kept). It uses WAL journal mode, so `*.db-wal` and `*.db-shm`
files appear next to it; `*.db*` is git-ignored. Stop the API, then delete
all three files to start fresh.

**How a run executes (S10.1).**

1. `POST /api/v1/investigations` validates the request and stores a run as
   `queued`. It returns **202** with the run at once, typically in under
   10 ms; it never waits for the investigation.
2. A worker thread inside the API process moves it to `running`. Up to 4
   rules runs execute at once, and only 1 AI run.
3. The run ends `completed` (diagnosed, abstained or failed) or `error`
   (`model_unavailable`, `investigation_error`, `interrupted`, ...).
4. Clients poll `GET /api/v1/investigations/{run_id}` until `terminal` is
   true, waiting `poll_after_ms` between polls (500 ms for rules, 2000 ms for
   AI).
5. `GET .../trace` serves a **partial** trace (`complete: false`) while an AI
   run is running or after it stopped with an error. It holds the steps
   recorded so far, never a result.
6. With an `Idempotency-Key` header (8–64 of `A-Z a-z 0-9 _ -`), repeating
   a request returns the original run (200) instead of starting another one.
   The dashboard sends one key per click.
7. A second AI request while one is queued or running gets **409**
   `investigation_in_progress`. Rules runs keep working, also when Ollama is
   down.

**Recovery guarantees.**

- Runs, results and traces are durable once written: SQLite commits each
  transition.
- A run becomes `completed` only in the same UPDATE that stores its result
  and trace.
- An AI run's partial trace is written after every graph step, so a crash
  keeps the steps recorded so far.
- In-flight work is **not** durable. Worker threads live in the API
  process, and nothing resumes after a restart:
  - **Clean stop** (Ctrl-C): unfinished runs are marked
    `error / interrupted` with their partial traces.
  - **Killed process**: the next start does the same.
  - A worker still running at shutdown cannot overwrite the interrupted
    state; its late writes are refused.
- A client that disconnects or times out does not affect the run.

## 3. Ollama (AI investigations only)

```bash
ollama serve           # in its own terminal
ollama list            # qwen2.5:3b must be listed
```

An AI investigation typically takes 1–3 minutes; about 151 s was measured on
2026-12-18. It runs in the background: the dashboard shows the running state
and the elapsed time, and you can leave or refresh the page. The server
bounds a run at 15 minutes. Only one AI run is allowed at a time (a second
request gets HTTP 409).
The investigator refuses to run if LangSmith/LangChain tracing environment
variables are set.

## 4. Flutter Web dashboard

From `frontend/`:

```bash
flutter pub get
flutter run -d chrome --web-port 8080
# or, without launching Chrome:
flutter run -d web-server --web-hostname localhost --web-port 8080
```

Port 8080 matters: it is the origin the API allows through CORS. Pages have
URLs (`#/incidents/INC-…`, `#/investigations/RUN-…`), so a refresh or a
bookmark reopens the same incident or run, and an active run continues to be
followed. To use
another API URL, add `--dart-define=SENTINELOPS_API_URL=http://127.0.0.1:8000`.

Release build, with CanvasKit bundled locally instead of loaded from a CDN:

```bash
flutter build web --release --no-web-resources-cdn
cd build/web && python3 -m http.server 8080 --bind 127.0.0.1
```

## 5. Tests and checks

Backend (from `backend/`):

```bash
../.venv/bin/python -m pytest -q
../.venv/bin/ruff check .
../.venv/bin/ruff format --check .
```

Frontend (from `frontend/`):

```bash
flutter analyze
flutter test
```

Repository: `git diff --check`.

The Flutter test fixtures in `frontend/test/fixtures/` are real API
responses. `backend/tests/test_api.py` validates each of them against the
current response schemas, so contract drift fails the Python suite.
