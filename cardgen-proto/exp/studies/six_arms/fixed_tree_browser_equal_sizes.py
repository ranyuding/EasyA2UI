"""Same retained boxes and content, with each aligned Text set to the larger original size."""

import argparse
import copy
import json
import math
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fixed_layout.paired_analysis import N_BOOT, SEED, analyze
from six_arms import fixed_tree_browser as original
from six_arms import web_geometry_browser as browser
from six_arms.fixed_content_repeats import FORMAL_PLAN, check, digest
from six_arms.formal_fixed_geometry_replay import ARCHIVE, PAIRS_SHA
from six_arms.formal_web_geometry import ROOT, encode, write_once
from six_arms.paired_delivery_bounds import ROSTER, verified
from six_arms.technical_yield import read_lines

TABLE = ROOT / "paper/out/tables/fixed_tree_browser_equal_sizes.json"


def text_nodes(packets):
    nodes = packets[1]["updateComponents"]["components"]
    texts = {n["id"]: n["styles"] for n in nodes if n["component"] == "Text"}
    check(
        len(texts) == sum(n["component"] == "Text" for n in nodes) > 0,
        "Missing or duplicate Text identity",
    )
    for style in texts.values():
        size = style.get("fontSize")
        check(
            type(size) in (int, float) and math.isfinite(size) and size > 0,
            "Missing or invalid explicit fontSize",
        )
    return texts


def equalize(raws):
    model, program = raws
    check(
        original.content_and_tree(model) == original.content_and_tree(program),
        "Tree, content or actions differ",
    )
    packets = [[json.loads(line) for line in raw.splitlines()] for raw in raws]
    originals = copy.deepcopy(packets)
    sides = [text_nodes(p) for p in packets]
    check(list(sides[0]) == list(sides[1]), "Text identities or order differ")
    targets = {key: max(side[key]["fontSize"] for side in sides) for key in sides[0]}
    edited, increased = [], []
    for raw, packet, before, side in zip(raws, packets, originals, sides, strict=True):
        changes = 0
        for key, target in targets.items():
            if side[key]["fontSize"] < target:
                side[key]["fontSize"] = target
                changes += 1
        output = (
            b"\n".join(
                json.dumps(p, ensure_ascii=False, separators=(",", ":")).encode()
                for p in packet
            )
            if changes
            else raw
        )
        # Undo only the edited property after reparsing. All other fields of all
        # messages, including dimensions, order, binding and actions must agree.
        restored = [json.loads(line) for line in output.splitlines()]
        restored_styles = text_nodes(restored)
        for key, style in text_nodes(before).items():
            check(
                restored_styles[key]["fontSize"] == targets[key] >= style["fontSize"],
                "Unexpected Text size",
            )
            restored_styles[key]["fontSize"] = style["fontSize"]
        check(restored == before, "A non-font property changed")
        edited.append(output)
        increased.append(changes)
    return edited, increased, len(targets)


def run(batch, edge=None):
    baseline = json.loads(original.TABLE.read_bytes())
    plan = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))
    archive = batch / ARCHIVE
    rows = {
        r["case"]: r for r in read_lines(archive / "pairs.private.jsonl", PAIRS_SHA)
    }
    cases = plan["assignment"]["cases"]
    roster = read_lines(batch / "analysis/roster.jsonl", ROSTER)
    families = {r["task_id"]: r["family"] for r in roster}
    check(
        len(roster) == len(families) == len(rows) and families.keys() == rows.keys(),
        "Family roster differs",
    )
    check(
        len(rows) == len(cases) == 219 and {c["id"] for c in cases} == rows.keys(),
        "Formal roster differs",
    )
    reached = sum(r["state"] == "paired" for r in rows.values())
    check(reached == 190, "Geometry denominator differs")
    cards = {}
    phases = {phase: [] for phase in original.PHASES}
    for case in cases:
        task, fid, size = (case[k] for k in ("id", "file_id", "size"))
        record = rows[task]
        if record["state"] != "paired":
            continue
        check(digest(task.encode()) == fid, "Case file identifier differs")
        for phase in original.PHASES:
            hashes = [record[key][phase + "_sha"] for key in ("l4", "program_geometry")]
            if not all(hashes):
                continue
            paths = [
                batch / "live" / fid / "L4" / (phase + "_native.a2ui.jsonl"),
                archive / f"{task}_{phase}_native.jsonl",
            ]
            raws = [verified(p, h) for p, h in zip(paths, hashes, strict=True)]
            equals, increases, n = equalize(raws)
            item = {"task": task, "increased": increases, "text_count": n}
            for kind, outputs in (("original", raws), ("equalized", equals)):
                keys = []
                for raw in outputs:
                    key = f"{size}-{digest(raw)}"
                    cards.setdefault(key, {"key": key, "size": size, "a2ui": raw})
                    keys.append(key)
                item[kind] = keys
            phases[phase].append(item)
    check(
        len(phases["first"]) == len(phases["final"]) == 152
        and [r["task"] for r in phases["first"]]
        == [r["task"] for r in phases["final"]],
        "Expected the same published 152 pairs on both checkpoints",
    )
    inputs = [cards[k] for k in sorted(cards)]
    measurements = browser.measure_cards(inputs, edge=edge, scratch=batch)
    check(
        [m["key"] for m in measurements] == sorted(cards)
        and all(
            original.measured(m)
            and m["expected_text_nodes"] == m["measured_text_nodes"]
            and not m["caller_canvas_differs"]
            for m in measurements
        ),
        "Incomplete paired measurements or mismatched canvas",
    )
    check(
        all(
            m["browser_version"] == baseline["browser_version"]
            and m["browser_runtime"] in baseline["runtime"]
            and m["renderer_blob"] == baseline["renderer_blob"]
            for m in measurements
        ),
        "Renderer differs from original",
    )
    by_key = {m["key"]: m for m in measurements}
    report = {}
    for phase, items in phases.items():
        result = {
            "paired": len(items),
            "text_nodes_per_side": sum(r["text_count"] for r in items),
        }
        result["increases"] = {
            side: {
                "nodes": sum(r["increased"][i] for r in items),
                "cards": sum(bool(r["increased"][i]) for r in items),
            }
            for i, side in enumerate(original.SIDES)
        }
        subset = [
            {"task_id": item["task"], "family_id": families[item["task"]]}
            for item in items
        ]
        result["comparable_families"] = len({r["family_id"] for r in subset})
        result["horizontal_overflow_model_minus_program"] = {}
        for kind in ("original", "equalized"):
            flags = [
                (original.flags(by_key[a]), original.flags(by_key[b]))
                for a, b in (r[kind] for r in items)
            ]
            check(
                all(
                    by_key[key]["measured_text_nodes"] == r["text_count"]
                    for r in items
                    for key in r[kind]
                ),
                "A declared Text did not reach measured DOM",
            )
            result[kind] = {
                metric: original.pair_cells((a[metric], b[metric]) for a, b in flags)
                for metric in flags[0][0]
            }
            # A/B pass means no horizontal overflow, so B - A is model
            # overflow minus program overflow, retaining the paired sign.
            decisions = [
                {
                    "task_id": r["task_id"],
                    "A": "fail" if a["any_horizontal_text_overflow"] else "pass",
                    "B": "fail" if b["any_horizontal_text_overflow"] else "pass",
                }
                for r, (a, b) in zip(subset, flags, strict=True)
            ]
            paired = analyze(subset, decisions)
            cells = result[kind]["any_horizontal_text_overflow"]
            net = cells["model_only"] - cells["program_only"]
            check(
                paired["complete_pairs"] == len(items)
                and paired["all_assigned_point_difference"] == net / len(items)
                and paired["paired_cluster_percentile_ci95"] is not None,
                "Incorrect paired uncertainty denominator or direction",
            )
            result["horizontal_overflow_model_minus_program"][kind] = {
                "net_cards": net,
                "difference_rate": net / len(items),
                "paired_cluster_percentile_ci95_rate": paired[
                    "paired_cluster_percentile_ci95"
                ],
            }
        check(
            result["original"] == baseline["phases"][phase]["paired_measured_flags"],
            "Original paired results changed",
        )
        result["within_side_horizontal_overflow"] = {}
        for i, side in enumerate(original.SIDES):
            changes = Counter(
                tuple(
                    by_key[r[k][i]]["clipped_text_nodes"] > 0
                    for k in ("original", "equalized")
                )
                for r in items
            )
            result["within_side_horizontal_overflow"][side] = {
                "both": changes[True, True],
                "original_only": changes[True, False],
                "equalized_only": changes[False, True],
                "neither": changes[False, False],
            }
        report[phase] = result
    return {
        "schema": "fixed-tree-browser-equal-text-sizes-v1",
        "pair_registry_sha256": PAIRS_SHA,
        "original_aggregate_sha256": digest(encode(baseline)),
        "assigned": len(cases),
        "reached_geometry": reached,
        "both_emitted_and_measured": 152,
        "uncertainty": {
            "roster_sha256": ROSTER,
            "draws": N_BOOT,
            "seed": SEED,
            "method": "Descriptive conditional interval for model minus program overflow rate. Resample whole registered families with replacement, retaining all comparable tasks and both sides from each chosen family; denominator is the number of sampled tasks. Two-sided percentile cuts 2.5% and 97.5% (inclusive type 7).",
        },
        "unique_canvas_artifacts_measured": len(measurements),
        "renderer_blob": baseline["renderer_blob"],
        "browser_version": baseline["browser_version"],
        "runtime": baseline["runtime"],
        "design": "Post-hoc sizing sensitivity on paired emitted originals. The two outputs have the same node sequence, roles, content, bindings, data and handlers. For each matching Text ID set both sizes to their original maximum; all other declared attributes, including boxes, weight, line height, styling and spacing, stay fixed on their own side. No new generation, geometry reallocation, repair or native observation.",
        "metric": "On the 152 paired outputs, count a card once per metric if any Text box extends beyond its declared card by more than four rounded CSS pixels or its horizontal scrollWidth exceeds clientWidth by more than four CSS pixels. Button labels, vertical glyph clipping, independent preference and native delivery are unassessed.",
        "phases": report,
        "private_measurements_sha256": digest(encode(measurements)),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal_root", type=Path)
    parser.add_argument("--edge", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    answer = run(args.formal_root.resolve(), args.edge)
    if args.output:
        write_once(args.output, encode(answer))
    else:
        check(
            answer == json.loads(TABLE.read_bytes()),
            "Published equal-size measurement differs",
        )
    print("Verified both checkpoints on the same 152 paired cards.")
