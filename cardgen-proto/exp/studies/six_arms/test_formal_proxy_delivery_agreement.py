"""Synthetic checks for retained proxies and sharp paired score bounds."""

from collections import Counter
from itertools import product

import pytest
from six_arms.formal_proxy_delivery_agreement import assess, pair_bounds


@pytest.mark.parametrize(
    ("proxy", "delivery", "expected"),
    [
        ("pass", "pass", "pass"),
        ("pass", "unknown", "pass"),
        ("pass", "fail", "fail"),
        ("fail", "pass", "fail"),
        ("fail", "unknown", "fail"),
        ("fail", "fail", "fail"),
        ("missing", "pass", "unknown"),
        ("missing", "unknown", "unknown"),
        ("missing", "fail", "fail"),
    ],
)
def test_known_failures_exclude_proxy_and_unavailable_proxy_stays_unknown(
    proxy, delivery, expected
):
    assert assess(proxy, delivery) == expected


def test_pair_bounds_match_every_possible_completion():
    choices = {"pass": (1,), "fail": (0,), "unknown": (0, 1)}
    for left, right in product(choices, repeat=2):
        possible = [a - b for a, b in product(choices[left], choices[right])]
        assert pair_bounds({f"{left}/{right}": 3}) == [
            3 * min(possible),
            3 * max(possible),
        ]


def test_pair_bounds_sum_left_minus_right_with_asymmetric_missingness():
    counts = {
        "pass/fail": 3,
        "fail/pass": 2,
        "pass/unknown": 2,
        "unknown/pass": 3,
        "unknown/fail": 4,
        "fail/unknown": 1,
        "unknown/unknown": 2,
    }
    assert pair_bounds(counts) == [-5, 9]
    assert pair_bounds(
        {"/".join(reversed(state.split("/"))): n for state, n in counts.items()}
    ) == [-9, 5]


def test_artifact_linked_delivery_failures_can_reverse_proxy_lead():
    contradictory = (("pass", "fail"), ("fail", "unknown"))
    cases = [
        contradictory,
        contradictory,
        (("pass", "unknown"), ("pass", "pass")),
        (("fail", "unknown"), ("pass", "pass")),
    ]
    proxy_counts = Counter(f"{left[0]}/{right[0]}" for left, right in cases)
    retained = Counter(f"{assess(*left)}/{assess(*right)}" for left, right in cases)
    assert pair_bounds(proxy_counts) == [1, 1]
    assert retained == {"fail/fail": 2, "pass/pass": 1, "fail/pass": 1}
    assert pair_bounds(retained) == [-1, -1]
