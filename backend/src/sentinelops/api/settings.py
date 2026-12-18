"""Validated API configuration, read once from the environment at startup.

Every value has a local-development default, so the API starts with no
configuration. Environment variables (all optional):

- ``SENTINELOPS_DB_PATH``: SQLite file for investigation runs
  (default ``backend/var/sentinelops.db``).
- ``SENTINELOPS_INCIDENTS_DIR``: exported incident catalog
  (default ``simulation/fixtures/incidents``).
- ``SENTINELOPS_CORS_ORIGINS``: comma-separated browser origins allowed to call
  the API (default ``http://localhost:8080,http://127.0.0.1:8080``). Only
  ``http://`` loopback origins are accepted: this is a local development API.
- ``SENTINELOPS_OLLAMA_MODEL`` (default ``qwen2.5:3b``) and
  ``SENTINELOPS_OLLAMA_URL`` (default ``http://127.0.0.1:11434``, loopback only).

No secret is read or needed: Ollama has no API key, and there is no auth.
"""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from sentinelops.investigation.ollama import DEFAULT_MODEL, LOOPBACK_HOSTS

BACKEND_DIR = Path(__file__).resolve().parents[3]
REPOSITORY_DIR = BACKEND_DIR.parent
DEFAULT_DATABASE_PATH = BACKEND_DIR / "var" / "sentinelops.db"
DEFAULT_INCIDENTS_DIR = REPOSITORY_DIR / "simulation" / "fixtures" / "incidents"
DEFAULT_CORS_ORIGINS = ("http://localhost:8080", "http://127.0.0.1:8080")

_ENV = {
    "database_path": "SENTINELOPS_DB_PATH",
    "incidents_dir": "SENTINELOPS_INCIDENTS_DIR",
    "cors_origins": "SENTINELOPS_CORS_ORIGINS",
    "ollama_model": "SENTINELOPS_OLLAMA_MODEL",
    "ollama_base_url": "SENTINELOPS_OLLAMA_URL",
}


class SettingsError(Exception):
    """The configuration is invalid; the API refuses to start."""


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    database_path: Path = DEFAULT_DATABASE_PATH
    incidents_dir: Path = DEFAULT_INCIDENTS_DIR
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    ollama_model: Annotated[str, Field(min_length=1, max_length=128)] = DEFAULT_MODEL
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_request_timeout_s: Annotated[float, Field(gt=0, le=900)] = 180.0

    @model_validator(mode="after")
    def _local_only(self) -> Self:
        for origin in self.cors_origins:
            parts = urlsplit(origin)
            if (
                parts.scheme != "http"
                or parts.hostname not in LOOPBACK_HOSTS
                or parts.path
                or parts.query
                or origin.endswith("/")
            ):
                raise ValueError(
                    f"CORS origin {origin!r} is not an http:// loopback origin such as "
                    "http://localhost:8080"
                )
        base = urlsplit(self.ollama_base_url)
        if base.scheme != "http" or base.hostname not in LOOPBACK_HOSTS:
            raise ValueError("the Ollama URL must be an http:// loopback URL (local only)")
        return self

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        environ = os.environ if environ is None else environ
        values: dict[str, object] = {}
        for field, variable in _ENV.items():
            raw = environ.get(variable, "").strip()
            if not raw:
                continue
            if field == "cors_origins":
                values[field] = tuple(o.strip() for o in raw.split(",") if o.strip())
            else:
                values[field] = raw
        try:
            return cls.model_validate(values)
        except ValidationError as error:
            problems = "; ".join(e["msg"] for e in error.errors(include_input=False))
            raise SettingsError(f"invalid SENTINELOPS_* configuration: {problems}") from None
