import pytest
from six_arms import t08_paired_repair_mechanism as study


def test_unresolved_clean_candidate_with_protected_movement_stays_unresolved():
    issues = [{"code": "text_height"}]
    attempts = [
        {
            "round": n,
            "accepted": False,
            "actions": [{"field": "height"}],
            "candidate_violations": [],
            "moved_previously_valid_boxes": ["protected"],
            "protected_semantics_equal": True,
        }
        for n in (1, 2)
    ]
    row = {
        "provider_completed": True,
        "evaluation": {
            "status": "geometry_unresolved",
            "first_native": {"sha256": "original"},
            "final_native": {"sha256": "original"},
            "exit": {
                "status": "unresolved",
                "before": issues,
                "after": issues,
                "maximum_rounds": 2,
                "rounds": attempts,
            },
        },
    }
    inspected = study.inspect(row)
    assert inspected["end"] == "geometry_unresolved"
    assert inspected["initial_geometry"] == "text_only"
    assert inspected["has_clean_candidate_blocked_by_box_guard"]

    row["evaluation"]["final_native"]["sha256"] = "not_original"
    with pytest.raises(ValueError, match="did not retain"):
        study.inspect(row)


def test_known_format_rejection_and_unobserved_seat_stay_separate():
    rejected = {
        "task": "same",
        "arm": "controlled_text",
        "provider_completed": True,
        "format": {"format_decoded": False},
        "evaluation": {"exit": {"status": "not_reached"}},
    }
    result = study.diagnose([{"task": "same"}], [rejected])
    assert result["paired_terminal_classes"] == [
        {"direct": "unexecuted", "controlled_text": "format_rejected", "pairs": 1}
    ]
    assert result["technical_pair_counts"]["unknown_side"] == 1
    assert result["both_reference_geometry_measurable"]["pairs"] == 0
