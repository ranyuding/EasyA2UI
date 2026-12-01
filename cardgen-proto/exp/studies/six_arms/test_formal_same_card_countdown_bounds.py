from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import formal_same_card_countdown_bounds

    return formal_same_card_countdown_bounds


def test_apply_affects_only_six_matching_unknown_seats(study, monkeypatch, tmp_path):
    phase = "raw_first"
    task = "affected"
    input_record = {
        "request_sha256": "packed",
        "original_sha256": "raw",
        "registry_sha256": "registry",
    }
    witness = {"case": input_record, "only_days": True}
    grid = {
        (task, arm, phase): {
            "task_id": task,
            "arm": arm,
            "checkpoint": phase,
            "artifact_sha256": f"artifact-{arm}",
            "provenance": {
                "packaged_request_sha256": "packed",
                "raw_request_sha256": "raw",
                "registry_sha256": "registry",
                "capture": {
                    "screenshot_sha256": f"image-{arm}",
                    "proof_sha256": f"proof-{arm}",
                },
            },
        }
        for arm in study.countdown.entries.ARMS
    }
    observed = []

    def omit(_, row, __):
        arm = row["arm"]
        observed.append(arm)
        return "no_time_value", (f"artifact-{arm}", f"image-{arm}", f"proof-{arm}")

    monkeypatch.setattr(study.countdown, "observe", omit)
    unrelated = ("unaffected", "L5", phase)
    original = dict.fromkeys([*grid, unrelated], "unknown")
    result = study.checked_transition(
        tmp_path, grid, original, phase, task, witness, {}
    )
    assert observed == list(study.countdown.entries.ARMS)
    assert result == {**dict.fromkeys(grid, "fail"), unrelated: "unknown"}
    assert set(original.values()) == {"unknown"}
    with pytest.raises(ValueError, match="collides with resolved evidence"):
        study.checked_transition(tmp_path, grid, result, phase, task, witness, {})

    grid[task, "L1", phase]["checkpoint"] = "after_common_repair"
    with pytest.raises(ValueError, match="not linked"):
        study.checked_transition(tmp_path, grid, original, phase, task, witness, {})


def test_anonymous_join_preserves_matching_pairs_and_drops_only_one_unknown_pair(study):
    bins = [
        {
            "states": ["unknown", "unknown"],
            "captures": [True, True],
            "matching_card": same,
            "tasks": n,
        }
        for same, n in ((False, 2), (True, 1))
    ]
    result = study.same.summarize(study.move_one_pair(bins, [True, True], False))
    assert result["matching_cards"] == 1
    assert result["unrestricted_net_bounds"] == [-2, 2]
    assert result["net_bounds_if_equal"] == [-1, 1]
    assert result["unknown_delivery_visual_units"] == 3
    with pytest.raises(ValueError, match="No captured unresolved pair"):
        study.move_one_pair(bins, [True, False], False)
