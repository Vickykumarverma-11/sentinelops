"""UTC datetime type shared by domain models.

DOMAIN_MODEL.md §5: all datetimes are timezone-aware UTC; naive datetimes are
rejected. A non-zero UTC offset is rejected rather than silently converted, so
a caller passing local time finds out immediately.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from pydantic import AfterValidator, Strict

_ZERO_OFFSET = timedelta(0)


def ensure_utc(value: datetime) -> datetime:
    """Return ``value`` with ``tzinfo=UTC`` if it is an aware, zero-offset datetime."""
    offset = value.utcoffset()
    if offset is None:
        raise ValueError("datetime must be timezone-aware UTC; naive datetimes are rejected")
    if offset != _ZERO_OFFSET:
        raise ValueError(f"datetime must be UTC (offset 00:00), got offset {offset}")
    # Normalise any zero-offset tzinfo (e.g. timezone(timedelta(0))) to datetime.UTC
    # so equal instants always carry the same tzinfo object.
    return value.replace(tzinfo=UTC)


# Strict() means Python callers must pass a real ``datetime``: Pydantic will not
# coerce ints (Unix timestamps) or strings. JSON input still accepts ISO 8601
# strings, because strict mode allows strings for datetimes when parsing JSON.
UtcDatetime = Annotated[datetime, Strict(), AfterValidator(ensure_utc)]
