from six_arms import formal_visual_review_units as study


def test_exact_cases_share_absolute_visual_work_only_when_identity_matches():
    first = ("a", "L5", "raw_first")
    final = ("a", "L5", "after_common_repair")
    other = ("a", "L6", "after_common_repair")
    another_case = ("b", "L6", "after_common_repair")
    no_frame = ("c", "L6", "after_common_repair")
    identities = {
        first: ("a", "input", "a2ui", "png"),
        final: ("a", "input", "a2ui", "png"),
        other: ("a", "input", "a2ui", "png"),
        another_case: ("b", "input", "a2ui", "png"),
        no_frame: None,
    }
    states = dict.fromkeys(identities, "unknown") | {first: "fail"}
    report = study.summarize(list(identities), identities, states)
    all_visual = report["all_visual_quality"]
    assert all_visual["captured_positions"] == 4
    assert all_visual["unique_case_arm_artifact_and_image"] == 3
    assert all_visual["unique_case_artifact_and_image"] == 2
    assert all_visual["cross_checkpoint_reuse_positions"] == 1
    assert all_visual["additional_cross_arm_reuse_positions"] == 1
    unknown = report["only_unresolved_complete_delivery"]
    assert unknown["cross_checkpoint_reuse_positions"] == 0
    assert unknown["positions_without_capture"] == 1
