"""The investigator's only view of a language model: a small, typed chat interface.

The graph talks to ``ChatModel``, never to a vendor SDK. ``OllamaChatModel``
(``ollama.py``) implements it against a local Ollama server; tests inject
deterministic doubles. Nothing here knows about the store, the topology or
any label: a model receives text and a JSON schema, and returns text.

Errors are part of the contract:

- ``ModelUnavailableError``: no runtime, or the model is not installed. The
  investigation cannot run; it is raised, not turned into an outcome.
- ``ModelTimeoutError``: the call exceeded its time budget →
  ``failed / timeout``.
- ``ModelResponseError``: the runtime answered, but not with a usable reply →
  ``failed / invalid_model_output``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

Role = Literal["system", "user", "assistant"]


class ModelError(Exception):
    """Base class for model-runtime failures."""


class ModelUnavailableError(ModelError):
    pass


class ModelTimeoutError(ModelError):
    pass


class ModelResponseError(ModelError):
    pass


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Role
    content: str


@dataclass(frozen=True, slots=True)
class ModelReply:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    truncated: bool = False  # the output token limit cut the reply short


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """Non-sensitive description of a model, recorded in every trace."""

    runtime: str  # "ollama", or "test_double" for injected fakes
    name: str
    digest: str | None
    temperature: float
    sampling_seed: int | None
    context_tokens: int
    max_output_tokens: int
    request_timeout_s: float


@runtime_checkable
class ChatModel(Protocol):
    @property
    def identity(self) -> ModelIdentity: ...

    def check_available(self) -> None:
        """Raise ``ModelUnavailableError`` unless the model can answer now."""

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        response_schema: dict[str, Any],
        timeout_s: float,
    ) -> ModelReply:
        """One completion constrained to ``response_schema``; at most ``timeout_s``."""
