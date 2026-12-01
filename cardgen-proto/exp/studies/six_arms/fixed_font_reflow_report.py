"""Recompute paired display evidence for fixed-font program reflow."""

import argparse
import json
from collections import Counter
from pathlib import Path

from six_arms.fixed_content_repeats import FORMAL_PLAN
from six_arms.fixed_font_reflow import EQUALIZED_INDEX_SHA, FINAL
from six_arms.formal_fixed_geometry_replay import frozen_engine
from six_arms.formal_pixel_deadline import checked, collect, require
from six_arms.paired_delivery_bounds import ROSTER, verified
from six_arms.preregistered.paired_stats import analyze_pairs
from six_arms.technical_yield import read_lines

EQUALIZED_PIXELS_SHA = (
    "4ea476703084428c9f3d33c2e3f39d66fd15bba6775903b10ea8714657d6369c"
)
TABLE = Path(__file__).resolve().parents[4] / "paper/out/tables/fixed_font_reflow.json"


def paired(rows, roster, left, right):
    result = analyze_pairs(
        [
            {
                "family": roster[t]["family"],
                "input_sha256": roster[t]["raw_request_sha256"],
                "left": r[left] == "clean",
                "right": r[right] == "clean",
            }
            for t, r in rows.items()
        ]
    )
    return {
        "assigned": result["n_total"],
        "families": result["n_families"],
        "table": result["paired_table"],
        "difference": result["effect"],
        "pointwise_bootstrap": result["cluster_bootstrap"],
    }


def inspect_lost_clean_cards(batch, original_audit, original_index, outcomes):
    losses = {
        t
        for t, r in outcomes.items()
        if r["program_fixed"] == "clean" and r["program_reflow"] == "no_artifact"
    }
    plan = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))
    engine = frozen_engine(plan["dependencies"])
    exits, issues = Counter(), Counter()
    for row in original_index:
        if row["task"] in losses and row["arm"] == "program":
            sha = row["key"].split(":")[1]
            raw = verified(original_audit / row["path"], sha)
            _, result = engine.native.repair(raw)
            exits[result["status"]] += 1
            issues.update({v["code"] for v in result["after"]})
    require(sum(exits.values()) == len(losses), "Missing fixed-box loss evidence")
    return {
        "cases": len(losses),
        "reference_exit": dict(exits),
        "remaining_reference_issues_by_case": dict(sorted(issues.items())),
    }


def report(
    batch, reflow, seal, manifest_sha, original_audit, new_audit, index_sha, pixels_sha
):
    seed = checked(reflow / "seed.private.json", seal)
    manifest = checked(reflow / "manifest.private.json", manifest_sha)
    require(
        manifest["seed_sha256"] == seal and manifest["new_model_calls"] == 0,
        "The reflow does not match the registered offline experiment",
    )
    source = {r["task"]: r for r in seed["rows"]}
    runs = {r["task"]: r for r in manifest["rows"]}
    require(
        source.keys() == runs.keys()
        and len(seed["rows"]) == len(manifest["rows"]) == len(source) == 152,
        "Incorrect reflow cohort",
    )
    expected, reference = {}, {}
    for t, r in runs.items():
        s = source[t]
        size = s["size"]
        require(r["size"] == size, "Reflow canvas differs")
        model_key = f"{size}:{s['fixed_equalized_model_sha256']}"
        program_key = f"{size}:{s['fixed_equalized_program_sha256']}"
        expected[t, "model", FINAL] = (size, model_key)
        reference[t, "model", FINAL] = (size, model_key)
        reference[t, "program", FINAL] = (size, program_key)
        sha, path = r["native_sha256"], r["native_path"]
        require(bool(sha) == bool(path), "Incomplete reflow artifact receipt")
        if path is not None:
            path = (reflow / path).resolve()
            require(
                path.is_relative_to(reflow),
                "Reflow artifact is outside its custody directory",
            )
            verified(path, sha)
        expected[t, "program", FINAL] = (
            size,
            f"{size}:{sha}" if sha is not None else None,
        )

    original_index = checked(original_audit / "index.private.json", EQUALIZED_INDEX_SHA)
    old, _ = collect(
        [
            (
                original_index,
                checked(
                    original_audit / "artifacts.private.json", EQUALIZED_PIXELS_SHA
                ),
            )
        ],
        reference,
    )
    new, unique = collect(
        [
            (
                checked(new_audit / "index.private.json", index_sha),
                checked(new_audit / "artifacts.private.json", pixels_sha),
            )
        ],
        expected,
    )
    require(
        all(old[t, "model", FINAL] == new[t, "model", FINAL] for t in runs),
        "The fixed model observations changed",
    )
    outcomes = {
        t: {
            "model_fixed": old[t, "model", FINAL],
            "program_fixed": old[t, "program", FINAL],
            "program_reflow": new[t, "program", FINAL],
        }
        for t in runs
    }
    roster = {
        r["task_id"]: r for r in read_lines(batch / "analysis/roster.jsonl", ROSTER)
    }
    require(
        all(runs[t]["family"] == roster[t]["family"] for t in runs),
        "Roster family differs",
    )
    without_reconstruction = {
        t: r for t, r in outcomes.items() if roster[t]["included_in_217_sensitivity"]
    }
    require(
        len(without_reconstruction) == 151,
        "Unexpected size of source sensitivity cohort",
    )
    return {
        "scope": "One-sided deterministic program reflow at the prior per-Text maximum size, with program weights and line-height retained. Equal-size model and program retained boxes are references; the model is not re-solved.",
        "source_sha256": {
            "seed": seal,
            "manifest": manifest_sha,
            "browser_index": index_sha,
            "browser_pixels": pixels_sha,
            "original_equalized_index": EQUALIZED_INDEX_SHA,
            "original_equalized_pixels": EQUALIZED_PIXELS_SHA,
        },
        "assigned": len(runs),
        "unique_model_and_reflow_pixels": len(unique),
        "new_model_calls": 0,
        "program_executor_status": dict(
            sorted(Counter(r["status"] for r in runs.values()).items())
        ),
        "pixel_counts": {
            axis: dict(sorted(Counter(r[axis] for r in outcomes.values()).items()))
            for axis in ("model_fixed", "program_fixed", "program_reflow")
        },
        "program_reflow_technical_and_clean": sum(
            runs[t]["status"] == "accepted" and r["program_reflow"] == "clean"
            for t, r in outcomes.items()
        ),
        "fixed_boxes_clean_but_reflow_absent": inspect_lost_clean_cards(
            batch, original_audit, original_index, outcomes
        ),
        "reflow_minus_program_fixed": paired(
            outcomes, roster, "program_fixed", "program_reflow"
        ),
        "reflow_minus_model_fixed": paired(
            outcomes, roster, "model_fixed", "program_reflow"
        ),
        "reflow_minus_program_fixed_original_sources": paired(
            without_reconstruction, roster, "program_fixed", "program_reflow"
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("reflow", type=Path)
    parser.add_argument("seal")
    parser.add_argument("manifest_sha")
    parser.add_argument("original_audit", type=Path)
    parser.add_argument("new_audit", type=Path)
    parser.add_argument("index_sha")
    parser.add_argument("pixels_sha")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report(
        args.batch,
        args.reflow.resolve(),
        args.seal,
        args.manifest_sha,
        args.original_audit,
        args.new_audit,
        args.index_sha,
        args.pixels_sha,
    )
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    else:
        require(
            result == json.loads(TABLE.read_bytes()), "Published reflow result differs"
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
