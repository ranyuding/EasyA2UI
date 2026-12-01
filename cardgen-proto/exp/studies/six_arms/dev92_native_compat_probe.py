"""Native single-factor compatibility audit of previously captured developer cards."""

import argparse
import hashlib
import json
import os
import re
import runpy
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import FunctionType, SimpleNamespace

from .dev92_visual_native import HELPER_SHA256, _frame
from .dev92_visual_native_followup import FIRST_FRAME_HELPER, HOST_PLAN, PRIOR_PROBE
from .dev92_visual_pairs import checked, pixel_delta, read
from .fixed_tree_native_supplement import first_warning
from .native_compatibility import normalize
from .packing_projection.dev8_capacity_bounds import save_once, verified

NATIVE_BASELINE = "776ab7bac7ef4e9c1235c74cb03a51d4b931c5d1ab6dac5943b4fe9f3051c505"
CONDITIONS = {
    "row_intended": {"row_alignment": "intent"},
    "row_explicit_default": {"row_alignment": "host_default"},
    "dot_binding": {"dot_bindings": True},
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def baseline_rows(visual):
    native = visual / "native_followup"
    reg = checked(native / "registration.private.json", NATIVE_BASELINE)
    evidence = read(native / "summary.public.json")
    baseline = []
    for index, (entry, seal) in enumerate(
        zip(reg["ordered_frames"], evidence["receipt_sha256"], strict=True), 1
    ):
        folder = native / f"frame-{index:02d}"
        receipt = checked(folder / "receipt.json", seal)
        raw = verified(folder / "received-input.jsonl", entry["input_sha256"])
        if (
            receipt["input_sha256"] != entry["input_sha256"]
            or receipt["host"] != reg["host"]
        ):
            raise ValueError("Captured baseline artifact changed")
        if entry["arm"] != "repeat_control":
            baseline.append((entry, receipt, seal, folder, raw))
    if len(baseline) != 10:
        raise ValueError("Expected the prior five matched pairs")
    return reg["host"], baseline


def ordered_conditions(baseline, sources, *, combined=False):
    selected_dot = set()
    chosen_default = False
    conditions = (
        {"combined": {"row_alignment": "intent", "dot_bindings": True}}
        if combined
        else CONDITIONS
    )
    for i, (item, receipt, seal, folder, raw) in enumerate(baseline, 1):
        graph = json.loads(raw.splitlines()[1])["updateComponents"]["components"]
        alias = any(
            n["component"] == "Row" and n.get("styles", {}).get("alignItems") == "start"
            for n in graph
        )
        has_array = any(
            re.search(r"/(?:0|[1-9][0-9]*)(?:/|\})", n["content"])
            for n in graph
            if n["component"] == "Text"
            and isinstance(n.get("content"), str)
            and "${" in n["content"]
        )
        for name, options in conditions.items():
            updated, changes = normalize(raw, **options)
            if not changes:
                continue
            if name == "row_explicit_default":
                if chosen_default:
                    continue
                chosen_default = True
            if name == "dot_binding":
                # One probe with the other visible warning and one without it.
                if alias in selected_dot:
                    continue
                selected_dot.add(alias)
            out = sources / f"{i:02d}-{name}.jsonl"
            if out.exists():
                if out.read_bytes() != updated:
                    raise ValueError("Normalized bytes changed since registration")
            else:
                with out.open("xb") as stream:
                    stream.write(updated)
            yield {
                **item,
                "source": str(out),
                "baseline_source": str(folder / "received-input.jsonl"),
                "baseline_input_sha256": receipt["input_sha256"],
                "input_sha256": digest(updated),
                "baseline_receipt_sha256": seal,
                "baseline_capture": str(folder),
                "condition": name,
                "changed_properties": changes,
                "baseline_sample_contains_indexed_binding": has_array,
            }


def leaf_geometry(audit):
    return {c["id"]: c["bounds"] for c in audit["reported_controls"]}


def warning_count(receipt):
    label, numeric = first_warning(receipt["terminal"])
    return label, 0 if label == "none" else numeric


def native_identity(row):
    return row["task"], row["arm"], row["baseline_receipt_sha256"], row["input_sha256"]


def read_reusable(visual):
    prior = visual / "native_compatibility"
    registration = read(prior / "registration.private.json")
    evidence = read(prior / "comparison.public.json")
    if (
        registration["parent"] != NATIVE_BASELINE
        or evidence["parent_registration_sha256"] != NATIVE_BASELINE
    ):
        raise ValueError("Single-factor evidence belongs to a different baseline")
    return {
        native_identity(row): (prior / f"frame-{i:02d}", sha, row)
        for i, (row, sha) in enumerate(
            zip(registration["entries"], evidence["receipt_sha256"], strict=True), 1
        )
    }


def run(vault, visual, *, capture, combined=False):
    host, baseline = baseline_rows(visual)
    helper = vault / "dev8_commercial_native_20261130/collect.py"
    verified(helper, FIRST_FRAME_HELPER)
    verified(vault / "layout_4arm_dev10_20261130/visual/collect.py", PRIOR_PROBE)
    probe = runpy.run_path(str(helper))
    cap, prior = probe["cap"], probe["prior"]
    verified(Path(cap.__file__), HELPER_SHA256)
    if checked(probe["FORMAL"], HOST_PLAN)["host"] != host:
        raise ValueError("New probe requires the same device and host")
    os.environ["GENUI_ROOT"] = str(prior["GENUI"])
    device = cap.Device(
        SimpleNamespace(
            hdc="hdc", **{k: host[k] for k in ("serial", "bundle", "window_name")}
        )
    )
    output = visual / (
        "native_compatibility_combined" if combined else "native_compatibility"
    )
    output.mkdir(exist_ok=True)
    sources = output / "inputs"
    sources.mkdir(exist_ok=True)
    entries = list(ordered_conditions(baseline, sources, combined=combined))
    expected = (
        {"combined": 10}
        if combined
        else {
            "row_intended": 8,
            "row_explicit_default": 1,
            "dot_binding": 2,
        }
    )
    if Counter(e["condition"] for e in entries) != expected:
        raise ValueError("Unexpected DEV92 intervention coverage")
    reuse = read_reusable(visual) if combined else {}
    save_once(
        output / "registration.private.json",
        {
            "parent": NATIVE_BASELINE,
            "host": host,
            "capture_helper_sha256": HELPER_SHA256,
            "entries": entries,
            "scope": "No new model requests; isolated alignment and expression transformations",
        },
    )

    def check_against_baseline(receipt, folder, entry):
        # The new wire bytes are checked by the exact host readback. Compare the
        # received control values with the independently checked original semantics.
        def original_audit(proof, record, source, content):
            return prior["render_audit"](
                proof, record, Path(entry["baseline_source"]), content
            )

        verify_fn = probe["verify"]
        check = FunctionType(
            verify_fn.__code__,
            {
                **verify_fn.__globals__,
                "prior": {**prior, "render_audit": original_audit},
            },
        )
        return check(receipt, folder, entry, host)

    rows, completed_frames = [], defaultdict(dict)
    reused = 0
    lock = Path(tempfile.gettempdir()) / (
        "fixed-layout-device-" + digest(device.serial.encode())
    )
    lock.mkdir(exist_ok=True)
    with cap.single_writer(output), cap.single_writer(lock):
        if capture and (device.info() != host or not prior["focused"](device)):
            raise ValueError("Registered device is not ready")
        for i, entry in enumerate(entries, 1):
            folder = output / f"frame-{i:02d}"
            proof = folder / "receipt.json"
            verify_entry, seal = entry, None
            if native_identity(entry) in reuse:
                if folder.exists():
                    raise ValueError("A byte-identical normalized case was rerendered")
                folder, seal, verify_entry = reuse[native_identity(entry)]
                proof = folder / "receipt.json"
                reused += 1
            elif not proof.exists():
                if not capture or folder.exists():
                    raise ValueError("Missing capture or prior interrupted attempt")
                prior["focused"](device)
                folder.mkdir()
                receipt = {
                    **entry,
                    "host": host,
                    "clicks": 0,
                    "capture_helper_sha256": HELPER_SHA256,
                }
                try:
                    cap.capture(
                        device, Path(entry["source"]), entry["vp"], folder, receipt
                    )
                    if (
                        receipt.get("tree_error")
                        or device.focused() != receipt["foreground"]
                    ):
                        raise ValueError("Missing native tree or wrong foreground")
                    receipt["tree_sha256"] = prior["sha"](folder / "native-layout.json")
                    save_once(proof, receipt)
                except Exception as exc:
                    save_once(
                        folder / "interrupted.private.json",
                        {"class": type(exc).__name__, "receipt": receipt},
                    )
                    raise
            receipt = checked(proof, seal) if seal else read(proof)
            original_folder = Path(entry["baseline_capture"])
            original = checked(
                original_folder / "receipt.json", entry["baseline_receipt_sha256"]
            )
            before_box, before = _frame(original_folder, original)
            after_box, after = _frame(folder, receipt)
            if before_box != after_box or original["run_id"] == receipt["run_id"]:
                raise ValueError("Expected independent, matched device crops")
            a = prior["render_audit"](
                original_folder / "receipt.json",
                original,
                Path(entry["baseline_source"]),
                Path(entry["content"]),
            )
            b = check_against_baseline(receipt, folder, verify_entry)
            a_geo, b_geo = leaf_geometry(a), leaf_geometry(b)
            label_old, warnings_old = warning_count(original)
            label_new, warnings_new = warning_count(receipt)
            row = {
                "task": entry["task"],
                "arm": entry["arm"],
                "variant": entry["condition"],
                "changed_properties": entry["changed_properties"],
                "baseline_sample_contains_indexed_binding": entry[
                    "baseline_sample_contains_indexed_binding"
                ],
                "text_states_before": a["text_states"],
                "text_states_after": b["text_states"],
                "warning_count_before": warnings_old,
                "warning_count_after": warnings_new,
                "first_warning_before": label_old,
                "first_warning_after": label_new,
                "different_pixels": pixel_delta(before, after),
                "total_pixels": len(after) // 3,
                "control_bounds_unchanged": a_geo == b_geo,
                "native_leaf_boxes_after": b["geometry_state"],
                "receipt_sha256": b["receipt_sha256"],
            }
            rows.append(row)
            if combined:
                completed_frames[entry["task"]][entry["arm"]] = (after_box, after)
            print(f"Verified wire-compatibility frame {i}/{len(entries)}", flush=True)
        if capture and device.info() != host:
            raise ValueError("Device changed during the experiment")
    groups = defaultdict(list)
    for row in rows:
        groups[row["variant"]].append(row)
    result = {
        "scope": "Single-factor protocol compatibility on archived developer artifacts; no overlay on formal results",
        "host_rom": host["rom"],
        "host_assignment_sha256": HOST_PLAN,
        "parent_registration_sha256": NATIVE_BASELINE,
        "capture_helper_sha256": HELPER_SHA256,
        "model_calls": 0,
        "action_invocations": 0,
        "conditions": {
            k: {
                "artifacts": len(group),
                "rgb_identical": sum(r["different_pixels"] == 0 for r in group),
                "control_bounds_unchanged": sum(
                    r["control_bounds_unchanged"] for r in group
                ),
                "exact_tree_text_preserved": sum(
                    r["text_states_before"] == r["text_states_after"]
                    and set(r["text_states_after"]) == {"match"}
                    for r in group
                ),
                "all_leaf_boxes_inside_without_overlap": sum(
                    r["native_leaf_boxes_after"]
                    == "all_visible_boxes_inside_no_overlap"
                    for r in group
                ),
                "warning_transitions": dict(
                    Counter(
                        f"{r['warning_count_before']}/{r['warning_count_after']}"
                        for r in group
                    )
                ),
                "first_warning_after": dict(
                    Counter(r["first_warning_after"] for r in group)
                ),
            }
            for k, group in groups.items()
        },
        "receipt_sha256": [r["receipt_sha256"] for r in rows],
    }
    if combined:
        result["scope"] = (
            "Both protocol fixes applied symmetrically to the five staged developer pairs"
        )
        result["reused_device_frames"] = reused
        result["new_device_frames"] = len(rows) - reused
        rgb_differences = []
        for frames in completed_frames.values():
            left, right = frames["L5c"], frames["L6"]
            if left[0] != right[0]:
                raise ValueError("Combined arms used different native crop extents")
            rgb_differences.append(pixel_delta(left[1], right[1]))
        result["normalized_pair_measurements"] = {
            "paired": len(rgb_differences),
            "distinct_rgb": sum(k > 0 for k in rgb_differences),
            "same_rgb": rgb_differences.count(0),
        }
    save_once(output / "results.private.json", rows)
    save_once(output / "comparison.public.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--visual", required=True, type=Path)
    parser.add_argument("--capture", action="store_true")
    parser.add_argument("--combined", action="store_true")
    args = parser.parse_args()
    vault, visual = args.vault.resolve(), args.visual.resolve()
    if visual.parent != vault:
        parser.error("Expected private development evidence under the supplied vault")
    run(vault, visual, capture=args.capture, combined=args.combined)
