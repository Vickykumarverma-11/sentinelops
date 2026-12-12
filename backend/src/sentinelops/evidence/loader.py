"""Strict loading of a sealed evidence store from canonical bytes (DOMAIN_MODEL.md §6.5).

``load_sealed_store(data, topology=...)`` treats ``data`` as untrusted and
accepts it only if it is exactly the canonical encoding of a valid store:

1. ``data`` must be non-empty ``bytes`` and valid UTF-8 JSON, with no duplicate
   object keys at any depth and no non-finite numbers (``NaN``, ``Infinity``,
   or a literal such as ``1e400`` that overflows to infinity).
2. The root must be an object with exactly the keys ``schema_version``,
   ``incident`` and ``evidence``; ``schema_version`` must be the integer ``1``
   (``true`` is rejected); ``incident`` an object; ``evidence`` an array of
   objects.
3. The incident and every evidence item are rebuilt with the existing
   Pydantic domain models (JSON-mode validation, so extra and missing fields,
   wrong types and invalid values are rejected by the models themselves). The
   evidence type comes from the ID segment (``MET``, ``LOG``, ``HC``) and must
   agree with the rebuilt model's ``EVIDENCE_TYPE``.
4. The items are added, in input order, to a new ``EvidenceStore`` built with
   the supplied topology, and the builder is sealed: the same validation path
   as generation (incident open, reported service, ownership, window, unique
   IDs, topology, ``ObservableEvidence``).
5. The sealed store's canonical bytes must equal ``data`` byte for byte, which
   rejects any non-canonical but otherwise valid input: other key order,
   whitespace, a trailing newline, another datetime or float spelling,
   reordered evidence, or a field whose default was omitted. Finally
   ``verify()`` re-checks the fingerprint against the live objects.

The topology is an input, not part of the envelope or fingerprint.

**What it cannot detect.** A store re-encoded after a *consistent* edit (valid,
canonical, but different content) loads, with a different fingerprint. Only a
comparison with a trusted reference fingerprint, held outside the bytes,
detects that; the loader returns the fingerprint for that comparison.

Errors: ``TypeError`` if ``data`` is not ``bytes`` or ``topology`` not exactly a
``ServiceTopology``; otherwise ``EvidenceLoadError`` (an
``EvidenceStoreError``), chained to the underlying cause.

This module imports only ``domain`` and ``evidence``.
"""

import json
import math
import re
from typing import Any

from pydantic import ValidationError

from sentinelops.domain.errors import DomainError
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.incident import Incident
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import (
    SCHEMA_VERSION,
    EvidenceStore,
    EvidenceStoreError,
    SealedEvidenceStore,
)

__all__ = ["EvidenceLoadError", "load_sealed_store"]

_ENVELOPE_KEYS = frozenset({"schema_version", "incident", "evidence"})

_MODEL_BY_SEGMENT: dict[str, type[MetricSnapshot | LogEvent | HealthCheckResult]] = {
    "MET": MetricSnapshot,
    "LOG": LogEvent,
    "HC": HealthCheckResult,
}

# Only the type segment is read here; the full ID is validated by the model.
_SEGMENT = re.compile(r"^INC-[^-]+-([A-Z]+)-")


class EvidenceLoadError(EvidenceStoreError):
    """The bytes are not the canonical encoding of a valid sealed store."""


def load_sealed_store(data: bytes, *, topology: ServiceTopology) -> SealedEvidenceStore:
    """Rebuild a ``SealedEvidenceStore`` from its canonical bytes; see the module docstring."""

    if type(data) is not bytes:
        raise TypeError(f"data must be bytes, got {type(data).__name__}")

    if type(topology) is not ServiceTopology:
        raise TypeError(f"topology must be a ServiceTopology, got {type(topology).__name__}")

    envelope = _parse(data)
    incident = _model(Incident, envelope["incident"], "incident")
    items = [_evidence(raw, index) for index, raw in enumerate(envelope["evidence"])]

    try:
        builder = EvidenceStore(incident=incident, topology=topology)

        for item in items:
            builder.add(item)

        sealed = builder.seal()
    except (DomainError, ValidationError, ValueError) as error:
        # ValueError includes a string the canonical encoder cannot encode as
        # UTF-8 (a lone surrogate escaped in the JSON, e.g. "\ud800").
        raise EvidenceLoadError(f"store content is invalid: {error}") from error

    if sealed.canonical_bytes() != data:
        raise EvidenceLoadError("data is valid but not in canonical form")

    sealed.verify()

    return sealed


def _parse(data: bytes) -> dict[str, Any]:
    if not data:
        raise EvidenceLoadError("data is empty")

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise EvidenceLoadError(f"data is not valid UTF-8: {error}") from error

    try:
        root = json.loads(
            text,
            object_pairs_hook=_unique_keys,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except json.JSONDecodeError as error:
        raise EvidenceLoadError(f"data is not valid JSON: {error}") from error
    except RecursionError as error:
        raise EvidenceLoadError("data is nested too deeply") from error

    if type(root) is not dict:
        raise EvidenceLoadError(f"envelope must be a JSON object, got {type(root).__name__}")

    if set(root) != _ENVELOPE_KEYS:
        missing = sorted(_ENVELOPE_KEYS - set(root))
        extra = sorted(set(root) - _ENVELOPE_KEYS)
        raise EvidenceLoadError(f"envelope keys are wrong: missing {missing}, extra {extra}")

    version = root["schema_version"]

    if type(version) is not int or version != SCHEMA_VERSION:
        raise EvidenceLoadError(
            f"unsupported schema_version {version!r}; expected the integer {SCHEMA_VERSION}"
        )

    if type(root["incident"]) is not dict:
        raise EvidenceLoadError("incident must be a JSON object")

    if type(root["evidence"]) is not list:
        raise EvidenceLoadError("evidence must be a JSON array")

    return root


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}

    for key, value in pairs:
        if key in result:
            raise EvidenceLoadError(f"duplicate JSON object key {key!r}")
        result[key] = value

    return result


def _reject_constant(name: str) -> float:
    raise EvidenceLoadError(f"non-finite JSON number {name} is not allowed")


def _finite_float(text: str) -> float:
    value = float(text)

    if not math.isfinite(value):
        raise EvidenceLoadError(f"non-finite JSON number {text} is not allowed")

    return value


def _model[M: (Incident, MetricSnapshot, LogEvent, HealthCheckResult)](
    model: type[M], raw: dict[str, Any], where: str
) -> M:
    # JSON-mode validation: the domain types are strict in Python mode (for
    # example, datetimes must be datetime objects), and JSON mode is how they
    # accept their serialized form.
    try:
        return model.model_validate_json(json.dumps(raw, allow_nan=False))
    except ValidationError as error:
        raise EvidenceLoadError(f"{where} is not a valid {model.__name__}: {error}") from error


def _evidence(raw: object, index: int) -> MetricSnapshot | LogEvent | HealthCheckResult:
    where = f"evidence[{index}]"

    if type(raw) is not dict:
        raise EvidenceLoadError(f"{where} must be a JSON object")

    evidence_id = raw.get("id")

    if type(evidence_id) is not str:
        raise EvidenceLoadError(f"{where} has no string id")

    match = _SEGMENT.match(evidence_id)
    model = _MODEL_BY_SEGMENT.get(match.group(1)) if match else None

    if model is None:
        raise EvidenceLoadError(f"{where} has an unknown evidence type in id {evidence_id!r}")

    item = _model(model, raw, where)

    if type(item) is not model or item.EVIDENCE_TYPE != match.group(1) or item.id != evidence_id:
        raise EvidenceLoadError(f"{where}: id {evidence_id!r} does not match its evidence type")

    return item
