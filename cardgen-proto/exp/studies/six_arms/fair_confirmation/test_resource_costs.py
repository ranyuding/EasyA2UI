from copy import deepcopy

import pytest
from six_arms.fair_confirmation import resource_costs as costs
from six_arms.fair_confirmation.runner import ARMS


def official(**override):
    return {
        "local_request_id": "local",
        "origin": "official_http",
        "receipt": {
            "request_id": "provider",
            "physical_attempts": 1,
            "http_status": 200,
            "requested_model": costs.MODEL,
            "returned_model": costs.MODEL,
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
            },
            **override,
        },
    }


def test_cache_split_and_identity_boundaries():
    base = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    assert costs.token_range(base) == ("priced_unknown_split", (0, 100, 100, 20))
    assert costs.token_range({**base, "prompt_cache_miss_tokens": 30}) == (
        "priced_exact_split",
        (70, 70, 100, 20),
    )
    assert (
        costs.token_range(
            {
                **base,
                "prompt_cache_hit_tokens": 40,
                "prompt_tokens_details": {"cached_tokens": 39},
            }
        )[0]
        == "inconsistent_usage"
    )
    assert costs.token_range({**base, "total_tokens": 130})[0] == "inconsistent_usage"
    assert costs.token_range({**base, "completion_tokens": None})[0] == "missing_usage"


def test_known_usage_price_range_and_unknown_receipts_stay_distinct():
    unknown = official(http_status=401, usage=None)
    unknown["local_request_id"] = "separate"
    unknown["receipt"]["request_id"] = None
    counts, amounts = costs.inspect_records([official(), unknown], "official_http")
    assert amounts["off_peak"] == [12300, 27000]
    assert counts["request_intents"] == counts["confirmed_physical_attempts"] == 2
    assert counts["unpriced_intents"] == 1
    assert counts["total_tokens"] == 120


def test_full_assignment_cost_per_delivery_and_rehearsal():
    rows = {("case", arm): [] for arm in ARMS}
    rows["case", "L5"] = [official()]
    unknown = official(
        physical_attempts=None, http_status=None, usage=None, request_id=None
    )
    unknown["local_request_id"] = "separate"
    rows["case", "L6"] = [unknown]
    delivery = {arm: {"final": [0, 1]} for arm in ARMS}
    delivery["L5"]["final"] = [1, 1]
    value = costs.summarize(["case"], rows, "official_http", delivery=delivery)
    assert value["by_arm"]["L5"]["nanodollars_per_complete_delivery_if_any"][
        "off_peak"
    ] == [12300, 27000]
    assert value["by_arm"]["L6"]["unknown_physical_intents"] == 1
    assert value["assigned_net_cost_right_minus_left_nanodollars"]["L6-L5"][
        "off_peak"
    ] == [-27000, None]
    assert costs.summarize(["case"], rows, "synthetic")["price_card"] is None
    rows["case", "L4"] = deepcopy(rows["case", "L5"])
    with pytest.raises(ValueError, match="Repeated transport identity"):
        costs.summarize(["case"], rows, "official_http")
