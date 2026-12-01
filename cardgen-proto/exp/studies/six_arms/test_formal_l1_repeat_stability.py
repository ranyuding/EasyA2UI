from six_arms import formal_l1_repeat_stability as study


def evidence(*, status, raw, artifact):
    return {
        "initial_technical": status,
        "final_technical": status,
        "raw": raw,
        "readable": artifact is not None,
        "contract": artifact,
        "first_artifact": artifact,
        "final_artifact": artifact,
    }


def test_comparison_uses_separate_conditional_denominators():
    sources = {"a": {"size": "2x2"}, "b": {"size": "2x2"}, "c": {"size": "2x4"}}
    old = {
        "a": evidence(status="fail", raw="a-rejected", artifact=None),
        "b": evidence(status="pass", raw="b-raw", artifact="b-artifact"),
        "c": evidence(status="pass", raw="c-raw", artifact="c-artifact"),
    }
    new = {
        "a": evidence(status="fail", raw="a-rejected", artifact=None),
        "b": evidence(status="pass", raw="b-alternate", artifact="b-artifact"),
    }

    summary = study.summarize(sources, old, new)
    assert summary["all_assigned"]["assigned_pairs"] == 3
    assert summary["all_assigned"]["raw"] == {
        "historical_present": 3,
        "repeat_present": 2,
        "both_present": 2,
        "same_among_both": 1,
    }
    assert summary["all_assigned"]["final_artifact"] == {
        "historical_present": 2,
        "repeat_present": 1,
        "both_present": 1,
        "same_among_both": 1,
    }
    assert summary["all_assigned"]["readable_wire"] == {
        "historical": 2,
        "repeat": 1,
        "both": 1,
    }
    assert summary["2x4"]["final_technical"]["state_counts_historical_then_repeat"] == {
        "pass/missing": 1,
    }


def test_technical_drift_keeps_unknown_pairs_in_bounds():
    pairs = [
        ({"decision": old}, {"decision": new})
        for old, new in (
            ("pass", "fail"),
            ("fail", "pass"),
            ("fail", "pass"),
            ("pass", "pass"),
            ("pass", "missing"),
            ("missing", "pass"),
            ("missing", "missing"),
        )
    ]

    summary = study.paired_decision(pairs, "decision")
    assert summary["historical_confirmed_pass"] == 3
    assert summary["repeat_confirmed_pass"] == 4
    assert summary["pairs_both_known"] == 4
    assert summary["known_pass_fail_flips"] == 3
    assert summary["repeat_minus_historical_missingness_bounds_tasks"] == [-1, 3]
