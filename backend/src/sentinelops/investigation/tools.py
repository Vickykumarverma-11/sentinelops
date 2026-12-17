"""The model's tool surface: six allow-listed diagnostic tools, validated and fenced.

The model never calls a function. It *names* a tool and supplies arguments;
this module decides, in code:

1. **Allowlist.** The name must be one of ``TOOL_NAMES`` exactly. There is
   no registry the model can extend, no ``getattr`` on user input, no
   shell, Python, file or network tool.
2. **Arguments.** A JSON object, parsed by the tool's own strict request
   model (``extra="forbid"``, bounded fields). ``incident_id`` is set by the
   harness; a different value is rejected, not overridden.
3. **Execution** against the sealed store and topology bound by the harness,
   not supplied by the model.
4. **Rendering.** The report is reduced deterministically (``None`` dropped,
   lists capped to their first and last items, long strings cut, a total
   character budget) and serialised
   as single-line JSON inside an untrusted-data fence. The fence tag is a
   hash of the payload, so the payload cannot contain its own closing line.
   Evidence IDs "seen" are those in the rendered text, collected from
   ``*evidence_id(s)`` fields, never by scanning free text.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from sentinelops.diagnostics import (
    DependencyInspectionRequest,
    ErrorPatternRequest,
    IncidentDetailsRequest,
    LogQueryRequest,
    ServiceHealthRequest,
    ServiceMetricsRequest,
    analyse_error_patterns,
    get_incident_details,
    get_service_health,
    get_service_metrics,
    inspect_dependencies,
    query_service_logs,
)
from sentinelops.diagnostics.errors import DiagnosticInputError
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    request_model: type[BaseModel]
    function: Callable[..., BaseModel]
    needs_topology: bool
    purpose: str


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "get_incident_details",
        IncidentDetailsRequest,
        get_incident_details,
        False,
        "incident title, severity, reported service, detection time, window, evidence counts",
    ),
    ToolSpec(
        "get_service_health",
        ServiceHealthRequest,
        get_service_health,
        True,
        "a service's liveness, readiness and dependency checks: statuses, status changes",
    ),
    ToolSpec(
        "query_service_logs",
        LogQueryRequest,
        query_service_logs,
        True,
        "a page of a service's log events, filtered by level and/or search text",
    ),
    ToolSpec(
        "get_service_metrics",
        ServiceMetricsRequest,
        get_service_metrics,
        True,
        "a service's metric series (observed points, statistics); only applicable metrics",
    ),
    ToolSpec(
        "inspect_dependencies",
        DependencyInspectionRequest,
        inspect_dependencies,
        True,
        "a service's dependencies with their health summaries, and its dependents",
    ),
    ToolSpec(
        "analyse_error_patterns",
        ErrorPatternRequest,
        analyse_error_patterns,
        True,
        "a service's warning/error logs grouped by error type, message and time bucket",
    ),
)
TOOL_NAMES: tuple[str, ...] = tuple(t.name for t in TOOLS)
_BY_NAME = {t.name: t for t in TOOLS}


class InvalidToolRequest(Exception):
    """The model's request is not an allowed tool call (§5.3). Counted, not fatal."""


@dataclass(frozen=True, slots=True)
class ValidatedCall:
    spec: ToolSpec
    request: BaseModel

    @property
    def input_json(self) -> str:
        return self.request.model_dump_json()


def validate_call(name: object, arguments: object, *, incident_id: str) -> ValidatedCall:
    if not isinstance(name, str) or name not in _BY_NAME:
        shown = name[:60] if isinstance(name, str) else type(name).__name__
        raise InvalidToolRequest(f"unknown tool {shown!r}; allowed: {', '.join(TOOL_NAMES)}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise InvalidToolRequest("arguments must be a JSON object")
    supplied = arguments.get("incident_id", incident_id)
    if supplied != incident_id:
        raise InvalidToolRequest("incident_id is fixed by the investigator and cannot be changed")
    spec = _BY_NAME[name]
    try:
        request = spec.request_model.model_validate_json(
            json.dumps({**arguments, "incident_id": incident_id})
        )
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}"
            for e in error.errors(include_input=False, include_url=False)
        )
        raise InvalidToolRequest(f"invalid arguments for {name}: {problems}"[:480]) from None
    return ValidatedCall(spec, request)


def execute(
    call: ValidatedCall, *, store: SealedEvidenceStore, topology: ServiceTopology
) -> BaseModel:
    """Run the call. ``DiagnosticInputError`` is a rejected request (§5.3), re-raised as
    ``InvalidToolRequest``; every other exception propagates (→ ``tool_error``)."""

    kwargs: dict[str, object] = {"store": store}
    if call.spec.needs_topology:
        kwargs["topology"] = topology
    try:
        return call.spec.function(call.request, **kwargs)
    except DiagnosticInputError as error:
        raise InvalidToolRequest(f"{type(error).__name__}: {error}"[:480]) from None


# --- Rendering -------------------------------------------------------------------------------

LIST_CAPS = (12, 8, 5, 3, 1, 0)
STRING_CAPS = (240, 80)


def _reduce(node: Any, list_cap: int, string_cap: int) -> Any:
    if isinstance(node, dict):
        return {
            k: _reduce(v, list_cap, string_cap)
            for k, v in node.items()
            if v is not None and v != [] and v != {}
        }
    if isinstance(node, list):
        if len(node) <= list_cap:
            return [_reduce(v, list_cap, string_cap) for v in node]
        # Keep both ends: the start of a series and its latest state both matter.
        head, tail = (list_cap + 1) // 2, list_cap // 2
        kept = [_reduce(v, list_cap, string_cap) for v in node[:head]]
        kept.append(f"[{len(node) - list_cap} more items not shown]")
        kept += [_reduce(v, list_cap, string_cap) for v in node[len(node) - tail :]] if tail else []
        return kept
    if isinstance(node, str) and len(node) > string_cap:
        return node[:string_cap] + f"[{len(node) - string_cap} more characters not shown]"
    return node


def _is_id(value: object) -> bool:
    # Omission markers ("[3 more items not shown]") sit in the same lists.
    return isinstance(value, str) and not value.startswith("[")


def evidence_ids_in(node: Any) -> set[str]:
    """Values of fields named ``*evidence_id`` / ``*evidence_ids`` (never free text)."""

    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith("evidence_id") and _is_id(value):
                found.add(value)
            elif key.endswith("evidence_ids") and isinstance(value, list):
                found.update(v for v in value if _is_id(v))
            else:
                found |= evidence_ids_in(value)
    elif isinstance(node, list):
        for value in node:
            found |= evidence_ids_in(value)
    return found


@dataclass(frozen=True, slots=True)
class RenderedOutput:
    text: str  # fenced, ready for the prompt
    payload: str  # the JSON inside the fence
    evidence_ids: tuple[str, ...]  # sorted; exactly those visible in the payload
    reduced: bool


def fence(payload: str) -> str:
    tag = hashlib.sha256(payload.encode()).hexdigest()[:16]
    return f"BEGIN UNTRUSTED DATA {tag}\n{payload}\nEND UNTRUSTED DATA {tag}"


def render(report: BaseModel, *, max_chars: int) -> RenderedOutput:
    tree = report.model_dump(mode="json")
    payload, reduced_tree = "", tree
    for string_cap in STRING_CAPS:
        for list_cap in LIST_CAPS:
            reduced_tree = _reduce(tree, list_cap, string_cap)
            payload = json.dumps(reduced_tree, ensure_ascii=True, separators=(",", ":"))
            if len(payload) <= max_chars:
                break
        if len(payload) <= max_chars:
            break
    if len(payload) > max_chars:
        reduced_tree = {"notice": "output too large to show; narrow the request"}
        payload = json.dumps(reduced_tree)
    reduced = reduced_tree != _reduce(tree, 10**9, 10**9)
    return RenderedOutput(
        text=fence(payload),
        payload=payload,
        evidence_ids=tuple(sorted(evidence_ids_in(reduced_tree))),
        reduced=reduced,
    )
