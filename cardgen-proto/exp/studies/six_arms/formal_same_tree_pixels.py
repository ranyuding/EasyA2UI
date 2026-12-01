"""Pair pixel outcomes on verified original and same-tree geometry artifacts."""

import argparse
import json
from collections import Counter
from pathlib import Path

from six_arms.fixed_content_repeats import FORMAL_PLAN, digest
from six_arms.fixed_tree_browser import content_and_tree, font_comparison
from six_arms.fixed_tree_browser_equal_sizes import equalize
from six_arms.formal_fixed_geometry_replay import ARCHIVE, PAIRS_SHA
from six_arms.formal_pixel_deadline import STAGES, checked, collect, require
from six_arms.harness_v2.model_stages import THEME
from six_arms.paired_delivery_bounds import ROSTER, verified
from six_arms.preregistered.paired_stats import analyze_pairs
from six_arms.technical_yield import read_lines

ARMS = ("model", "program")
TABLE = (
    Path(__file__).resolve().parents[4]
    / "paper/out/tables/formal_same_tree_pixels.json"
)
EQUALIZED_TABLE = TABLE.with_name("formal_same_tree_equalized_pixels.json")


def theme(raw):
    components = json.loads(raw.splitlines()[1])["updateComponents"]["components"]
    return [
        {key: value for key, value in n.get("styles", {}).items() if key in THEME}
        for n in components
    ]


def artifact_path(batch, task, side, name):
    if side == "program":
        return batch / ARCHIVE / f"{task}_{name}_native.jsonl"
    return batch / "live" / digest(task.encode()) / "L4" / f"{name}_native.a2ui.jsonl"


def frozen_inputs(batch):
    plan = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))
    sizes = {r["id"]: r["size"] for r in plan["assignment"]["cases"]}
    file_ids = {r["id"]: r["file_id"] for r in plan["assignment"]["cases"]}
    roster = {
        r["task_id"]: r for r in read_lines(batch / "analysis/roster.jsonl", ROSTER)
    }
    pairs = read_lines(batch / ARCHIVE / "pairs.private.jsonl", PAIRS_SHA)
    require(
        len(roster) == len(pairs) == len(sizes) == 219
        and sizes.keys() == roster.keys() == {r["case"] for r in pairs},
        "The fixed-tree roster differs",
    )
    eligible, expected, tech = set(), {}, {}
    preservation = {stage: Counter() for stage in STAGES}
    for row in pairs:
        task = row["case"]
        fid = file_ids[task]
        require(digest(task.encode()) == fid, "Incorrect formal file identifier")
        paired = row["state"] == "paired"
        if paired:
            eligible.add(task)
        originals = {}
        for side in ARMS:
            branch = (
                row["program_geometry"] if paired and side == "program" else row["l4"]
            )
            for name, stage in zip(("first", "final"), STAGES, strict=True):
                sha = branch[name + "_sha"]
                slot = (task, side, stage)
                require(paired or sha is None, "Output after shared upstream stop")
                if sha is not None:
                    originals[side, stage] = verified(
                        artifact_path(batch, task, side, name), sha
                    )
                expected[slot] = (
                    sizes[task],
                    f"{sizes[task]}:{sha}" if sha is not None else None,
                )
                tech[slot] = branch["status"] == "accepted" and (
                    name == "final" or branch["exit"] == "no_change"
                )
        for stage in STAGES:
            left, right = (originals.get((side, stage)) for side in ARMS)
            if left is not None and right is not None:
                require(
                    content_and_tree(left) == content_and_tree(right),
                    "Content or component structure differs between geometry arms",
                )
                require(
                    theme(left) == theme(right), "Theme differs between geometry arms"
                )
                preservation[stage][font_comparison(left, right)] += 1
    require(len(eligible) == 190, "The fixed-tree opportunity cohort differs")
    require(
        all(sum(row.values()) == 152 for row in preservation.values()),
        "The original same-tree paired artifact count differs",
    )
    return roster, eligible, expected, tech, preservation


def contrast(tasks, roster, rows, stage):
    observed = [
        {
            "family": roster[t]["family"],
            "input_sha256": roster[t]["raw_request_sha256"],
            "left": rows[t, "model", stage] == "clean",
            "right": rows[t, "program", stage] == "clean",
        }
        for t in tasks
    ]
    paired = analyze_pairs(observed)
    joint_emitted = Counter(
        (rows[t, "model", stage], rows[t, "program", stage])
        for t in tasks
        if rows[t, "model", stage] != "no_artifact"
        and rows[t, "program", stage] != "no_artifact"
    )
    return {
        "assigned": len(tasks),
        "family_count": paired["n_families"],
        "paired_obtained_clean": paired["paired_table"],
        "obtained_clean_difference": paired["effect"],
        "pointwise_bootstrap": paired["cluster_bootstrap"],
        "both_emitted": sum(joint_emitted.values()),
        "both_emitted_pixel_pairs": {
            a + "/" + b: n for (a, b), n in sorted(joint_emitted.items())
        },
    }


def aggregate(batch, index, pixels, index_sha, pixels_sha):
    roster, eligible, expected, tech, preservation = frozen_inputs(batch)
    rows, observations = collect(
        [(checked(index, index_sha), checked(pixels, pixels_sha))], expected
    )
    sizes = {t: expected[t, "model", "raw_first"][0] for t in roster}
    cohorts = {
        "all_assigned": sorted(roster),
        "same_content_tree": sorted(eligible),
        "same_tree_original_sources": sorted(
            t for t in eligible if roster[t]["included_in_217_sensitivity"]
        ),
        "same_tree_2x2": sorted(t for t in eligible if sizes[t] == "2x2"),
        "same_tree_2x4": sorted(t for t in eligible if sizes[t] == "2x4"),
    }
    summary = {}
    for name, tasks in cohorts.items():
        summary[name] = {}
        for stage in STAGES:
            cohort = contrast(tasks, roster, rows, stage)
            cohort["arms"] = {
                arm: {
                    "pixel_outcomes": dict(
                        sorted(Counter(rows[t, arm, stage] for t in tasks).items())
                    ),
                    "technical_and_pixel_clean": sum(
                        tech[t, arm, stage] and rows[t, arm, stage] == "clean"
                        for t in tasks
                    ),
                }
                for arm in ARMS
            }
            summary[name][stage] = cohort
    return {
        "analysis": "Comparison after fixing the original chosen content and component tree. Program geometry replay is compared with the original L4 geometry; offline text pixels are measured on the sealed documents before and after the same downstream repair.",
        "sources": {
            "formal_plan": FORMAL_PLAN,
            "fixed_tree_pairs": PAIRS_SHA,
            "roster": ROSTER,
            "index": index_sha,
            "pixel_observations": pixels_sha,
        },
        "unique_size_digest_pairs": len(observations),
        "unique_pixel_outcomes": dict(sorted(Counter(observations.values()).items())),
        "verified_same_content_tree_and_theme_font_comparison": preservation,
        "cohorts": summary,
    }


def equalized_final(batch, original_index, original_pixels, audit):
    roster, eligible, expected, _, _ = frozen_inputs(batch)
    original_rows, _ = collect([(original_index, original_pixels)], expected)
    stage = "after_common_repair"
    selected, normalized, counts = [], {}, Counter()
    for task in sorted(eligible):
        artifacts = [expected[task, side, stage] for side in ARMS]
        if not all(key is not None for _, key in artifacts):
            continue
        selected.append(task)
        normal, increased, nodes = equalize(
            [
                verified(artifact_path(batch, task, side, "final"), key.split(":")[1])
                for side, (_, key) in zip(ARMS, artifacts, strict=True)
            ]
        )
        counts["paired_text_controls"] += nodes
        for side, raw, count, (size, _) in zip(
            ARMS, normal, increased, artifacts, strict=True
        ):
            normalized[task, side, stage] = (size, size + ":" + digest(raw))
            counts[side + "_artifact_font_changed"] += count > 0
            counts[side + "_text_font_increased"] += count
    require(len(selected) == 152, "Wrong equal-size cohort")
    eq_index, eq_results, eq_index_sha, eq_results_sha = audit
    rendered = checked(eq_results, eq_results_sha)
    pixels, unique = collect(
        [(checked(eq_index, eq_index_sha), rendered)],
        normalized,
    )
    axes = {
        side: {
            axis: sum(
                rendered[normalized[t, side, stage][1]][axis] is True for t in selected
            )
            for axis in ("horizontal", "vertical")
        }
        for side in ARMS
    }
    return {
        "analysis": "Program and model Text font sizes are both raised to the original per-node maximum. Every other field, including all original boxes and line-height choices, is retained. Only the 152 pairs with both original terminal artifacts are included.",
        "source": {
            "formal_plan": FORMAL_PLAN,
            "paired_artifacts": PAIRS_SHA,
            "equalized_index": eq_index_sha,
            "equalized_pixels": eq_results_sha,
        },
        "transform": dict(counts),
        "unique_equalized_size_digest_pairs": len(unique),
        "equalized_confirmed_clip_by_axis": axes,
        "on_original_fonts": contrast(selected, roster, original_rows, stage),
        "on_equalized_fonts": contrast(selected, roster, pixels, stage),
    }


def write_or_verify(data, output, table):
    if output:
        with output.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    else:
        require(
            data == json.loads(table.read_bytes()),
            "Published same-tree pixel audit differs",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("index", type=Path)
    parser.add_argument("pixels", type=Path)
    parser.add_argument("index_sha")
    parser.add_argument("pixels_sha")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--equalized", nargs=4, metavar=("INDEX", "PIXELS", "INDEX_SHA", "PIXELS_SHA")
    )
    parser.add_argument("--equalized-output", type=Path)
    args = parser.parse_args()
    if args.equalized:
        require(args.output is None, "Choose the separate equalized output path")
        data = equalized_final(
            args.batch,
            checked(args.index, args.index_sha),
            checked(args.pixels, args.pixels_sha),
            args.equalized,
        )
        write_or_verify(data, args.equalized_output, EQUALIZED_TABLE)
        print(json.dumps(data))
    else:
        require(args.equalized_output is None, "Equalized audit inputs are missing")
        data = aggregate(
            args.batch, args.index, args.pixels, args.index_sha, args.pixels_sha
        )
        write_or_verify(data, args.output, TABLE)
        print(json.dumps(data["cohorts"]["same_content_tree"]))


if __name__ == "__main__":
    main()
