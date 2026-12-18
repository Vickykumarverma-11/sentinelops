"""The LangGraph AI investigator with a local Ollama model.

``graph-v2`` (default, S9.2, ``Strategy.RULES_GUIDED``): the deterministic
rules analysis prepares candidate root causes with record-derived evidence
bundles; the model reviews them, may request a bounded number of extra
observations, and proposes grounded claims for the validator.

The exploratory strategy is kept as the S9/S9.1 ablation baselines:

``graph-v1.1`` (S9.1): the model explores with tools and proposes claims by
reference, which ``diagnostics`` builds from the stored records.
``graph-v1`` (``ClaimMode.RESTATED``, S9): the model restates every claim
field.

One single-agent graph (ADR-012) that calls the six diagnostic tools, keeps
an explicit JSON-safe state, and hands its structured answer to the
deterministic evidence validator in ``diagnostics``. The model proposes; the
validator decides whether a proposal becomes a diagnosis.

Public surface:

- ``investigate_with_model`` and ``ModelInvestigationRequest``: the entry point.
- ``Strategy``: rules-guided (default) or exploratory; ``ClaimMode``:
  grounded (default) or restated claims (exploratory only).
- ``InvestigatorLimits``: iteration, tool-call, format-retry, wall-clock and
  output-size bounds.
- ``ChatModel`` and its errors: the model interface; ``OllamaChatModel`` /
  ``OllamaConfig``: the local implementation.

May import ``domain``, ``evidence`` and ``diagnostics``; never ``simulation``
or ``evaluation`` (T1, T10). Third-party: pydantic and langgraph only.
"""

from sentinelops.investigation.graph import (
    INVESTIGATOR,
    ClaimMode,
    InvestigatorLimits,
    Strategy,
)
from sentinelops.investigation.investigator import (
    InvestigationConfigError,
    InvestigationProgress,
    ModelInvestigationRequest,
    investigate_with_model,
)
from sentinelops.investigation.model import (
    ChatMessage,
    ChatModel,
    ModelError,
    ModelIdentity,
    ModelReply,
    ModelResponseError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from sentinelops.investigation.ollama import OllamaChatModel, OllamaConfig

__all__ = [
    "INVESTIGATOR",
    "ClaimMode",
    "Strategy",
    "ChatMessage",
    "ChatModel",
    "InvestigationConfigError",
    "InvestigationProgress",
    "InvestigatorLimits",
    "ModelError",
    "ModelIdentity",
    "ModelInvestigationRequest",
    "ModelReply",
    "ModelResponseError",
    "ModelTimeoutError",
    "ModelUnavailableError",
    "OllamaChatModel",
    "OllamaConfig",
    "investigate_with_model",
]
