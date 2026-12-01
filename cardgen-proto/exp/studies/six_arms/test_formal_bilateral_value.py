"""Synthetic checks for native bilateral evidence and its published counts."""

from copy import deepcopy

import pytest
from six_arms import formal_bilateral_value as audit
from six_arms import formal_bilateral_value_observation as observation

SAMPLES = {"left": 76, "right": 82}
LEFT = observation.PATHS["左"]
RIGHT = observation.PATHS["右"]


def ear_node(label, path):
    return {
        "component": "Text",
        "content": f"{{{{ '{label}耳 ' + ${{{path}}} + '%' }}}}",
    }


def test_number_and_path_must_share_a_control_with_its_side_label():
    nodes = {"left": ear_node("左", LEFT), "right": ear_node("右", RIGHT)}
    texts = {"left": "左耳 76%", "right": "右耳 82%"}
    assert observation.classify(nodes, texts, SAMPLES) == audit.SUPPORTED

    nodes["left"] = {"component": "Text", "content": {"path": LEFT}}
    nodes["label"] = {"component": "Text", "content": "左耳电量"}
    texts.update(left="76%", label="左耳电量")
    assert observation.classify(nodes, texts, SAMPLES) == observation.INDETERMINATE


@pytest.mark.parametrize(
    ("paths", "visible", "verdict"),
    [
        ((RIGHT, LEFT), (82, 76), "confirmed_pair_swapped"),
        ((LEFT, RIGHT), (82, 76), observation.INDETERMINATE),
        ((RIGHT, LEFT), (76, 82), observation.INDETERMINATE),
    ],
)
def test_confirmed_swap_requires_opposite_source_and_value(paths, visible, verdict):
    nodes = {"left": ear_node("左", paths[0]), "right": ear_node("右", paths[1])}
    texts = {"left": f"左耳 {visible[0]}%", "right": f"右耳 {visible[1]}%"}
    assert observation.classify(nodes, texts, SAMPLES) == verdict


@pytest.mark.parametrize(
    ("visible", "verdict"),
    [
        ("左耳 76% | 右耳 82%", audit.SUPPORTED),
        ("左耳76%右耳82%", observation.INDETERMINATE),
        ("L 76% | R 82%", observation.INDETERMINATE),
    ],
)
def test_combined_control_needs_recognized_side_labels_and_delimiters(visible, verdict):
    content = f"{{{{ '左耳 ' + ${{{LEFT}}} + '% | 右耳 ' + ${{{RIGHT}}} + '%' }}}}"
    nodes = {"both": {"component": "Text", "content": content}}
    assert observation.classify(nodes, {"both": visible}, SAMPLES) == verdict


@pytest.mark.parametrize(
    ("query", "wants_bilateral"),
    [
        ("查看连接状态。请分别显示左右耳机电量。", True),
        ("不要展示左右耳机电量。", False),
        ("显示左右耳电量或者显示电池仓电量。", False),
        ("显示连接状态。" + observation.STATIC_BLOCK + "\n展示左右耳电量。", False),
    ],
)
def test_requires_affirmative_bilateral_request_in_the_user_sentence(
    query, wants_bilateral
):
    assert observation.explicit_request(query) is wants_bilateral


def paired_evidence(phase):
    tasks = ("both", "left-a", "left-b", "right", "neither")
    grid, states, verdicts = {}, {}, {}
    for task in tasks:
        for arm in audit.ARMS:
            key = task, arm, phase
            grid[key] = {"artifact_sha256": None, "provenance": {"capture": None}}
            states[key] = "unknown"
            verdicts[key] = "no_capture"

    def supported(task, arm, artifact, image, delivery="unknown"):
        key = task, arm, phase
        grid[key] = {
            "artifact_sha256": artifact,
            "provenance": {"capture": {"screenshot_sha256": image}},
        }
        verdicts[key] = audit.SUPPORTED
        states[key] = delivery

    supported("both", "L5", "a", "x")
    supported("both", "L6", "a", "x", "fail")
    supported("left-a", "L5", "a", "y")
    supported("left-b", "L5", "b", "x", "pass")
    supported("right", "L6", "b", "x")
    return tasks, grid, states, verdicts


def test_native_fact_support_preserves_complete_delivery_and_missing_frames():
    phase = "after_common_repair"
    tasks, grid, states, verdicts = paired_evidence(phase)
    original_states = states.copy()
    result = audit.summarize(tasks, phase, grid, states, verdicts)
    assert result["requests"] == 5
    assert result["by_arm"]["L5"] == {audit.SUPPORTED: 3, "no_capture": 2}
    assert result["by_arm"]["L6"] == {audit.SUPPORTED: 2, "no_capture": 3}
    assert result["distinct_supported_artifact_image_pairs"] == 3
    assert result["supported_complete_delivery_states"] == {
        "fail": 1,
        "pass": 1,
        "unknown": 3,
    }
    assert result["native_support_pair_L5_L6"] == {
        "both": 1,
        "L5_only": 2,
        "L6_only": 1,
        "neither_confirmed": 1,
    }
    assert states == original_states


def test_public_report_reconciles_support_and_rejects_swapped_pair_margins():
    report = {
        "scope": audit.SCOPE,
        "source_sha256": audit.EXPECTED,
        "checkpoints": {},
        "confirmed_negative_seats_across_checkpoints": 0,
        "distinct_negative_artifact_image_pairs": 0,
        "new_model_requests": 0,
        "new_human_reviews": 0,
        "new_device_runs": 0,
    }
    for phase in audit.PHASES:
        tasks, grid, states, verdicts = paired_evidence(phase)
        report["checkpoints"][phase] = audit.summarize(
            tasks, phase, grid, states, verdicts
        )

    assert audit.verify_public(report) == report
    wrong = deepcopy(report)
    pairs = wrong["checkpoints"]["after_common_repair"]["native_support_pair_L5_L6"]
    pairs["L5_only"], pairs["L6_only"] = pairs["L6_only"], pairs["L5_only"]
    with pytest.raises(ValueError, match="counts do not reconcile"):
        audit.verify_public(wrong)
