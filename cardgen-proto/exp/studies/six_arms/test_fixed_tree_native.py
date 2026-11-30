from collections import defaultdict

from six_arms.fixed_tree_native import METRICS, digest, summarize, verified_or_unknown


def test_matching_artifact_is_not_reused_across_tasks_or_counted_twice():
    def observation(arm, proof):
        return {
            "arm": arm,
            "checkpoint": "after_common_repair",
            "provenance": {"capture": {"proof_ref": proof}},
        }

    def row(task):
        return {
            "task": task,
            "model": {"final": b"model", "final_technical": "pass"},
            "program": {"final": b"program", "final_technical": "pass"},
        }

    index = defaultdict(list)
    for task in ("a", "b"):
        index[task, digest(b"model")].append(observation("L4", "model_" + task))
    index["a", digest(b"program")] = [
        observation("L5", "p1"),
        observation("L5", "p1"),
        observation("L6", "p2"),
    ]
    cache = {
        key: dict.fromkeys(METRICS, True) for key in ("model_a", "model_b", "p1", "p2")
    }
    cache["p2"]["boxes_inside"] = False
    audits = {key: {"leaves": [{"state": "match"}]} for key in cache}
    report = summarize([row("a"), row("b")], "final", None, None, audits, index, cache)
    assert report["coverage"]["both_artifacts"] == 2
    assert (
        report["coverage"]["both_image_and_tree"]
        == report["coverage"]["program_with_multiple_receipts"]
        == 1
    )
    assert report["receipt_disagreements"]["program_boxes_inside"] == 1
    assert report["paired_checks"]["boxes_inside"]["unresolved"] == 1
    assert report["paired_checks"]["complete_controls"]["both"] == 1


def test_incomplete_boxes_without_a_witness_stay_unresolved():
    assert verified_or_unknown(False, False) is None
    assert verified_or_unknown(True, False) is False
    assert verified_or_unknown(False, True) is True
