"""Check whether supplementary DEV references match the actual four-arm input."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from . import dev92_visual_metrics as metrics
from . import dev92_visual_render as render
from .dev92_catalog_report import previous_pixels
from .dev92_visual_pairs import (
    PINS,
    SELECTOR,
    SELECTOR_REG,
    SELECTOR_TERMINAL,
    checked,
    load_pairs,
    read,
)
from .dev92_width_pixels import PIXEL_PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .portable_packing_fidelity import resolve
from .reference_content import surface_data
from .selected_bindings import inspect_selected

DATASET_STATUS = "e1a5ea94309339a46427e98c15d03b5a93a784b3713d25ed3368a2261f126b5f"
PROPOSED = "6ec5192876ebcb333db6d036e28b6a58c47abefac54eb59806fb18743e61bfe6"
REFERENCES = "1fe838ebb55842b3669b57f73b6294b593e1aaa6b2834c62b6c1374d2ecd2b61"


def selected_values(raw, paths):
    display = inspect_selected(paths, raw)
    if display["present"] != set(paths):
        raise ValueError("The artifact does not expose all nominated selected bindings")
    _, data, root = surface_data(raw)
    for part in reversed(root):
        data = {part: data}
    return {p: resolve(data, p) for p in paths}


def same_scalar(a, b):
    return type(a) is type(b) and a == b and type(a) in (str, int, float, bool)


def measure_archives(vault, artifacts, out):
    decisions = previous_pixels(vault)
    pixels_dir = vault / SELECTOR / "pixel_recheck"
    index = read(pixels_dir / "summary.public.json")
    decisions.update(
        checked(pixels_dir / "verdicts.private.json", index["verdicts_sha256"])
    )
    frames, _, runtime = render.capture(list(artifacts.values()), out)
    summary = next(
        path for path in PIXEL_PINS if path.endswith("/summary.private.json")
    )
    if runtime != checked(vault / summary, PIXEL_PINS[summary])["runtime"]:
        raise ValueError("The browser does not match the previous DEV92 pixel study")
    reports, receipts = {}, {}
    for (key, _), frame in zip(artifacts.items(), frames, strict=True):
        png = frame.pop("png")
        if frame["canvas"] != [300, 150]:
            raise ValueError("Wrong original 2×4 viewport")
        for leaf in frame["leaves"]:
            if leaf["role"] == "Text" and decisions.get(key) == "clean":
                leaf["text_clipped"] = False
            del leaf["text"]
        reports[key] = {
            **metrics.measure(frame),
            "sealed_prior_pixel_verdict": decisions.get(key),
        }
        receipts[key] = {"png_sha256": sha256(png).hexdigest(), "geometry": frame}
        path = out / f"{key.replace(':', '_')}.png"
        if path.exists():
            verified(path, receipts[key]["png_sha256"])
        else:
            with path.open("xb") as handle:
                handle.write(png)
    save_once(out / "browser_frames.private.json", receipts)
    return reports, runtime["product"]


def audit(vault, supplement, dataset, out):
    base = vault / "layout_4arm_dev92_20261201"
    historical = checked(
        base / "runner/output/completed.private.json",
        PINS["runner/output/completed.private.json"],
    )
    cases = {row["task_id"]: row for row in historical["cases"]}
    paired, cards = load_pairs(vault)
    paired = {row["task_id"]: row for row in paired}
    expanded = checked(vault / SELECTOR / "completed.private.json", SELECTOR_TERMINAL)
    if expanded["registration_sha256"] != SELECTOR_REG:
        raise ValueError("Wrong expansion registration")
    updated = {(r["task_id"], r["arm"]): r for r in expanded["seats"]}
    original_sources = checked(supplement / "manifest.private.json", REFERENCES)
    selected = {
        row["frozen_task"]: row
        for row in original_sources["cases"].values()
        if row.get("selected_development_reference", {}).get("variant")
        and row["frozen_split"] == "dev"
    }
    status = checked(dataset / "dataset_status.json", DATASET_STATUS)
    proposed = [
        json.loads(line)
        for line in verified(dataset / "dev/layout_inputs.jsonl", PROPOSED).splitlines()
        if line.strip()
    ]
    results, artifacts, indexes = [], {}, []
    for proposed_case in proposed:
        task = proposed_case["task_id"]
        case, pair, source = cases[task], paired[task], selected[task]
        if (
            case["input_sha256"] != source["request_sha256"]
            or case["size"] != proposed_case["size"]
        ):
            raise ValueError("The external reference belongs to another task or canvas")
        folder = base / "runner/output/cases" / task
        content = checked(folder / "shared/content.json", case["content_sha256"])
        selected_source = checked(
            folder / "shared/selected_source.json", case["selected_source_sha256"]
        )
        paths = {row["path"] for row in content["items"] if row.get("path")}
        if (
            not paths
            or paths != set(proposed_case["binding_samples"])
            or content["actions"]
            or proposed_case["actions"]
        ):
            raise ValueError(
                "Expected the same positive inventory of bindings and no actions"
            )
        frozen_values = {
            path: resolve(selected_source["sample_data"], path) for path in paths
        }
        variant = source["selected_development_reference"]["variant"]
        hashes = source["variants"][variant]["protocol_hashes"]
        ref_folder = supplement / "development_references" / task
        external = verified(ref_folder / "a2ui.jsonl", hashes["dsl"])
        verified(ref_folder / "compact.jsonl", hashes["Compact_DSL"])
        verified(ref_folder / "reference.png", hashes["Screenshot"])
        external_values = selected_values(external, paths)
        if any(
            not same_scalar(external_values[p], proposed_case["binding_samples"][p])
            for p in paths
        ):
            raise ValueError("The proposed snapshot and supplied reference disagree")
        same = sum(same_scalar(external_values[p], frozen_values[p]) for p in paths)
        arms, index = {}, {}
        for arm in ("L5", "L5b", "L5c", "L6"):
            orig = case["arms"][arm]
            if arm == "L6":
                seat = read(base / "program_v2_verified" / task / "result.json")
                raw = cards[pair["right_key"]]["a2ui"]
            elif arm == "L5":
                seat = orig
                raw = verified(folder / arm / "native.jsonl", seat["native_sha256"])
            else:
                seat = updated[task, arm]
                raw = verified(
                    vault / SELECTOR / "cases" / task / arm / "native.jsonl",
                    seat["native_sha256"],
                )
            if (
                seat["content_sha256"] != case["content_sha256"]
                or seat["verdict"] != "pass"
            ):
                raise ValueError(
                    "The layout arms differ in frozen input or recorded execution"
                )
            actual = selected_values(raw, paths)
            if any(
                not same_scalar(actual[path], frozen_values[path]) for path in paths
            ):
                raise ValueError("A research artifact changed its frozen sample")
            key = f"{case['size']}:{seat['native_sha256']}"
            artifacts[key] = {"key": key, "size": case["size"], "a2ui": raw}
            index[arm] = key
            arms[arm] = {
                "baseline_outcome": orig["verdict"],
                "latest_outcome": seat["verdict"],
                "layout_ms": seat["layout_ms"],
                "layout_model_request_receipts": len(seat["phase_calls"]),
                "equal_to_latest_l6_artifact": seat["native_sha256"]
                == pair["right_sha256"],
            }
        indexes.append(index)
        results.append(
            {
                "size": case["size"],
                "expected_binding_count": len(paths),
                "same_typed_sample_values": same,
                "same_request_and_fixed_layout_samples": same == len(paths),
                "frozen_snapshot_negative_numeric_count": sum(
                    type(v) in (float, int) and v < 0 for v in frozen_values.values()
                ),
                "theme_request_present": bool(content["preferences"]),
                "reference_limitations_as_registered": source[
                    "selected_development_reference"
                ]["limitation"],
                "latest_archived_arms": arms,
            }
        )
    if (len(results), len(selected), status["new_independent_gold_cases"]) != (2, 4, 0):
        raise ValueError("Expected the isolated historical 1201 development supplement")
    matching = sum(r["same_request_and_fixed_layout_samples"] for r in results)
    declared = status["dev92_fixed_content_comparison"]
    if (matching, len(results) - matching) != (
        declared["matching_bound_samples"],
        declared["same_request_different_sample"],
    ):
        raise ValueError("The supplement report disagrees with the tested bindings")
    measurements, runtime = measure_archives(vault, artifacts, out)
    for row, keys in zip(results, indexes, strict=True):
        row["replayed_browser_geometry"] = {
            arm: measurements[key] for arm, key in keys.items()
        }
    return {
        "scope": "Two proposed external references for existing DEV92 tasks. The original request and the DEV92 shared projected snapshot are verified independently. Figures are supplied renders with no original device receipt, and the raw snapshots and request text remain isolated.",
        "proposed_references": len(results),
        "direct_same_selected_sample_references": matching,
        "new_independent_gold_cases": 0,
        "new_model_calls": 0,
        "new_device_runs": 0,
        "browser_replay": {
            "runtime": runtime,
            "exact_research_artifacts": len(artifacts),
            "supplied_references_replayed": 0,
        },
        "anonymous_cases": results,
        "source_sha256": {
            "isolated_supplement_manifest": REFERENCES,
            "proposed_inputs": PROPOSED,
            "supplement_status_at_audit": DATASET_STATUS,
            "dev92_completion": PINS["runner/output/completed.private.json"],
            "expanded_selector": SELECTOR_TERMINAL,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--supplement", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    vault, supplement, out = (
        p.resolve() for p in (args.vault, args.supplement, args.out)
    )
    if supplement.parent != vault or out.parent.parent != vault:
        parser.error(
            "Keep the supplied reference and audit in separate custody directories"
        )
    out.parent.mkdir(exist_ok=True)
    evidence = audit(vault, supplement, args.dataset.resolve(), out.parent)
    save_once(out, evidence)
    print(json.dumps(evidence, ensure_ascii=False))
