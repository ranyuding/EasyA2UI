from itertools import product

import pytest
from six_arms.confirmation_deadline_sensitivity import (
    ARMS,
    deadline_state,
    paired_bounds,
    summarize,
)


@pytest.mark.parametrize(
    ("quality", "elapsed", "expected"),
    [
        ("pass", 5000, "pass"),
        ("pass", 5000.001, "fail"),
        ("unknown", 5001, "fail"),
        ("fail", None, "fail"),
        ("pass", None, "unknown"),
        ("unknown", 100, "unknown"),
        ("unknown", None, "unknown"),
    ],
)
def test_deadline_state(quality, elapsed, expected):
    assert deadline_state(quality, elapsed, 5000) == expected


def test_pair_bounds_are_sharp_for_all_three_state_pairs():
    possibilities = {"fail": (0,), "pass": (1,), "unknown": (0, 1)}
    for a, b in product(possibilities, repeat=2):
        true_deltas = [y - x for x, y in product(possibilities[a], possibilities[b])]
        assert paired_bounds([a], [b]) == [min(true_deltas), max(true_deltas)]


def test_missing_seats_stay_in_denominator_and_late_evidence_removes_unknown():
    report = summarize(
        ["a", "b", "c"],
        {
            ("a", "L4"): ("unknown", 5001),
            ("a", "L5"): ("pass", 5000),
            ("b", "L4"): ("fail", None),
            ("b", "L5"): ("unknown", 1000),
            ("c", "L4"): ("pass", None),
        },
    )
    assert report["assigned_cases"] == 3
    point = next(row for row in report["curve"] if row["cutoff_ms"] == 5000)
    assert set(point["arms"]) == set(ARMS)
    assert point["arms"]["L4"] == {
        "pass": 0,
        "fail": 2,
        "unknown": 1,
        "additional_late_excluded": 1,
        "pending_with_continuous_on_time_clock": 0,
        "pending_without_continuous_clock": 1,
    }
    assert point["right_minus_left_counts"]["L5-L4"] == [0, 3]
    with pytest.raises(ValueError, match="foreign seat"):
        summarize(["a"], {("a", "L9"): ("pass", 0)})
