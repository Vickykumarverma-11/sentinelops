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

Only the redis outage runs end to end today. The database scenario is
reported as skipped.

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
version 1 in `PRAGMA user_version`. `*.db` is git-ignored. Delete the file to
start fresh. A run that was still `running` when the server stopped is
marked `error / interrupted` on the next start.

## 3. Ollama (AI investigations only)

```bash
ollama serve           # in its own terminal
ollama list            # qwen2.5:3b must be listed
```

An AI investigation runs synchronously and typically takes 1–3 minutes
(about 151 s measured on 2026-12-18). The server bounds a run at 15 minutes,
and only one AI run is allowed at a time (a second request gets HTTP 409).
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

Port 8080 matters: it is the origin the API allows through CORS. To use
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
