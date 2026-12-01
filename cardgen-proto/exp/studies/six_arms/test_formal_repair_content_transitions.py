from dataclasses import dataclass

import pytest
from six_arms import formal_repair_content_transitions as study


@dataclass
class Seat:
    task: str
    arm: str
    repaired: bool
    coverage: str
    fidelity: str

    def rows(self):
        first = f"{self.task}-first"
        final = f"{self.task}-repaired" if self.repaired else first
        before = [{"code": "glyph_width"}]
        receipt = {
            "task": self.task,
            "arm": self.arm,
            "family": self.task,
            "first_sha256": first,
            "final_sha256": final,
            "execution_status": "accepted" if self.repaired else "geometry_unresolved",
            "exit_status": "repaired" if self.repaired else "unresolved",
            "before": before,
            "after": [] if self.repaired else before,
            "committed": self.repaired,
        }
        scores, artifacts = [], {}
        for phase, sha in ((study.FIRST, first), (study.FINAL, final)):
            tech = "pass" if self.repaired and phase == study.FINAL else "fail"
            scores.append(
                {
                    **dict.fromkeys(study.SCORE_FIELDS),
                    "task": self.task,
                    "arm": self.arm,
                    "family": self.task,
                    "phase": phase,
                    "technical": tech,
                    "joint": study.content.rq2.joint(
                        tech, self.coverage, self.fidelity
                    ),
                    "coverage": self.coverage,
                    "fidelity": self.fidelity,
                }
            )
            artifacts[self.task, self.arm, phase] = sha
        return receipt, scores, artifacts


def test_separates_technical_rescue_from_content_quality():
    fixtures = [
        Seat("one", "L1", True, "at_least_80", "all_sourced"),
        Seat("two", "L1", True, "below_80", "some_unsourced"),
        Seat("three", "L2", True, "at_least_80", "empty_data"),
        Seat("four", "L2", False, "unassessed", "some_unsourced"),
    ]
    receipts, scores, artifacts = [], [], {}
    for seat in fixtures:
        receipt, rows, hashes = seat.rows()
        receipts.append(receipt)
        scores.extend(rows)
        artifacts.update(hashes)
    counts = study.aggregate(receipts, scores, artifacts)
    rescue = study.distribution(counts, "technical_rescues", ("L1", "L2"))
    assert rescue["seats"] == 3
    assert rescue["post_repair_content_outcomes"] == {
        "below_coverage_only": 0,
        "unsourced_number_only": 0,
        "both_detected_failures": 1,
        "both_pass": 1,
        "unresolved_no_detected_failure": 1,
    }
    overlap = study.distribution(
        counts, "terminal_reference_geometry_failure", ("L1", "L2")
    )
    assert (
        overlap["seats"]
        == overlap["by_geometry_issue_class"]["text_only"]["unsourced_number_only"]
        == 1
    )


def test_refuses_mismatched_checkpoint_receipt():
    receipt, scores, artifacts = Seat(
        "one", "L1", True, "below_80", "all_sourced"
    ).rows()
    artifacts[("one", "L1", study.FINAL)] = "unrelated"
    with pytest.raises(ValueError, match="Mismatched artifact"):
        study.aggregate([receipt], scores, artifacts)


def test_detects_changed_content_on_geometry_only_repair():
    receipt, scores, artifacts = Seat(
        "one", "L1", True, "below_80", "all_sourced"
    ).rows()
    scores[-1]["covered"] = 1
    with pytest.raises(ValueError, match="content change"):
        study.aggregate([receipt], scores, artifacts)
