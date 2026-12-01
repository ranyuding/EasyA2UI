from six_arms import formal_joint_resource_caps as study


def test_missing_usage_is_a_lower_bound_under_a_finite_cap():
    assert study.state("pass", 5000, 3000, 0, 5, 3000) == "pass"
    assert study.state("pass", 5001, 3000, 0, 5, 3000) == "fail"
    assert study.state("pass", 5000, 3001, 1, 5, 3000) == "fail"
    assert study.state("pass", 5000, 3000, 1, 5, 3000) == "missing"
    assert study.state("pass", 5000, 3000, 1, 5, None) == "pass"
    assert study.state("missing", 5000, 3000, 0, 5, 3000) == "missing"
    assert study.state("fail", 1000, 300, 0, 5, 3000) == "fail"


def test_retains_all_pairs_and_finite_missingness_range():
    values = {(t, a): ("fail", 1, 1, 0) for t in range(3) for a in study.tradeoff.ARMS}
    values[0, "L5"] = "pass", 5000, 3000, 1
    values[1, "L5"] = "pass", 4900, 3000, 0
    values[0, "L6"] = "pass", 5000, 3000, 0
    values[1, "L6"] = "pass", 4200, 3000, 0
    values[2, "L6"] = "pass", 3900, 3000, 0
    row = study.cell(range(3), values, 5, 3000)
    assert row["paired_l5_l6_states"] == {
        "missing/pass": 1,
        "pass/pass": 1,
        "fail/pass": 1,
    }
    assert row["l6_minus_l5_missingness_bounds_tasks"] == [1, 2]
    assert row["strict_leader_under_all_unresolved_completions"] == "L6"
