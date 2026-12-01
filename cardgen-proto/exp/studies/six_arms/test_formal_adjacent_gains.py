from collections import Counter

from six_arms import formal_adjacent_gains as gains


def test_adjacent_differences_use_the_same_arm_outcome_for_both_steps(monkeypatch):
    monkeypatch.setattr(gains, "REPLICATES", 50)
    roster = {"c1": {"family": "same"}, "c2": {"family": "same"}}
    states = {
        (case, arm): {"technical": status}
        for case, row in (
            ("c1", ("fail", "missing", "fail", "missing", "pass", "missing")),
            ("c2", ("pass", "fail", "fail", "fail", "missing", "pass")),
        )
        for arm, status in zip(gains.ARMS, row, strict=True)
    }
    totals = {
        arm: Counter(states[case, arm]["technical"] for case in roster)
        for arm in gains.ARMS
    }
    step = ("L5", "L6")
    histogram = gains.family_histogram(states, roster, step, "technical")
    result = gains.summarize(histogram, totals, step, tasks=2, families=1)
    assert histogram == [[2, 1, 1]]
    assert result["finite_net_bounds_allowing_missing"] == [-1, 3]
    assert result["obtained_rate_gap_pp"] == 50
