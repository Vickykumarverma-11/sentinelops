"""Canonical JSON serialization and SHA-256 fingerprints (DOMAIN_MODEL.md §6.5, ADR-006).

``canonical_bytes(value)`` turns a tree of plain values into one exact byte
string; ``fingerprint(value)`` is the lowercase SHA-256 hex digest of those
bytes. Equal content always gives equal bytes, independent of dictionary
insertion order and of ``PYTHONHASHSEED``.

**Accepted values (explicit allow-list; anything else raises ``TypeError``):**

- ``None`` → ``null``
- ``bool`` → ``true`` / ``false`` (checked before ``int``: ``bool`` is an ``int``)
- ``int`` → decimal integer
- ``float`` → shortest round-trip form (``float.__repr__``, as ``json`` uses);
  ``-0.0`` becomes ``0.0``; NaN and ±infinity raise ``ValueError``
- ``StrEnum`` member → its value (checked before ``str``)
- ``str`` → JSON string, non-ASCII characters kept as UTF-8
- ``datetime`` → ``"YYYY-MM-DDTHH:MM:SS.ffffffZ"`` (always six microsecond
  digits); it must be timezone-aware with a UTC offset of exactly zero, the
  rule of ``domain.datetimes.ensure_utc``; naive or non-zero-offset values raise
  ``ValueError``
- ``dict`` with ``str`` (or ``StrEnum``) keys → object with sorted keys; a
  ``StrEnum`` key is written as its value (it cannot collide with an equal
  ``str`` key: Python already treats the two as one key)
- ``list`` and ``tuple`` → array, order preserved

``int``, ``float``, ``str``, ``datetime``, ``dict``, ``list`` and ``tuple`` must
be exactly those types: subclasses (``IntEnum``, ``NamedTuple``, ``defaultdict``,
``OrderedDict``…) and other mappings (``MappingProxyType``) are rejected rather
than converted, so nothing is stringified or flattened implicitly. A reference
cycle raises ``ValueError``.

Models are not accepted directly: callers pass ``model.model_dump(mode="python")``,
whose read-only mappings the domain serializers already turn into plain ``dict``s.
This module adds no envelope; that belongs to the evidence store.
"""

import hashlib
import json
import math
from datetime import datetime, timedelta
from enum import StrEnum

__all__ = ["canonical_bytes", "fingerprint"]

_ZERO = timedelta(0)


def canonical_bytes(value: object) -> bytes:
    """Return the canonical UTF-8 JSON encoding of ``value`` (see the module docstring).

    Raises ``TypeError`` for an unsupported type or dictionary key, and
    ``ValueError`` for a non-finite float, a naive or non-UTC datetime, or a
    reference cycle. Error messages name
    the offending location, e.g. ``$["values"]["latency"][2]``.
    """

    plain = _plain(value, "$", set())
    text = json.dumps(
        plain,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")


def fingerprint(value: object) -> str:
    """Return the lowercase SHA-256 hex digest of ``canonical_bytes(value)``."""

    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _plain(value: object, path: str, active: set[int]) -> object:
    if value is None:
        return None

    kind = type(value)

    if kind is bool:
        return value

    if kind is int:
        return value

    if kind is float:
        if not math.isfinite(value):
            raise ValueError(f"{path}: non-finite float {value!r} is not allowed")
        return 0.0 if value == 0.0 else value

    if isinstance(value, StrEnum):
        return value.value

    if kind is str:
        return value

    if kind is datetime:
        return _datetime_text(value, path)

    if kind is dict or kind is list or kind is tuple:
        marker = id(value)
        if marker in active:
            raise ValueError(f"{path}: reference cycle")
        active.add(marker)
        try:
            if kind is dict:
                return _plain_dict(value, path, active)
            return [_plain(item, f"{path}[{index}]", active) for index, item in enumerate(value)]
        finally:
            active.discard(marker)

    raise TypeError(f"{path}: unsupported type {kind.__module__}.{kind.__qualname__}")


def _plain_dict(value: dict, path: str, active: set[int]) -> dict[str, object]:
    result: dict[str, object] = {}

    for key, item in value.items():
        if isinstance(key, StrEnum):
            text = key.value
        elif type(key) is str:
            text = key
        else:
            raise TypeError(
                f"{path}: dictionary key of type {type(key).__qualname__} is not a string"
            )

        result[text] = _plain(item, f"{path}[{json.dumps(text, ensure_ascii=False)}]", active)

    return result


def _datetime_text(value: datetime, path: str) -> str:
    offset = value.utcoffset()

    if offset is None:
        raise ValueError(f"{path}: naive datetime is not allowed; use timezone-aware UTC")

    if offset != _ZERO:
        raise ValueError(f"{path}: datetime must be UTC (offset 00:00), got offset {offset}")

    return (
        f"{value.year:04d}-{value.month:02d}-{value.day:02d}T"
        f"{value.hour:02d}:{value.minute:02d}:{value.second:02d}."
        f"{value.microsecond:06d}Z"
    )
