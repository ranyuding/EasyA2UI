"""Recheck the post-hoc native witness. Run with -m from exp/studies."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import dev8_capacity_bounds as base
from . import dev8_native_frames as native


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_frame(vault):
    folder = vault / "dev8_capacity_witness_20261130"
    reg = json.loads(
        base.verified(
            folder / "registration.private.json",
            "155af474f269793b469a19475496a76ba4f0377b8a6257bd72828964abe28113",
        )
    )
    shared_reg = json.loads(
        base.verified(
            vault / "dev8_common_geometry_20261130/registration-v2.private.json",
            base.REGISTRATION,
        )
    )
    official = json.loads(
        base.verified(
            vault
            / "six_arm_formal219_preparation_20261127/native_live/assignment.json",
            native.HOST_PLAN,
        )
    )
    require(
        reg["host"] == official["host"]
        and reg["official_assignment_sha256"] == native.HOST_PLAN
        and reg["capture_helper_sha256"] == official["capture_helper_sha256"],
        "Different host or capture tool",
    )
    (item,) = reg["cases"]
    result = json.loads(
        base.verified(folder / "result.private.json", item["seat_sha256"])
    )
    require(
        result["case"] in shared_reg["cases"]
        and result["case"] == reg["semantic_assignment"]
        and result["case"]["task_id"] == item["task"]
        and item["arms"] == ["posthoc_exact_width"],
        "Different case",
    )
    require(
        result["passed"]
        and result["fidelity"]["status"] == "matched"
        and result["endpoint"]["first_native"]["sha256"]
        == result["endpoint"]["final_native"]["sha256"]
        and result["endpoint"]["status"] == "accepted"
        and result["native_jsonl_sha256"] == item["input_sha256"],
        "Original downstream endpoint result differs",
    )
    artifact = base.verified(folder / "native.jsonl", item["input_sha256"])
    shared = vault / "dev_generalization_7p0_20261130/cases" / item["task"] / "shared"
    content = json.loads(base.verified(shared / "content.json", item["content_sha256"]))
    base.verified(shared / "selected_source.json", item["selected_source_sha256"])
    for prior, digest in reg["previous_registrations"].items():
        old = json.loads(
            base.verified(vault / prior / "registration.private.json", digest)
        )
        require(
            all(
                (c["task"], c["input_sha256"]) != (item["task"], item["input_sha256"])
                for c in old["cases"]
            ),
            "Repeated existing frame",
        )
    transcription = json.loads(
        base.verified(
            folder / "transcription.private.json",
            "d2421559c40d9c69f7b0396865bda16f9c09e93e5bc98efe688012a3a9d820d8",
        )
    )
    first = native.inspect(
        folder / "card-1/receipt.json",
        "d1f14f5133441999d24cfd24fef26351313f29df1393d8460200377c3baf0c9b",
        reg["host"],
        item,
        content,
        transcription,
    )
    msgs = [json.loads(line) for line in artifact.splitlines()]
    components = msgs[1]["updateComponents"]["components"]
    buttons = [c for c in components if c["component"] == "Button"]
    require(
        Counter(c["label"] for c in buttons)
        == Counter(a["label"] for a in content["actions"])
        and all(c["onClick"] for c in buttons),
        "Action label or handler missing",
    )
    reads = Counter(map(native.text_key, transcription["read_lines"]))
    actions = Counter(map(native.text_key, transcription["read_action_labels"]))
    wanted_text = Counter(
        map(native.text_key, native.expected_lines({**content, "actions": []}))
    )
    require(
        sum(actions.values()) == len(buttons) and reads == actions + wanted_text,
        "Incomplete text transcription",
    )
    require(
        first["tree_text_complete"]
        and first["inside_no_overlap"]
        and not first["frozen_text_visible"]
        and first["observed_ellipsis"]
        and all("…" in s or "..." in s for s in actions),
        "Unexpected frame result",
    )
    return {
        "scope": "One post-hoc development witness; externally supplied widths; no model calls or independent ratings.",
        "fixed_content_cases": 1,
        "standard_font_witness_used_vp": result["witness_used_height_vp"],
        "ordinary_reference_allocator_pass": 0,
        "explicit_width_common_exit_pass": 1,
        "same_first_and_final": 1,
        "unique_new_native_frames": 1,
        "ready_with_warnings": int(first["warning"]),
        "original_host_clicks": 0,
        "width_vp": item["vp"][0],
        "height_vp": item["vp"][1],
        "all_leaf_boxes_inside_without_overlap": int(first["inside_no_overlap"]),
        "all_control_tree_text_complete": int(first["tree_text_complete"]),
        "complete_text_nodes_visible_in_screenshot": sum(wanted_text.values()),
        "total_action_labels": len(buttons),
        "ellipsis_action_labels_in_screenshot": sum(actions.values()),
        "recognizably_distinct_action_labels_in_screenshot": len(actions) > 1,
        "all_frozen_text_visible": int(first["frozen_text_visible"]),
        "reading_basis": "Assistant read the native PNG. Tree and bindings retain both full actions. Destination navigation not exercised.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base.save_once(args.out, check_frame(args.vault))


if __name__ == "__main__":
    main()
