from six_arms import formal_joint_coverage_sensitivity as study


def test_reference_boundary_is_inclusive_and_other_gates_keep_precedence():
    measured = {
        "technical": "pass",
        "fidelity": "all_sourced",
        "coverage_state": "measured",
        "covered": 4,
        "references": 5,
    }
    assert study.verdict(measured, "clear", 80) == "pass"
    assert study.verdict(measured, "no_button", 81) == "fail"
    assert study.verdict(measured, "unassessed", 80) == "missing"
    assert (
        study.verdict({**measured, "fidelity": "empty_data"}, "clear", 80) == "missing"
    )
    assert study.verdict({**measured, "fidelity": "empty_data"}, "clear", 90) == "fail"
    unknown = {
        **measured,
        "coverage_state": "empty_reference",
        "covered": None,
        "references": 0,
    }
    assert study.verdict(unknown, "clear", 80) == "missing"
    assert study.verdict(unknown, "ellipsis", 80) == "fail"
    assert (
        study.verdict({**unknown, "fidelity": "some_unsourced"}, "clear", 80) == "fail"
    )
