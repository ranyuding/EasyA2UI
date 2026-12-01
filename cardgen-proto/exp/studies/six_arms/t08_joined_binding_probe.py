"""Check literal-separated multi-path references on the seven sealed T08 native frames."""

import argparse
import hashlib
import json
import os
import runpy
import tempfile
from collections import Counter
from pathlib import Path
from types import FunctionType, SimpleNamespace

from . import emit_fidelity, t08_paired_format
from .dev92_binding_projection import change_one, dependencies, display, dot_tokens
from .dev92_visual_native import _frame
from .dev92_visual_native_followup import (
    FIRST_FRAME_HELPER,
    HELPER_SHA256,
    HOST_PLAN,
    PRIOR_PROBE,
)
from .dev92_visual_pairs import pixel_delta
from .fixed_tree_native_supplement import first_warning
from .harness_v2 import program_stages as stage
from .native_capture_check import inspect_tree
from .native_compatibility import normalize
from .packing_projection.dev8_capacity_bounds import save_once, verified

REGISTRATION = "8cc0f840d8ada02f2b0a90a75d86eb6017a6191f752c56e7346c59f4e6a012bd"
CAPTURE_SUMMARY = "d069caee95b539337fa79ad9859dae8c169fe71acdb0cd0e4f0fdbbfe84ea9f2"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def verify_delta(original, rewrite):
    before, after = [
        [json.loads(line) for line in raw.splitlines()] for raw in (original, rewrite)
    ]
    old_nodes = before[1]["updateComponents"]["components"]
    new_nodes = after[1]["updateComponents"]["components"]
    data = before[2]["updateDataModel"]["value"]
    changed = mutations = 0
    for a, b in zip(old_nodes, new_nodes, strict=True):
        if a == b:
            continue
        if a["component"] != "Text" or a.keys() != b.keys():
            raise ValueError("The intervention changed a non-text component")
        original_parts = emit_fidelity.tokens(a["content"])
        updated_parts = dot_tokens(b["content"])
        b["content"] = a["content"]
        if original_parts is emit_fidelity.UNKNOWN:
            raise ValueError("An unrecognized expression was rewritten")
        paths = dependencies(original_parts)
        before_value = display(original_parts, data)
        if (
            len(paths) < 2
            or dependencies(updated_parts) != paths
            or display(updated_parts, data) != before_value
        ):
            raise ValueError("Binding paths or first-frame values changed")
        for path in sorted(paths):
            changed_data = change_one(data, path)
            value = display(original_parts, changed_data)
            if value == before_value or display(updated_parts, changed_data) != value:
                raise ValueError(
                    "A single-path value change differs under the two expressions"
                )
            mutations += 1
        changed += 1
    if before != after:
        raise ValueError("Non-binding material changed during normalization")
    return {
        "joined_text_controls": changed,
        "single_path_changed_value_comparisons": mutations,
    }


def prepare(vault, directory):
    old = vault / "t08_fixed_type_reflow_20261201/native_first_frames"
    previous = json.loads(verified(old / "registration.private.json", REGISTRATION))
    receipts = json.loads(verified(old / "summary.private.json", CAPTURE_SUMMARY))
    if (len(previous["frames"]), len(receipts)) != (7, 7):
        raise ValueError("Expected the exact seven paired baseline frames")
    rows = []
    directory.mkdir()
    for i, (entry, record) in enumerate(
        zip(previous["frames"], receipts, strict=True), 1
    ):
        frame = old / f"frame-{i}"
        previous_sha = record["receipt_sha256"]
        before = json.loads(verified(frame / "receipt.json", previous_sha))
        if before["host"] != previous["host"] or any(
            before[k] != v for k, v in entry.items()
        ):
            raise ValueError("Historical capture is not the registered input or host")
        raw = verified(frame / "received-input.jsonl", before["input_sha256"])
        rewrite, changes = normalize(raw, dot_bindings=True, allow_joined_paths=True)
        controls = verify_delta(raw, rewrite)
        count = controls["joined_text_controls"]
        if changes != {"dot_binding": count} or first_warning(before["terminal"]) != (
            "text_content_invalid_expression_reference",
            count,
        ):
            raise ValueError(
                "Joined-path edits no longer match the archived warning count"
            )
        path = directory / f"frame-{i}.jsonl"
        with path.open("xb") as stream:
            stream.write(rewrite)
        rows.append(
            {
                **entry,
                "source": str(path),
                "input_sha256": sha(rewrite),
                "old_path": str(frame),
                "old_receipt_sha256": previous_sha,
                "verified_delta": controls,
            }
        )
    save_once(
        directory / "registration.private.json",
        {"host": previous["host"], "frames": rows, "baseline_sha256": REGISTRATION},
    )
    return previous["host"], rows


def text_audit(proof, receipt, source, content, requests):
    original = verified(content, receipt["original_artifact_sha256"])
    _, graph, data = [json.loads(line) for line in original.splitlines()]
    request = requests[receipt["task"]][0]
    samples = {}
    for path in request["candidate_paths"]:
        try:
            samples[path] = stage._sample(request["sample_data"], path)
        except stage.StageError:
            continue
    rect = receipt["terminal"]["cropPx"]
    x, y, w, h = (rect[k] for k in ("left", "top", "width", "height"))
    tree = json.loads(
        verified(proof.parent / "native-layout.json", receipt["tree_sha256"])
    )
    leaves, overlaps = inspect_tree(
        tree,
        (x, y, x + w, y + h),
        graph["updateComponents"]["components"],
        data["updateDataModel"]["value"],
        samples,
    )
    return {
        "text_states": dict(Counter(x["text"] for x in leaves)),
        "all_inside": all(x["geometry"] == "inside" for x in leaves),
        "overlap_count": len(overlaps),
    }


def capture(vault, directory, host, rows):
    helper = vault / "dev8_commercial_native_20261130/collect.py"
    verified(helper, FIRST_FRAME_HELPER)
    verified(vault / "layout_4arm_dev10_20261130/visual/collect.py", PRIOR_PROBE)
    probe = runpy.run_path(str(helper))
    cap, prior = probe["cap"], probe["prior"]
    verified(Path(cap.__file__), HELPER_SHA256)
    if json.loads(verified(probe["FORMAL"], HOST_PLAN))["host"] != host:
        raise ValueError("Previous captures used another host")
    os.environ["GENUI_ROOT"] = str(prior["GENUI"])
    device = cap.Device(
        SimpleNamespace(
            hdc="hdc", **{k: host[k] for k in ("serial", "bundle", "window_name")}
        )
    )
    if device.info() != host or not prior["focused"](device):
        raise ValueError("Registered native host is unavailable")
    _, requests, _ = t08_paired_format.load(vault)

    def check_text(proof, receipt, source, content):
        return text_audit(proof, receipt, source, content, requests)

    checker = probe["verify"]
    check = FunctionType(
        checker.__code__,
        {**checker.__globals__, "prior": {**prior, "render_audit": check_text}},
    )
    lock = Path(tempfile.gettempdir()) / (
        "fixed-layout-device-" + sha(device.serial.encode())
    )
    lock.mkdir(exist_ok=True)
    results = []
    with cap.single_writer(directory), cap.single_writer(lock):
        for i, entry in enumerate(rows, 1):
            if device.info() != host or not prior["focused"](device):
                raise ValueError("Registered device or foreground changed")
            folder = directory / f"frame-{i}"
            folder.mkdir()
            rec = dict(entry, host=host, capture_helper_sha256=HELPER_SHA256, clicks=0)
            cap.capture(device, Path(entry["source"]), entry["vp"], folder, rec)
            if rec.get("tree_error") or device.focused() != rec["foreground"]:
                raise ValueError("Missing tree or unexpected foreground")
            rec["tree_sha256"] = sha((folder / "native-layout.json").read_bytes())
            proof = folder / "receipt.json"
            save_once(proof, rec)
            audit = check(rec, folder, entry, host)
            old_folder = Path(entry["old_path"])
            old = json.loads(
                verified(old_folder / "receipt.json", entry["old_receipt_sha256"])
            )
            a, baseline = _frame(old_folder, old)
            b, rendered = _frame(folder, rec)
            if a != b or old["run_id"] == rec["run_id"]:
                raise ValueError(
                    "First frames must be independent and have the same viewport"
                )
            observation = {
                "arm": entry["arm"],
                "state": rec["terminal"]["state"],
                "audit": audit,
                "warning": first_warning(rec["terminal"]),
                "rgb_difference": pixel_delta(baseline, rendered),
                "receipt_sha256": sha(proof.read_bytes()),
            }
            save_once(folder / "observation.private.json", observation)
            results.append(observation)
            print(f"Checked native frame {i}/{len(rows)}", flush=True)
    save_once(directory / "audit.private.json", results)
    return {
        "frames": len(results),
        "first_frame_states": dict(Counter(r["state"] for r in results)),
        "warning_count": sum(r["warning"][1] or 0 for r in results),
        "identical_rgb_frames": sum(r["rgb_difference"] == 0 for r in results),
        "matched_control_text": sum(
            r["audit"]["text_states"].get("match", 0) for r in results
        ),
        "all_boxes_inside_no_overlap": sum(
            r["audit"]["all_inside"] and r["audit"]["overlap_count"] == 0
            for r in results
        ),
        "model_calls": 0,
        "action_clicks": 0,
        "audit_sha256": sha((directory / "audit.private.json").read_bytes()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    vault, output = args.vault.resolve(), args.out.resolve()
    if output.parent != vault or output.exists():
        parser.error(
            "Expected a new private output directory immediately under the vault"
        )
    host, rows = prepare(vault, output)
    summary = Counter()
    for row in rows:
        summary.update(row["verified_delta"])
    summary["native_frames"] = 0
    if args.capture:
        outcome = capture(vault, output, host, rows)
        summary["native_frames"] = outcome["frames"]
    result = {
        "scope": "Sealed first-frame paired syntax check",
        "offline": dict(summary),
        "native": outcome if args.capture else None,
    }
    save_once(output / "summary.public.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
