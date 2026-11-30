import importlib
from pathlib import Path

import pytest


@pytest.fixture
def cost(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    return importlib.import_module("six_arms.delivery_cost_sensitivity")


def test_includes_failed_spending_but_no_rate_for_zero_possible_deliveries(cost):
    resources = {
        a: {
            "assigned": 5,
            "total_tokens": 80,
            "executor_seconds": 10,
            "unknown_usage_calls": 1,
        }
        for a in cost.ARMS
    }
    decisions = {a: {"pass": 0, "unknown": 2, "fail": 3} for a in cost.ARMS}
    decisions["L1"] = {"pass": 0, "unknown": 0, "fail": 5}
    arms = cost.conditional_costs(resources, decisions)
    assert arms["L5"]["minimum_tokens_if_any_delivery"] == 40
    assert arms["L5"]["possible_deliveries"] == [0, 2]
    assert arms["L1"]["minimum_seconds_if_any_delivery"] is None
    decisions["L4"]["unknown"] -= 1
    with pytest.raises(ValueError, match="denominator"):
        cost.conditional_costs(resources, decisions)


def test_strict_cost_crossing_and_missing_comparator_meter(cost):
    l5 = {
        "known_tokens": 20,
        "executor_seconds": 8.5,
        "unmetered_calls": 1,
        "possible_deliveries": [0, 4],
    }
    l6 = {
        "known_tokens": 10,
        "executor_seconds": 4.25,
        "unmetered_calls": 0,
        "possible_deliveries": [0, 2],
    }
    result = cost.break_even(l5, l6)
    assert (
        result["known_tokens"]["L6_deliveries_sufficient_for_strictly_lower_cost"] == 3
    )
    assert not result["executor_seconds"]["within_remaining_L6_upper_bound"]
    l6["unmetered_calls"] = 1
    assert set(cost.break_even(l5, l6)) == {"executor_seconds"}
