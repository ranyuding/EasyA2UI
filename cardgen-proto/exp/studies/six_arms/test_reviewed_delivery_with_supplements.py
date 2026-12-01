"""Check separate reviewed and supplemental delivery tracks with synthetic seats."""

from copy import deepcopy
from hashlib import sha256

import pytest
from six_arms import reviewed_delivery_with_supplements as review


def synthetic_digest(*parts):
    return sha256(":".join(parts).encode()).hexdigest()


@pytest.fixture
def cohort():
    tasks, phase = ("synthetic-one", "synthetic-two"), "after_common_repair"
    grid, primary, direct = {}, {}, {}
    for case in tasks:
        for arm in review.ARMS:
            key = case, arm, phase
            subject = {
                "input_sha256": synthetic_digest("input", case),
                "artifact_sha256": synthetic_digest("native", *key),
            }
            grid[key] = {
                **subject,
                "provenance": {
                    "capture": {
                        "screenshot_sha256": synthetic_digest("screenshot", *key)
                    }
                },
            }
            primary[key] = {**subject, "primary": {"status": "unknown"}}
            direct[key] = "unknown"

    one, two = tasks
    primary[one, "L4", phase]["primary"]["status"] = "pass"
    primary[two, "L4", phase]["primary"]["status"] = "fail"
    primary[two, "L5", phase]["primary"]["status"] = "pass"
    primary[two, "L6", phase]["primary"]["status"] = "fail"
    direct[one, "L5", phase] = "fail"
    direct[two, "L4", phase] = "fail"
    return tasks, phase, grid, primary, direct


def test_verified_direct_failure_changes_only_unknown_and_preserves_pair_denominators(
    cohort,
):
    tasks, phase, grid, primary, direct = cohort
    original = deepcopy(cohort)
    result, private = review.join_cohort(*cohort)
    assert (tasks, phase, grid, primary, direct) == original
    assert private == []
    assert result["status"] == "reconciled"
    assert result["additional_failures"] == result["already_failed"] == 1
    assert result["conflicting_complete_passes"] == 0
    delivery = result["delivery"]
    assert delivery["total"] == {"pass": 2, "fail": 3, "unknown": 7}
    assert len(delivery["arms"]) == 6
    assert all(sum(arm.values()) == len(tasks) for arm in delivery["arms"].values())
    assert delivery["arms"]["L5"] == {"pass": 1, "fail": 1, "unknown": 0}
    assert delivery["paired_bounds"] == {"L5-L4": [0, 0], "L5-L6": [0, 1]}


def test_conflicting_complete_pass_holds_results_and_keeps_subject_only_in_private_audit(
    cohort,
):
    tasks, phase, grid, primary, direct = cohort
    key = tasks[0], "L5", phase
    primary[key]["primary"] = {"status": "pass", "evidence": "synthetic-reviewed-vote"}
    result, private = review.join_cohort(tasks, phase, grid, primary, direct)
    assert result == {
        "additional_failures": 0,
        "already_failed": 1,
        "conflicting_complete_passes": 1,
        "status": "held_for_adjudication",
        "delivery": None,
    }
    assert private == [
        {
            "task_id": key[0],
            "arm": key[1],
            "checkpoint": phase,
            "input_sha256": grid[key]["input_sha256"],
            "artifact_sha256": grid[key]["artifact_sha256"],
            "screenshot_sha256": grid[key]["provenance"]["capture"][
                "screenshot_sha256"
            ],
            "preregistered_reviewed_decision": primary[key]["primary"],
            "direct_evidence_sha256": review.DATE_SHA,
        }
    ]


@pytest.mark.parametrize("field", ["input_sha256", "artifact_sha256"])
def test_join_refuses_to_merge_different_inputs_or_artifacts(cohort, field):
    tasks, phase, grid, primary, direct = cohort
    primary[tasks[0], "L4", phase][field] = synthetic_digest("unexpected", field)
    with pytest.raises(ValueError, match="different inputs or artifacts"):
        review.join_cohort(tasks, phase, grid, primary, direct)
