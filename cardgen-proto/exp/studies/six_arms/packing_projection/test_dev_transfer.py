import pytest
from six_arms.packing_projection.dev_transfer import (
    candidates_for_pick,
    paircheck,
    summarize,
)


def test_feasibility_filters_only_screen_first_and_preserves_order():
    menu = [{"id": k} for k in ("c", "a", "b")]
    census = [
        {"id": "b", "selected": "first"},
        {"id": "c", "selected": "fallback"},
        {"id": "a", "selected": None},
    ]
    assert candidates_for_pick("L5b", menu, []) == menu
    assert [v["id"] for v in candidates_for_pick("L5c", menu, census)] == ["c", "b"]
    assert candidates_for_pick("L5c", menu, []) == []


def test_same_skeleton_must_have_identical_trial_and_payload():
    left = {
        "eligible": ["a"],
        "offered": ["a"],
        "selection": "a",
        "checks": {"a": [1]},
        "artifact_sha": "one",
    }
    paircheck(left, left)
    with pytest.raises(ValueError, match="adjudication"):
        paircheck(left, dict(left, checks={"a": [2]}))
    with pytest.raises(ValueError, match="matching bytes"):
        paircheck(left, dict(left, artifact_sha="two"))


def test_shared_service_cost_and_failed_plans_stay_separate():
    call = {"request_sha": "abc", "http_ms": 10, "tokens": 5}
    arm = {
        "eligible": ["a", "b"],
        "offered": ["a", "b"],
        "checks": {},
        "call": call,
        "pass": True,
        "all_action_parameters": True,
        "local_ms": 1,
        "layout_ms": 11,
        "artifact_sha": "out",
    }
    result = summarize([{"strict": False}, {"strict": True, "L5b": arm, "L5c": arm}])
    assert result["selector_physical_tokens"] == 5
    assert result["arms"]["L5b"]["logical_selector_tokens"] == 5
    assert result["arms"]["L5c"]["logical_selector_tokens"] == 5
    assert result["assigned"] == 2 and result["entered_layout"] == 1
    assert result["paired_pass"]["both"] == 1 and result["upstream_failed"] == 1
