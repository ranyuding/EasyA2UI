from six_arms.formal_same_tree_pixels import contrast


def test_both_emitted_pair_is_separate_from_observed_passes_on_all_tasks():
    roster = {
        t: {"family": t if t != "c" else "b", "raw_request_sha256": t * 64}
        for t in ("a", "b", "c")
    }
    stage = "after_common_repair"
    rows = {
        (t, arm, stage): outcome
        for t, model, program in (
            ("a", "confirmed_clip", "clean"),
            ("b", "clean", "no_artifact"),
            ("c", "pixel_unassessed", "clean"),
        )
        for arm, outcome in (("model", model), ("program", program))
    }
    result = contrast(tuple(roster), roster, rows, stage)
    assert result["assigned"] == 3
    assert result["family_count"] == 2
    assert result["paired_obtained_clean"]["right_only"] == 2
    assert result["obtained_clean_difference"] == 1 / 3
    assert result["both_emitted"] == 2
    assert result["both_emitted_pixel_pairs"] == {
        "confirmed_clip/clean": 1,
        "pixel_unassessed/clean": 1,
    }
