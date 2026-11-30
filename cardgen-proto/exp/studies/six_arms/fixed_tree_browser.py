"""Independently measure the two frozen geometry outputs on each reached L4 tree."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms import web_geometry_browser as browser
from six_arms.fixed_content_repeats import check, digest
from six_arms.formal_fixed_geometry_replay import PAIRS_SHA, iter_pairs
from six_arms.formal_web_geometry import ROOT, encode, write_once

TABLE = ROOT / "paper/out/tables/fixed_tree_browser.json"
SIDES = ("model", "program")
PHASES = ("first", "final")


def content_and_tree(raw):
    """Compare all three native messages except styling and container item spacing."""
    packets = [json.loads(line) for line in raw.splitlines()]
    for node in packets[1]["updateComponents"]["components"]:
        node.pop("styles", None)
        node.pop("itemMargin", None)
    return packets


def pair_cells(pairs):
    counts = Counter(pairs)
    return {
        "both": counts[True, True],
        "model_only": counts[True, False],
        "program_only": counts[False, True],
        "neither": counts[False, False],
    }


def font_comparison(model, program):
    sizes = []
    for raw in (model, program):
        nodes = json.loads(raw.splitlines()[1])["updateComponents"]["components"]
        sizes.append(
            [n["styles"].get("fontSize") for n in nodes if n["component"] == "Text"]
        )
    if not all(sizes) or any(
        type(v) not in (int, float) for side in sizes for v in side
    ):
        return "unresolved"
    comparison = list(zip(*sizes, strict=True))
    if all(m == p for m, p in comparison):
        return "all_text_sizes_equal"
    if all(p >= m for m, p in comparison):
        return "program_no_smaller_and_some_larger"
    return "program_smaller_on_at_least_one_text"


def measured(obs):
    return (
        obs is not None
        and obs["state"] == "measured"
        and obs["measured_text_nodes"] > 0
    )


def flags(obs):
    outside = obs["above4_nodes"] > 0
    overwide = obs["clipped_text_nodes"] > 0
    return {
        "any_text_box_outside": outside,
        "any_horizontal_text_overflow": overwide,
        "no_either_measured_defect": not outside and not overwide,
    }


def summarize(pairs, observations, phase):
    rows = [
        tuple(observations[p[phase][s]] if p[phase][s] else None for s in SIDES)
        for p in pairs
    ]
    matched = [(a, b) for a, b in rows if measured(a) and measured(b)]
    by_side = {}
    for i, side in enumerate(SIDES):
        present = [r[i] for r in rows if r[i] is not None]
        assessed = [o for o in present if measured(o)]
        by_side[side] = {
            "assigned_reached": len(rows),
            "emitted": len(present),
            "measured_nonempty": len(assessed),
            "canvas_differs_from_request": sum(
                o["caller_canvas_differs"] for o in assessed
            ),
            "measured_text_nodes": sum(o["measured_text_nodes"] for o in assessed),
            **{
                k: sum(flags(o)[k] for o in assessed)
                for k in (
                    "any_text_box_outside",
                    "any_horizontal_text_overflow",
                    "no_either_measured_defect",
                )
            },
        }
    outcomes = [(flags(a), flags(b)) for a, b in matched]
    font_groups = {}
    for pair, (a, b) in zip(pairs, rows, strict=True):
        if measured(a) and measured(b):
            group = pair[phase]["font_comparison"]
            font_groups.setdefault(group, []).append(
                (a["clipped_text_nodes"] > 0, b["clipped_text_nodes"] > 0)
            )
    return {
        "by_side": by_side,
        "emitted_pairs": pair_cells((a is not None, b is not None) for a, b in rows),
        "both_measured_nonempty": len(matched),
        "paired_horizontal_overflow_by_declared_text_size": {
            group: pair_cells(values) for group, values in sorted(font_groups.items())
        },
        "both_measured_text_node_counts_equal": sum(
            a["measured_text_nodes"] == b["measured_text_nodes"] for a, b in matched
        ),
        "paired_measured_flags": {
            key: pair_cells((a[key], b[key]) for a, b in outcomes)
            for key in (
                "any_text_box_outside",
                "any_horizontal_text_overflow",
                "no_either_measured_defect",
            )
        },
    }


def run(batch, edge=None):
    pairs, cards = [], {}
    for pair in iter_pairs(batch):
        if not pair["reached"]:
            continue
        size = pair["source"]["size"]
        row = {}
        for phase in PHASES:
            model, program = (pair[s][phase] for s in SIDES)
            row[phase] = {}
            if model is not None and program is not None:
                check(
                    content_and_tree(model) == content_and_tree(program),
                    "Output types, order, text, bindings, handlers or data changed",
                )
                row[phase]["font_comparison"] = font_comparison(model, program)
            for side, raw in zip(SIDES, (model, program), strict=True):
                key = f"{size}-{digest(raw)}" if raw is not None else None
                row[phase][side] = key
                if key is not None:
                    cards.setdefault(key, {"key": key, "size": size, "a2ui": raw})
        pairs.append(row)
    check(len(pairs) == 190, "Unexpected number of reached frozen trees")
    inputs = [cards[k] for k in sorted(cards)]
    results = browser.measure_cards(inputs, edge=edge, scratch=batch)
    check(
        [r["key"] for r in results] == [c["key"] for c in inputs],
        "Browser did not return each artifact exactly once",
    )
    observations = {r["key"]: r for r in results}
    versions = {o["browser_version"] for o in results}
    check(len(versions) == 1, "Browser changed during the paired run")
    return {
        "schema": "fixed-tree-independent-browser-v1",
        "design": "Post-hoc replay of both frozen geometry outputs. Same content and structure; on paired emitted outputs the entire native messages must match after removing styles and itemMargin. No new generation or repair.",
        "metric": "Historical offline Blink flex renderer. Text boxes beyond the declared root and horizontal scrollWidth minus clientWidth above four CSS pixels. Buttons, vertical glyph clipping, visual preference, and native delivery are outside this metric. Paired flags describe only tasks with positive text counts measured on both sides; yield uses all 190.",
        "pair_registry_sha256": PAIRS_SHA,
        "assigned": 219,
        "reached_geometry": len(pairs),
        "unique_canvas_artifacts_measured_or_attempted": len(results),
        "renderer_blob": browser.RENDERER_BLOB,
        "browser_version": versions.pop(),
        "runtime": [
            json.loads(v)
            for v in sorted(
                {
                    json.dumps(o["browser_runtime"], sort_keys=True)
                    for o in results
                    if o["browser_runtime"]
                }
            )
        ],
        "phases": {phase: summarize(pairs, observations, phase) for phase in PHASES},
        "private_measurements_sha256": digest(encode(results)),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal_root", type=Path)
    parser.add_argument("--edge", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        help="Write a new aggregate file. Default verifies the published result.",
    )
    args = parser.parse_args()
    report = run(args.formal_root.resolve(), args.edge)
    if args.output:
        write_once(args.output, encode(report))
    else:
        check(
            report == json.loads(TABLE.read_bytes()),
            "Published same-tree browser result differs",
        )
    print("Verified both geometry branches on 190 frozen trees.")
