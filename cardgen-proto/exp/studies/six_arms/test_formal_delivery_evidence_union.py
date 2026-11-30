import pytest
from six_arms import formal_delivery_evidence_union as union


def test_branch_intersection_and_pairing_use_the_same_seats():
    tasks = {"first", "second", "third"}
    base = {(t, a): "unknown" for t in tasks for a in union.ARMS}
    base["first", "L2"] = "fail"
    common = {("first", "L4")}
    numeric = {("second", "L4"), ("second", "L5")}
    alarm = {("third", "L5")}
    result = union.combine_seats(tasks, base, common, numeric, alarm)
    assert result["numeric_and_prior_action_branch"] == 3
    assert result["alarm_and_prior_action_branch"] == 2
    assert result["intersection"] == 1
    assert result["unique_added_vetoes"] == 4
    assert result["total"] == {"fail": 5, "unknown": 13, "pass": 0}
    assert result["paired"]["L5-L4"] == {
        "net_bounds": [-1, 1],
        "pair_counts": {"unknown/fail": 1, "fail/fail": 1, "fail/unknown": 1},
    }
    assert (
        union.combine_seats({"first"}, base, common, numeric, alarm)[
            "unique_added_vetoes"
        ]
        == 1
    )


def test_refuses_double_count_and_baseline_overwrite():
    base = {("t", a): "unknown" for a in union.ARMS}
    veto = {("t", "L4")}
    with pytest.raises(ValueError, match="Overlapping"):
        union.combine_seats({"t"}, base, set(), veto, veto)
    base["t", "L4"] = "fail"
    with pytest.raises(ValueError, match="overwrite"):
        union.combine_seats({"t"}, base, veto, set(), set())


def test_unknown_pairs_remain_unresolved():
    assert union.paired_summary({"unknown/unknown": 2, "pass/fail": 1}) == [-1, 3]
    with pytest.raises(ValueError, match="Invalid pair"):
        union.paired_summary({"unknown/unknown": -1})
