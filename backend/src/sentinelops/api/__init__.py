"""Local HTTP API for SentinelOps (S10): incidents, investigations and their traces.

Layout:

- ``settings``: validated configuration from ``SENTINELOPS_*`` environment variables.
- ``catalog``: the investigator-visible incidents, loaded from exported sealed
  stores with ``evidence.loader.load_sealed_store``. The API never runs the
  simulator and may not import ``simulation.run``, ``simulation.ground_truth``
  or ``simulation.labelling`` (T1); it imports no ``simulation`` module at all.
- ``repository``: SQLite persistence of investigation runs (stdlib ``sqlite3``).
- ``service``: runs ``rules-v1`` or the AI investigator (``graph-v2``) and records the run.
- ``schemas`` / ``views``: the API's own response contracts and the mapping
  from domain records to them. Domain objects are never returned directly.
- ``routes`` / ``app``: FastAPI routers, error handling and the application factory.

Run locally (from ``backend/``)::

    ../.venv/bin/uvicorn sentinelops.api.app:create_app --factory --port 8000
"""
