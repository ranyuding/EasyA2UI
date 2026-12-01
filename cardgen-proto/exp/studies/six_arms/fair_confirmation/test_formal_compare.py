import pytest
from six_arms.fair_confirmation.formal_compare import analyze
from six_arms.fair_confirmation.runner import ARMS


def plan(*groups, purpose="confirmation"):
    return {
        "schema": "six-arm-confirmation-private-plan-v1",
        "purpose": purpose,
        "roster": {
            f"q{i}": {"group": group, "source_sha256": f"sha{i}"}
            for i, group in enumerate(groups)
        },
    }


def seat(case, arm, delivery, generation=10, common_exit=5, **overrides):
    return (
        case,
        {
            "arm": arm,
            "source_sha256": case.replace("q", "sha", 1),
            "status": "accepted",
            "timing_status": "continuous",
            "final_delivery": delivery,
            "generation_ms": generation,
            "common_exit_ms": common_exit,
            **overrides,
        },
    )


def complete(preferred, *, equal_time=False, equal_quality=False):
    rows = []
    for case, fast_ms in (("q0", 10), ("q1", 11), ("q2", 11), ("q3", 11)):
        for arm in ARMS:
            delivery = arm == preferred and case != "q3" and not equal_quality
            generation = fast_ms if arm == preferred and not equal_time else 20
            rows.append(seat(case, arm, delivery, generation=generation))
    return rows


def test_primary_bounds_use_every_assignment_and_keep_unknown_cells_distinct():
    rows = [
        seat("q0", "L4", False),
        seat("q0", "L5", True),
        seat("q1", "L4", True),
        seat("q1", "L5", False),
        seat("q2", "L4", None, final_technical=True),
        seat("q2", "L5", True),
    ]
    registered = plan("a", "a", "b", "c")
    result = analyze(registered, rows)
    assert result == analyze(registered, list(reversed(rows)))
    assert result["assigned_cases"] == 4
    assert result["primary"]["contrast"] == "L5-L4"
    assert result["primary"]["full_assigned_bounds_pp"] == [-25, 50]
    assert result["primary"]["paired_observed"] == 2
    joint = result["comparisons"]["L5-L4"]["final_delivery"]["joint_status"]
    assert joint["unknown/pass"] == joint["unknown/unknown"] == 1
    assert result["primary"]["exact_group_sign"] is None
    assert result["focus"]["state"] == "confirmation_no_supported_dominance"
    assert result["focus"]["not_ruled_out"] is None


def test_sampling_keeps_siblings_together_and_uses_the_drawn_case_count():
    registered = plan("three-siblings", "three-siblings", "three-siblings", "other")
    rows = [
        seat(case, arm, (case == "q3") == (arm == "L4"))
        for case in registered["roster"]
        for arm in ("L4", "L5")
    ]
    result = analyze(registered, rows)
    assert result["primary"]["full_assigned_bounds_pp"] == [50, 50]
    assert result["primary"]["cluster_bootstrap_outer_ci95_pp"] == [-100, 100]
    assert result["focus"]["unique_focus"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"timing_status": "replayed"},
        {"generation_ms": None},
        {"status": "transport_unconfirmed"},
        {"status": "execution_interrupted"},
        {"common_exit_ms": None},
    ],
)
def test_censored_incomplete_or_replayed_clocks_cannot_support_ranking(overrides):
    result = analyze(
        plan("a", "b"),
        [seat("q0", "L4", False), seat("q0", "L5", True, generation=1)]
        + [seat("q1", "L4", False), seat("q1", "L5", True, **overrides)],
    )
    comparison = result["comparisons"]["L5-L4"]
    assert comparison["final_delivery"]["full_assigned_bounds_pp"] == [100, 100]
    terminal = comparison["terminal_time"]
    assert terminal["paired_observed"] == 1
    assert terminal["observed_pair_delta_ms"]["unknown"] == 1
    assert terminal["observed_pair_mean_delta_ms"] == -9
    assert terminal["simultaneous_interval_ms"] is None
    assert terminal["exact_group_sign"] is None
    assert result["focus"]["supported_dominance"] == []


def test_early_terminations_use_execution_to_end_and_keep_shared_exit_time():
    rows = [
        row
        for i in ("q0", "q1", "q2", "q3")
        for row in (
            seat(
                i,
                "L4",
                False,
                generation=20,
                common_exit=None,
                status="stage_rejected",
                failed_stage="content",
            ),
            seat(i, "L5", i != "q3", generation=10, common_exit=6 if i == "q0" else 7),
        )
    ]
    result = analyze(plan("a", "a", "b", "b"), rows)
    assert result["comparisons"]["L5-L4"]["terminal_time"][
        "simultaneous_interval_ms"
    ] == [-3.5, -3]
    signs = result["comparisons"]["L5-L4"]["terminal_time"]["exact_group_sign"]
    assert signs["negative_groups"] == 2
    assert signs["two_sided_p_value"] == 0.5
    assert result["focus"]["supported_dominance"] == []


def test_superior_quality_and_slower_terminal_time_stay_a_tradeoff():
    rows = [
        seat(
            case,
            arm,
            arm == "L5" and case != "q3",
            generation=20 if arm == "L5" else fast_ms,
        )
        for case, fast_ms in (("q0", 10), ("q1", 11), ("q2", 11), ("q3", 11))
        for arm in ("L4", "L5")
    ]
    result = analyze(plan("a", "a", "b", "b"), rows)
    assert result["primary"]["cluster_bootstrap_outer_ci95_pp"] == [50, 100]
    assert result["comparisons"]["L5-L4"]["terminal_time"][
        "simultaneous_interval_ms"
    ] == [9, 9.5]
    assert result["focus"]["supported_dominance"] == []


@pytest.mark.parametrize("positive", [10, 11])
def test_focus_requires_both_intervals_and_the_adjusted_exact_group_directions(
    positive,
):
    groups = [f"group{i}" for i in range(positive + 1)]
    rows = [
        seat(
            f"q{i}",
            arm,
            arm == "L6" and i < positive,
            generation=10 + i % 2 if arm == "L6" else 20,
        )
        for i in range(positive + 1)
        for arm in ARMS
    ]
    result = analyze(plan(*groups), rows)
    assert len(result["comparisons"]) == 15
    assert result["method"]["supplementary_bonferroni_intervals"] == 30
    quality = result["comparisons"]["L6-L5"]["final_delivery"]
    assert quality["simultaneous_outer_interval_pp"][0] > 0
    signs = quality["exact_group_sign"]
    assert signs["tied_groups"] == 1
    assert signs["two_sided_p_value"] == 2 ** (1 - positive)
    assert result["focus"]["unique_focus"] == ("L6" if positive == 11 else None)
    if positive == 11:
        assert len(result["focus"]["supported_dominance"]) == 5
        assert result["focus"]["not_ruled_out"] == ["L6"]
    else:
        assert result["focus"]["supported_dominance"] == []
    rehearsal = analyze(plan(*groups, purpose="rehearsal"), rows)
    assert rehearsal["comparisons"] == result["comparisons"]
    assert rehearsal["focus"]["state"] == "rehearsal_only"
    assert rehearsal["focus"]["unique_focus"] is None


def test_one_family_does_not_support_group_intervals():
    result = analyze(plan("a", "a", "a", "a"), complete("L5"))
    assert result["primary"]["cluster_bootstrap_outer_ci95_pp"] is None
    assert result["primary"]["cluster_bootstrap_outer_empirical_percentiles_pp"] == [
        75,
        75,
    ]
    assert result["primary"]["precision_status"] == "single_observed_group"
    assert result["focus"]["unique_focus"] is None


@pytest.mark.parametrize(
    ("axis", "overrides", "empirical_key", "interval_key"),
    [
        (
            "final_delivery",
            {"equal_quality": True},
            "empirical_outer_percentiles_pp",
            "simultaneous_outer_interval_pp",
        ),
        (
            "terminal_time",
            {"equal_time": True},
            "empirical_percentiles_ms",
            "simultaneous_interval_ms",
        ),
    ],
)
def test_constant_axis_is_empirical_only_and_does_not_establish_dominance(
    axis, overrides, empirical_key, interval_key
):
    result = analyze(plan("a", "a", "b", "b"), complete("L5", **overrides))
    relevant = result["comparisons"]["L5-L4"][axis]
    assert relevant[empirical_key] == [0, 0]
    assert relevant[interval_key] is None
    assert relevant["precision_status"] == "constant_observed_group_effect"
    assert result["focus"]["supported_dominance"] == []


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([seat("q0", "L5", True)] * 2, "Duplicate or unregistered"),
        ([seat("q1", "L5", True)], "Duplicate or unregistered"),
        ([seat("q0", "L5", True, source_sha256="another")], "source differs"),
        ([seat("q0", "L5", 1)], "An endpoint must be"),
        ([seat("q0", "L5", True, generation=-1)], "must be finite"),
    ],
)
def test_reject_invalid_receipt_evidence(rows, expected):
    with pytest.raises(ValueError, match=expected):
        analyze(plan("a"), rows)


def test_presumed_development_outcomes_use_no_ranking_endpoint():
    with pytest.raises(ValueError, match="confirmation or rehearsal"):
        analyze(plan("a", purpose="development"), [])
