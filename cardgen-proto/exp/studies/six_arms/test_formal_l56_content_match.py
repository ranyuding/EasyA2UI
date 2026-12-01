from six_arms.formal_l56_content_match import identity, paired_quality


def test_missing_stage_products_do_not_match_each_other():
    assert identity({"content": None}, {"content": None}, "content") == "unavailable"
    assert identity({"content": "a"}, {"content": "a"}, "content") == "equal"
    assert identity({"content": "a"}, {"content": "b"}, "content") == "different"


def test_paired_outcomes_keep_transport_unknown():
    result = paired_quality(
        ["a", "b"],
        {
            ("a", "L5"): "pass",
            ("a", "L6"): "missing",
            ("b", "L5"): "fail",
            ("b", "L6"): "pass",
        },
    )
    assert result["pair_states_L5_then_L6"] == {"fail/pass": 1, "pass/missing": 1}
    assert result["L5_minus_L6_missingness_bounds_tasks"] == [-1, 0]
