"""Reuse the exact developer artifacts for the five visually distinct browser pairs."""

import argparse
import hashlib
import json
import os
import runpy
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from .dev92_visual_native import HELPER_SHA256, SIZES, _frame
from .dev92_visual_pairs import checked, load_pairs, pixel_delta, read
from .packing_projection.dev8_capacity_bounds import save_once, verified

PAIR_INDEX = "f2f7fa5cf159645fb82fd92c22f98983f0573cb4cf2f2a4d107a3af29d0d286e"
FIRST_FRAME_HELPER = "72d3f785ee60bf449139e30efe15c42e70f2b62629c807d79c42e77777ddfc07"
PRIOR_PROBE = "202db154a924df54f20098c8cd2df7c998124b78a4561e7f31416315f032c287"
HOST_PLAN = "b590ea99bc6c27578624c5ec96569435c45bf6d161f685cbbb6934d479d4fb05"


def run(vault, visual, *, capture):
    rows, cards = load_pairs(vault)
    expected = {r["task_id"]: r for r in rows}
    chosen = [
        r
        for r in checked(visual / "pairs.private.json", PAIR_INDEX)
        if r["different_pixels"]
    ]
    if len(chosen) != 5 or any(r["historical_native_captured"] for r in chosen):
        raise ValueError("New device run must reuse the five still-unobserved pairs")
    directory = visual / "native_followup"
    directory.mkdir(exist_ok=True)
    files = directory / "inputs"
    files.mkdir(exist_ok=True)
    helper = vault / "dev8_commercial_native_20261130/collect.py"
    verified(helper, FIRST_FRAME_HELPER)
    verified(vault / "layout_4arm_dev10_20261130/visual/collect.py", PRIOR_PROBE)
    probe = runpy.run_path(str(helper))
    cap, prior = probe["cap"], probe["prior"]
    verified(Path(cap.__file__), HELPER_SHA256)
    host = checked(probe["FORMAL"], HOST_PLAN)["host"]
    os.environ["GENUI_ROOT"] = str(prior["GENUI"])
    device = cap.Device(
        SimpleNamespace(
            hdc="hdc", **{k: host[k] for k in ("serial", "bundle", "window_name")}
        )
    )
    order = []
    for i, p in enumerate(chosen):
        task = p["task_id"]
        if any(p[k] != v for k, v in expected[task].items()):
            raise ValueError("Study pair differs from exact selector artifact")
        content = (
            vault
            / "layout_4arm_dev92_20261201/runner/output/cases"
            / task
            / "shared/content.json"
        )
        verified(content, p["content_sha256"])
        for arm, side in (("L5c", "left"), ("L6", "right"))[
            :: (1 if i % 2 == 0 else -1)
        ]:
            key = p[f"{side}_key"]
            source = files / f"{key.replace(':', '_')}.jsonl"
            raw = cards[key]["a2ui"]
            if not source.exists():
                with source.open("xb") as stream:
                    stream.write(raw)
            if source.read_bytes() != raw:
                raise ValueError("The reused A2UI was modified")
            order.append(
                {
                    "task": task,
                    "arm": arm,
                    "vp": list(SIZES[p["size"]]),
                    "source": str(source),
                    "content": str(content),
                    "content_sha256": p["content_sha256"],
                    "input_sha256": p[f"{side}_sha256"],
                    "browser_different_pixels": p["different_pixels"],
                }
            )
    order.append({**order[0], "arm": "repeat_control"})
    save_once(
        directory / "registration.private.json",
        {
            "browser_pair_index_sha256": PAIR_INDEX,
            "host_assignment_sha256": HOST_PLAN,
            "capture_helper_sha256": HELPER_SHA256,
            "host": host,
            "ordered_frames": order,
        },
    )
    lock = Path(tempfile.gettempdir()) / (
        "fixed-layout-device-" + hashlib.sha256(device.serial.encode()).hexdigest()
    )
    lock.mkdir(exist_ok=True)
    shots, geometry, hist, readable_warning_frames = {}, [], Counter(), Counter()
    with cap.single_writer(directory), cap.single_writer(lock):
        if capture and (device.info() != host or not prior["focused"](device)):
            raise ValueError("Registered test host is unavailable")
        for i, row in enumerate(order, 1):
            attempt = directory / f"frame-{i:02d}"
            proof = attempt / "receipt.json"
            if not proof.is_file():
                if not capture or attempt.exists():
                    raise ValueError(
                        "Native capture missing or interrupted; keep its evidence"
                    )
                prior["focused"](device)
                attempt.mkdir()
                receipt = {
                    **row,
                    "host": host,
                    "capture_helper_sha256": HELPER_SHA256,
                    "clicks": 0,
                }
                try:
                    cap.capture(
                        device, Path(row["source"]), row["vp"], attempt, receipt
                    )
                    if (
                        receipt.get("tree_error")
                        or device.focused() != receipt["foreground"]
                    ):
                        raise ValueError("Foreground or native tree changed")
                    receipt["tree_sha256"] = prior["sha"](
                        attempt / "native-layout.json"
                    )
                    save_once(proof, receipt)
                except Exception as exc:
                    save_once(
                        attempt / "interrupted.private.json",
                        {"class": type(exc).__name__, "receipt": receipt},
                    )
                    raise
            receipt = read(proof)
            audit = probe["verify"](receipt, attempt, row, host)
            crop, rgb = _frame(attempt, receipt)
            shots[row["task"], row["arm"]] = (crop, rgb, receipt["run_id"])
            hist[receipt["terminal"]["state"]] += 1
            warning = " ".join(receipt["terminal"]["warnings"])
            readable_warning_frames["align_items_start_reset"] += (
                "styles.alignItems has invalid value 'start'" in warning
            )
            readable_warning_frames["invalid_expression_reference"] += (
                "content contains an invalid expression reference" in warning
            )
            geometry.append(
                {"task": row["task"], "arm": row["arm"], "index": i, "audit": audit}
            )
            print(f"Verified test-device frame {i}/{len(order)}", flush=True)
        if capture and device.info() != host:
            raise ValueError("Device identity changed during follow-up")
    identical = 0
    paired = []
    for p in chosen:
        task = p["task_id"]
        a, b = (shots[task, arm] for arm in ("L5c", "L6"))
        if a[0] != b[0] or a[2] == b[2]:
            raise ValueError(
                "Native first frames lack independent matched capture extents"
            )
        change = pixel_delta(a[1], b[1])
        identical += change == 0
        paired.append(
            {
                "task": task,
                "size": p["size"],
                "different_pixels": change,
                "total_pixels": len(a[1]) // 3,
            }
        )
    control = (
        shots[order[0]["task"], order[0]["arm"]],
        shots[order[0]["task"], "repeat_control"],
    )
    if control[0][0] != control[1][0] or control[0][2] == control[1][2]:
        raise ValueError(
            "The same-artifact repeat lacks matching geometry or independent frames"
        )
    repeat_difference = pixel_delta(control[0][1], control[1][1])
    save_once(directory / "audits.private.json", geometry)
    save_once(directory / "pairs.private.json", paired)
    result = {
        "scope": "Post-hoc audit of five first-frame pairs that differ in the offline browser; archived exact native inputs, no interaction performed",
        "paired_cases": len(paired),
        "first_frames": len(order) - 1,
        "repeated_control_frames": 1,
        "distinct_rgb_pairs": len(paired) - identical,
        "identical_rgb_pairs": identical,
        "same_artifact_control_difference_pixels": repeat_difference,
        "terminal_states_including_control": dict(hist),
        "same_capture_window_for_each_pair": True,
        "model_calls": 0,
        "action_clicks": 0,
        "all_visible_boxes_inside_no_overlap_by_arm": {
            a: sum(
                r["audit"]["geometry_state"] == "all_visible_boxes_inside_no_overlap"
                for r in geometry
                if r["arm"] == a
            )
            for a in ("L5c", "L6")
        },
        "device": {k: host[k] for k in ("rom", "bundle", "window_name")},
        "browser_pair_index_sha256": PAIR_INDEX,
        "native_registration_sha256": prior["sha"](
            directory / "registration.private.json"
        ),
        "receipt_sha256": [r["audit"]["receipt_sha256"] for r in geometry],
    }
    save_once(directory / "summary.public.json", result)
    save_once(
        directory / "tree_summary.public.json",
        {
            "readable_warning_prefixes_by_frame_including_control": dict(
                readable_warning_frames
            ),
            "warning_scope": "The short host warning text can truncate additional details",
            "native_tree_text_states_by_arm": {
                a: dict(
                    Counter(
                        {
                            k: sum(
                                r["audit"]["text_states"].get(k, 0)
                                for r in geometry
                                if r["arm"] == a
                            )
                            for k in {
                                k
                                for r in geometry
                                if r["arm"] == a
                                for k in r["audit"]["text_states"]
                            }
                        }
                    )
                )
                for a in ("L5c", "L6")
            },
        },
    )
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--visual", required=True, type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    vault, visual = args.vault.resolve(), args.visual.resolve()
    if visual.parent != vault:
        parser.error("The study evidence must be in the private vault")
    run(vault, visual, capture=args.capture)
