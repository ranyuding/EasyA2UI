"""Verify conditional delivery-cost bounds and strict crossings with synthetic totals."""

import pytest
from six_arms.formal_complete_delivery_cost import cost_per_delivery, strict_threshold


@pytest.mark.parametrize(
    ("candidate_upper", "competitor_lower", "competitor_max", "expected"),
    [
        (10, 20, 4, 3),
        (0.3, 0.1, 3, 10),
        (7, 10, 3, 3),
        (0, 10, 3, 1),
        (None, 10, 3, None),
        (10, 0, 3, None),
        (10, -5, 3, None),
        (10, 20, 0, None),
    ],
    ids=[
        "integer-tie",
        "decimal-tie",
        "between-integers",
        "zero-candidate-spend",
        "unbounded-candidate-spend",
        "zero-comparator-spend",
        "negative-comparator-spend",
        "no-comparator-output",
    ],
)
def test_strict_delivery_threshold(
    candidate_upper, competitor_lower, competitor_max, expected
):
    assert (
        strict_threshold(candidate_upper, competitor_lower, competitor_max) == expected
    )


@pytest.mark.parametrize(
    ("cost_pair", "deliveries", "expected"),
    [
        ([30, 60], [3, 6], [5, 20]),
        ([30, 60], [0, 6], [5, None]),
        ([30, None], [3, 6], [5, None]),
        ([30, None], [0, 0], None),
        ([0, 0], [3, 6], [0, 0]),
    ],
    ids=[
        "bounded",
        "none-yet-confirmed",
        "unbounded-spend",
        "zero-possible-deliveries",
        "zero-total-spend",
    ],
)
def test_cost_bounds_pair_optimistic_and_pessimistic_counts(
    cost_pair, deliveries, expected
):
    assert cost_per_delivery(cost_pair, deliveries) == expected
