"""Post-hoc capacity certificate for one original 2x4 development case.

For a gap g, extend every leaf box (w,h) to (w+g,h+g). In a Row, extended
widths add and child heights are bounded by the extended parent's height.
In a Column, heights add and widths are bounded instead. Induction gives
sum(minimum extended leaf areas) <= (inner_width+g)*(inner_height+g)
for every Row/Column tree. Relaxing order, owners and the width allocator
can only make fitting easier. An exclusion therefore also covers the
original, more restricted trees with the same text, roles and metrics.
"""

import argparse
import json
from pathlib import Path

from .. import dev10_packing_supplement as pilot
from ..fixed_content_repeats import check
from . import dev8_capacity_bounds as bounds


def minimum_area_box(states, gap):
    return min(((w + gap * bounds.Q) * (h + gap), w, h) for w, h in states)


def area_summary(rows, width, height, padding, gap):
    """All widths and areas carry one factor Q; all heights are integral vp."""
    check(
        all(type(x) is int and x >= 0 for x in (width, height, padding, gap)),
        "Geometry must use nonnegative integer vp",
    )
    inner_w = width - 2 * padding
    inner_h = height - 2 * padding
    check(inner_w > 0 and inner_h > 0 and rows, "Empty canvas or leaf set")
    width_units = (inner_w + gap) * bounds.Q
    for leaf in rows:
        w, h = leaf["width_units_at_minimum"], leaf["height_vp_at_minimum"]
        check(
            type(w) is int and type(h) is int and 0 < w <= inner_w * bounds.Q and h > 0,
            "Invalid minimum-area box",
        )
        check(
            (w + gap * bounds.Q) * (h + gap) == leaf["min_extended_area_units"],
            "Wrong leaf area",
        )
    total = sum(leaf["min_extended_area_units"] for leaf in rows)
    allowed = width_units * (inner_h + gap)
    # ceil(total / width) is a necessary height because the engine uses
    # integer line metrics, gap and padding for every Row or Column.
    inner_bound = (total + width_units - 1) // width_units - gap
    return {
        "minimum_combined_extended_area_units": total,
        "available_extended_area_units": allowed,
        "minimum_combined_extended_area_vp2": total / bounds.Q,
        "available_extended_area_vp2": allowed / bounds.Q,
        "inner_height_lower_vp": inner_bound,
        "outer_height_lower_vp": 2 * padding + inner_bound,
        "excluded_by_area": total > allowed,
    }


def build(root, staged):
    # Select the declared case from the existing pinned dev10 roster. No new planning.
    index = pilot.read(root / "planning/index.json", pilot.PINS["planning/index.json"])
    (task,) = [
        r["task_id"] for r in index["rows"] if r["index"] == 5 and r["size"] == "2x4"
    ]
    sub = root / "supplement_v2"
    paired = pilot.read(
        sub / "paired_index.json", pilot.PINS["supplement_v2/paired_index.json"]
    )
    name = Path("paired_baseline", "L5c", task, "result.json")
    (entry,) = [
        e
        for e in paired["results"]
        if e["receipt"].replace("\\", "/") == name.as_posix()
    ]
    case = pilot.read(sub / name, entry["sha256"])
    check(
        case["task"] == task and case["arm"] == "L5c" and case["strict_upstream"],
        "Unregistered case",
    )
    origin = root / "planning/cases" / task
    content = pilot.read(origin / "content.json", case["content_sha256"])
    bounds.verified(origin / "selected_source.json", case["source_sha256"])
    pilot.source_files(root, pilot.TRIAL_FILES, pilot.TRIAL_SHA)
    pilot.source_files(staged, pilot.STAGED_FILES, pilot.STAGED_SHA)
    stage = bounds.load_stage(staged / "harness_v2/program_stages.py")
    entries, actions = stage._index(content)
    check(
        len(content["items"]) == 12
        and not actions
        and all(i.get("entity") for i in content["items"]),
        "Expected twelve owner-bound facts, with no actions",
    )
    width, height = stage._canvas(content["size"])
    check((width, height) == (300, 150), "Changed canvas")
    leaves = []
    for ref, item in entries.items():
        node = {"kind": "text", "ref": ref}
        text = stage._leaf_text(node, entries)
        check(
            all(
                fragment in text
                for fragment in (
                    item.get("label", ""),
                    item["text"],
                    item.get("unit", ""),
                )
            ),
            "Display text lost label, value or unit",
        )
        size, weight = stage._font_style(node, entries, False)
        # Permit every possible nonempty line, even more than the renderer would allow.
        # The measured glyphs and greedy-wrap breakpoints remain the frozen renderer's.
        states = bounds.leaf_boxes(
            stage, node, entries, width - 2 * bounds.PAD, size * (len(text) + 1)
        )
        area, w, h = minimum_area_box(states, bounds.GAP)
        leaves.append(
            {
                "role": item["role"],
                "size_fp": size,
                "weight": weight,
                "width_units_at_minimum": w,
                "height_vp_at_minimum": h,
                "min_extended_area_units": area,
            }
        )
    return {
        "scope": "One post-hoc original development case, standard common-endpoint metrics; fixed label, value, unit and role for each text leaf.",
        "canvas_vp": [width, height],
        "outer_padding_vp": bounds.PAD,
        "gap_vp": bounds.GAP,
        "width_units_per_vp": bounds.Q,
        "area_units_per_vp2": bounds.Q,
        "relaxation": "Any leaf width inside the canvas, any number of natural wraps including the title, arbitrary order and owner interleaving, every Row/Column tree.",
        "anonymous_leaves": leaves,
        "area_certificate": area_summary(leaves, width, height, bounds.PAD, bounds.GAP),
    }


def verify_table(table):
    leaves = table["anonymous_leaves"]
    check(
        table["width_units_per_vp"] == table["area_units_per_vp2"] == bounds.Q
        and len(leaves) == 13,
        "Unexpected units or leaf count",
    )
    check(
        table["area_certificate"]
        == area_summary(
            leaves, *table["canvas_vp"], table["outer_padding_vp"], table["gap_vp"]
        ),
        "Published capacity certificate differs",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--table", required=True, type=Path)
    p.add_argument("--pilot", type=Path)
    p.add_argument("--staged", type=Path)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    check(bool(a.pilot) == bool(a.staged), "Supply both archives")
    if a.pilot:
        full = build(a.pilot, a.staged)
        if a.write:
            bounds.save_once(a.table, full)
        check(
            full == pilot.read(a.table),
            "Published leaf metrics differ from frozen sources",
        )
    else:
        check(not a.write, "Writing requires the original private archives")
    data = pilot.read(a.table)
    verify_table(data)
    print(json.dumps(data["area_certificate"], indent=2))


if __name__ == "__main__":
    main()
