"""Exact, deterministic occurrence accounting (M8.2).

A stream of occurrences has a constant observable rate ``v`` (per second) over
an active span ``[s, e)``. ``v`` is the value of an observable ``MetricEffect``
or a healthy baseline metric, taken as ``Fraction(repr(value))``: the float the
metric snapshots show is the source of truth (decision L4, the G7 convention).

- ``N(t) = ceil(v × (t − s))`` is the number of occurrences in ``[s, t)``, with
  ``t − s`` an exact number of microseconds.
- Occurrence ``k`` (``k ≥ 1``) happens at exactly ``s + (k − 1) / v``: the first
  one at the start of the span.
- The count for a half-open interval ``[a, b)`` is ``N(b) − N(a)``. Over
  disjoint intervals that cover ``[s, e)`` the counts telescope to ``N(e)``, so
  nothing is counted twice and nothing is lost.

Nothing here knows about faults, scenarios or hidden configuration.
"""

import math
from datetime import datetime, timedelta
from fractions import Fraction

from sentinelops.simulation.log_specs.errors import LogPlanningError

# Above 10^6 occurrences per second, consecutive occurrences are less than one
# microsecond apart and individual timestamps could collide. Rejected, never
# clamped.
MAX_OCCURRENCE_RATE = 1_000_000

_MICROSECONDS_PER_SECOND = 1_000_000
_ONE_MICROSECOND = timedelta(microseconds=1)


def exact_rate(value: float) -> Fraction:
    """The shortest decimal that round-trips ``value``, as an exact fraction."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("rate must be an int or float")

    number = float(value)

    if not math.isfinite(number) or number < 0:
        raise LogPlanningError(f"rate must be finite and non-negative, got {value!r}")

    return Fraction(repr(number))


def require_supported_rate(rate: Fraction, what: str) -> None:
    """Reject a rate above ``MAX_OCCURRENCE_RATE`` (never clamp)."""

    if rate > MAX_OCCURRENCE_RATE:
        raise LogPlanningError(
            f"{what} rate {float(rate)} per second exceeds the supported maximum "
            f"{MAX_OCCURRENCE_RATE} per second"
        )


def elapsed_seconds(start: datetime, end: datetime) -> Fraction:
    """``end − start`` in seconds, exactly (microsecond resolution)."""

    if end < start:
        raise ValueError("end must not be before start")

    return Fraction((end - start) // _ONE_MICROSECOND, _MICROSECONDS_PER_SECOND)


def occurrences_before(rate: Fraction, span_start: datetime, t: datetime) -> int:
    """``N(t) = ceil(rate × (t − span_start))``: occurrences in ``[span_start, t)``."""

    return math.ceil(rate * elapsed_seconds(span_start, t))


def occurrence_offset(rate: Fraction, ordinal: int) -> timedelta:
    """Offset of occurrence ``ordinal`` from the span start, floored to a microsecond.

    The exact time is ``(ordinal − 1) / rate``. Flooring to a whole microsecond
    keeps the timestamp inside the interval that counts the occurrence, because
    interval boundaries are whole microseconds. For ``rate ≤ 10^6`` consecutive
    offsets are strictly increasing.
    """

    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 1:
        raise ValueError("ordinal must be an integer >= 1")

    if rate <= 0:
        raise ValueError("a stream with rate 0 has no occurrences")

    micros = Fraction(ordinal - 1) * _MICROSECONDS_PER_SECOND / rate
    return timedelta(microseconds=math.floor(micros))


def summary_intervals(
    grid_origin: datetime,
    span_start: datetime,
    span_end: datetime,
    step: timedelta,
) -> tuple[tuple[datetime, datetime], ...]:
    """Disjoint half-open intervals covering ``[span_start, span_end)``.

    Boundaries lie on the grid ``grid_origin + j × step``. The first and last
    intervals are partial when the span starts or ends off the grid. An empty
    span gives no intervals.
    """

    if step <= timedelta(0):
        raise ValueError("step must be positive")

    if span_start < grid_origin:
        raise ValueError("span_start must not be before grid_origin")

    intervals: list[tuple[datetime, datetime]] = []
    index = (span_start - grid_origin) // step
    lower = span_start

    while lower < span_end:
        upper = min(span_end, grid_origin + (index + 1) * step)
        intervals.append((lower, upper))
        lower = upper
        index += 1

    return tuple(intervals)
