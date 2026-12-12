"""Exact occurrence accounting helpers (M8.2).

Expected values are written literally or recomputed here with ``Fraction``;
nothing is read back from the module under test.
"""

import math
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from sentinelops.simulation.log_specs.accounting import (
    MAX_OCCURRENCE_RATE,
    elapsed_seconds,
    exact_rate,
    occurrence_offset,
    occurrences_before,
    require_supported_rate,
    summary_intervals,
)
from sentinelops.simulation.log_specs.errors import LogPlanningError

W0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
STEP = timedelta(minutes=5)


def at(minutes: float = 0, seconds: float = 0, micros: int = 0) -> datetime:
    return W0 + timedelta(minutes=minutes, seconds=seconds, microseconds=micros)


# --- exact_rate --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (64.8, Fraction(324, 5)),
        (48.0, Fraction(48)),
        (23.976, Fraction(23976, 1000)),
        (0.24, Fraction(6, 25)),
        (0, Fraction(0)),
        (21.599999999999998, Fraction("21.599999999999998")),
    ],
)
def test_exact_rate_uses_the_shortest_decimal(value, expected):
    assert exact_rate(value) == expected


@pytest.mark.parametrize("value", [True, "64.8", None])
def test_exact_rate_rejects_non_numbers(value):
    with pytest.raises(TypeError):
        exact_rate(value)


@pytest.mark.parametrize("value", [-0.1, float("inf"), float("nan")])
def test_exact_rate_rejects_negative_and_non_finite(value):
    with pytest.raises(LogPlanningError):
        exact_rate(value)


# --- high-rate guard ----------------------------------------------------------------


def test_rate_at_the_maximum_is_accepted():
    require_supported_rate(Fraction(MAX_OCCURRENCE_RATE), "x")


def test_rate_above_the_maximum_is_rejected_not_clamped():
    with pytest.raises(LogPlanningError, match="1000001.0 per second exceeds"):
        require_supported_rate(Fraction(1_000_001), "inventory-service fallback")


def test_rate_just_above_the_maximum_is_rejected():
    with pytest.raises(LogPlanningError):
        require_supported_rate(Fraction(MAX_OCCURRENCE_RATE) + Fraction(1, 10**9), "x")


def test_maximum_rate_gives_strictly_increasing_microsecond_offsets():
    rate = Fraction(MAX_OCCURRENCE_RATE)
    offsets = [occurrence_offset(rate, k) for k in range(1, 21)]

    assert offsets == [timedelta(microseconds=k) for k in range(20)]


# --- N(t) and elapsed time ----------------------------------------------------------


def test_elapsed_seconds_is_exact_to_the_microsecond():
    assert elapsed_seconds(at(), at(seconds=1, micros=1)) == Fraction(1_000_001, 1_000_000)


def test_elapsed_seconds_rejects_reversed_times():
    with pytest.raises(ValueError):
        elapsed_seconds(at(1), at())


@pytest.mark.parametrize(
    ("rate", "seconds", "expected"),
    [
        (Fraction(324, 5), 0, 0),
        (Fraction(324, 5), 300, 19_440),
        (Fraction(324, 5), 5_400, 349_920),
        (Fraction(48), 5_400, 259_200),
        (Fraction(23976, 1000), 150, 3_597),  # 3596.4 -> 3597
        (Fraction(23976, 1000), 450, 10_790),  # 10789.2 -> 10790
        (Fraction(23976, 1000), 750, 17_982),  # 17982.0 exactly
        (Fraction(0), 5_400, 0),
    ],
)
def test_occurrences_before(rate, seconds, expected):
    assert occurrences_before(rate, at(), at(seconds=seconds)) == expected


def test_first_occurrence_is_at_the_span_start():
    rate = Fraction(324, 5)
    # N(s) = 0, and any positive time after s already contains occurrence 1.
    assert occurrences_before(rate, at(), at()) == 0
    assert occurrences_before(rate, at(), at(micros=1)) == 1


# --- occurrence offsets -------------------------------------------------------------


@pytest.mark.parametrize(
    ("rate", "ordinal", "micros"),
    [
        (Fraction(324, 5), 1, 0),
        (Fraction(324, 5), 2, 15_432),
        (Fraction(324, 5), 3, 30_864),
        (Fraction(324, 5), 10, 138_888),
        (Fraction(48), 1, 0),
        (Fraction(48), 2, 20_833),
        (Fraction(48), 3, 41_666),
        (Fraction(48), 10, 187_500),
    ],
)
def test_occurrence_offsets_are_floored_to_a_microsecond(rate, ordinal, micros):
    assert occurrence_offset(rate, ordinal) == timedelta(microseconds=micros)


@pytest.mark.parametrize("ordinal", [0, -1, True, 1.0])
def test_occurrence_offset_rejects_invalid_ordinals(ordinal):
    with pytest.raises(ValueError):
        occurrence_offset(Fraction(1), ordinal)


def test_occurrence_offset_rejects_rate_zero():
    with pytest.raises(ValueError):
        occurrence_offset(Fraction(0), 1)


@pytest.mark.parametrize("rate", [Fraction(324, 5), Fraction(23976, 1000), Fraction(1, 3)])
def test_each_offset_falls_in_the_interval_that_counts_it(rate):
    span_start = at(30)
    intervals = summary_intervals(W0, span_start, at(60), STEP)

    for ordinal in range(1, 2_000):
        timestamp = span_start + occurrence_offset(rate, ordinal)
        counting = [
            (a, b)
            for a, b in intervals
            if occurrences_before(rate, span_start, a)
            < ordinal
            <= occurrences_before(rate, span_start, b)
        ]

        if not counting:
            break

        ((a, b),) = counting
        assert a <= timestamp < b


# --- summary intervals --------------------------------------------------------------


def test_intervals_on_the_grid():
    intervals = summary_intervals(W0, at(30), at(120), STEP)

    assert len(intervals) == 18
    assert intervals[0] == (at(30), at(35))
    assert intervals[-1] == (at(115), at(120))


def test_partial_first_and_last_intervals():
    intervals = summary_intervals(W0, at(32, 30), at(107, 10), STEP)

    assert intervals[0] == (at(32, 30), at(35))
    assert intervals[-1] == (at(105), at(107, 10))
    assert len(intervals) == 16


@pytest.mark.parametrize(
    ("start", "end"),
    [(at(30), at(120)), (at(32, 30), at(107, 10)), (at(0, 1), at(0, 2)), (at(3), at(119, 59))],
)
def test_intervals_are_contiguous_disjoint_and_cover_the_span(start, end):
    intervals = summary_intervals(W0, start, end, STEP)

    assert intervals[0][0] == start
    assert intervals[-1][1] == end
    for (a, b), (c, _) in zip(intervals, intervals[1:], strict=False):
        assert a < b == c

    for a, b in intervals:
        assert (b - W0) % STEP == timedelta(0) or b == end
        assert b - a <= STEP


def test_empty_span_gives_no_intervals():
    assert summary_intervals(W0, at(30), at(30), STEP) == ()


def test_invalid_grid_arguments_are_rejected():
    with pytest.raises(ValueError):
        summary_intervals(W0, at(30), at(60), timedelta(0))

    with pytest.raises(ValueError):
        summary_intervals(at(10), at(5), at(60), STEP)


# --- telescoping --------------------------------------------------------------------


@pytest.mark.parametrize(
    "rate",
    [
        Fraction(324, 5),
        Fraction(48),
        Fraction(23976, 1000),
        Fraction("21.599999999999998"),
        Fraction(1, 7),
        Fraction(0),
    ],
)
@pytest.mark.parametrize(
    ("start", "end"), [(at(30), at(120)), (at(32, 30), at(107, 10)), (at(0), at(0, 1))]
)
def test_interval_counts_telescope_to_the_total(rate, start, end):
    intervals = summary_intervals(W0, start, end, STEP)
    counts = [
        occurrences_before(rate, start, b) - occurrences_before(rate, start, a)
        for a, b in intervals
    ]

    assert all(count >= 0 for count in counts)
    micros = (end - start) // timedelta(microseconds=1)
    assert sum(counts) == math.ceil(rate * Fraction(micros, 10**6))


def test_fractional_rate_gives_alternating_interval_counts():
    rate = Fraction(23976, 1000)
    start = at(32, 30)
    intervals = summary_intervals(W0, start, at(45), STEP)
    counts = [
        occurrences_before(rate, start, b) - occurrences_before(rate, start, a)
        for a, b in intervals
    ]

    assert counts == [3_597, 7_193, 7_192]
