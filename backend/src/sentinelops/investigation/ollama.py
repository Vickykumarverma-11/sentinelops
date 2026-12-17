"""``ChatModel`` over a local Ollama server (stdlib HTTP only; no SDK, no fallback).

Local by construction:

- the base URL must be ``http://`` on a loopback host (``127.0.0.1``,
  ``localhost``, ``::1``); anything else raises ``ValueError`` at construction;
- requests bypass proxy environment variables (an ``HTTP_PROXY`` must not
  route local inference elsewhere);
- only ``GET /api/tags`` and ``POST /api/chat`` are called. There is no pull,
  push, create or delete: a missing model is reported, never downloaded;
- no API key exists or is sent.

Structured output uses Ollama's ``format`` field with a JSON schema, which the
runtime enforces with grammar-constrained decoding. The reply is still parsed
and validated by the caller: a constrained decoder bounds the shape, not the
truth of the content.
"""

import json
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from sentinelops.investigation.model import (
    ChatMessage,
    ModelIdentity,
    ModelReply,
    ModelResponseError,
    ModelTimeoutError,
    ModelUnavailableError,
)

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_MODEL = "qwen2.5:3b"
MAX_RESPONSE_BYTES = 1_000_000


@dataclass(frozen=True, slots=True)
class OllamaConfig:
    model: str = DEFAULT_MODEL
    base_url: str = "http://127.0.0.1:11434"
    temperature: float = 0.0
    sampling_seed: int | None = 7
    context_tokens: int = 32768
    max_output_tokens: int = 2048
    request_timeout_s: float = 180.0
    keep_alive: str = "10m"

    def __post_init__(self) -> None:
        parts = urlsplit(self.base_url)
        if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS:
            raise ValueError("Ollama must be reached on a loopback http:// URL (local only)")
        if parts.path not in ("", "/") or parts.query or parts.username or parts.password:
            raise ValueError("the Ollama base URL is scheme, loopback host and port only")
        if not self.model or len(self.model) > 128:
            raise ValueError("model name must be 1-128 characters")
        if self.request_timeout_s <= 0 or self.context_tokens < 512:
            raise ValueError("timeout must be positive and the context at least 512 tokens")


class OllamaChatModel:
    def __init__(self, config: OllamaConfig | None = None) -> None:
        self.config = config or OllamaConfig()
        self._digest: str | None = None
        # No ProxyHandler entries: proxy environment variables are ignored.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def identity(self) -> ModelIdentity:
        c = self.config
        return ModelIdentity(
            runtime="ollama",
            name=c.model,
            digest=self._digest,
            temperature=c.temperature,
            sampling_seed=c.sampling_seed,
            context_tokens=c.context_tokens,
            max_output_tokens=c.max_output_tokens,
            request_timeout_s=c.request_timeout_s,
        )

    # --- HTTP -------------------------------------------------------------------------------

    def _request(self, path: str, body: dict[str, Any] | None, timeout_s: float) -> dict:
        url = self.config.base_url.rstrip("/") + path
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            url,
            data=data,
            method="GET" if body is None else "POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=timeout_s) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            detail = error.read(500).decode(errors="replace")
            if error.code == 404:
                raise ModelUnavailableError(f"Ollama: not found ({detail})") from None
            raise ModelResponseError(f"Ollama HTTP {error.code}: {detail}") from None
        except TimeoutError as error:
            raise ModelTimeoutError(f"Ollama did not answer within {timeout_s}s") from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise ModelTimeoutError(f"Ollama did not answer within {timeout_s}s") from error
            raise ModelUnavailableError(
                f"Ollama is not reachable at {self.config.base_url} ({error.reason}); "
                "start it with `ollama serve`"
            ) from error
        except ConnectionError as error:
            raise ModelUnavailableError(f"Ollama connection failed: {error}") from error

        if len(raw) > MAX_RESPONSE_BYTES:
            raise ModelResponseError("Ollama response exceeded the size limit")
        try:
            payload = json.loads(raw)
        except ValueError:
            raise ModelResponseError("Ollama returned a non-JSON response") from None
        if not isinstance(payload, dict):
            raise ModelResponseError("Ollama returned an unexpected response shape")
        return payload

    # --- ChatModel ----------------------------------------------------------------------

    def check_available(self) -> None:
        tags = self._request("/api/tags", None, timeout_s=10.0)
        for entry in tags.get("models", []):
            if isinstance(entry, dict) and entry.get("name") == self.config.model:
                digest = entry.get("digest")
                if isinstance(digest, str) and digest.isalnum():
                    self._digest = digest[:64].lower()
                return
        raise ModelUnavailableError(
            f"model {self.config.model!r} is not installed in the local Ollama; it is not "
            f"downloaded automatically (run `ollama pull {self.config.model}` if approved)"
        )

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        response_schema: dict[str, Any],
        timeout_s: float,
    ) -> ModelReply:
        c = self.config
        options: dict[str, Any] = {
            "temperature": c.temperature,
            "num_ctx": c.context_tokens,
            "num_predict": c.max_output_tokens,
        }
        if c.sampling_seed is not None:
            options["seed"] = c.sampling_seed
        body = {
            "model": c.model,
            "stream": False,
            "keep_alive": c.keep_alive,
            "format": response_schema,
            "options": options,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        payload = self._request("/api/chat", body, timeout_s=min(timeout_s, c.request_timeout_s))

        if "error" in payload:
            raise ModelResponseError(f"Ollama error: {str(payload['error'])[:300]}")
        message = payload.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ModelResponseError("Ollama reply has no message content")

        def count(key: str) -> int | None:
            value = payload.get(key)
            return value if isinstance(value, int) and value >= 0 else None

        return ModelReply(
            content=content,
            prompt_tokens=count("prompt_eval_count"),
            completion_tokens=count("eval_count"),
            truncated=payload.get("done_reason") == "length",
        )
