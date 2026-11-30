"""Keep each entity's facts and actions contiguous in one subtree.

Widths are optimistic until a witness's bare tree is submitted to pilot.fit.
One representative per Pareto extent is enough for a capacity exclusion.
Rejecting such representatives at the actual allocator cannot prove exclusion.
"""

import argparse
import hashlib
import importlib.util
import json
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

if __package__:
    from . import dev8_capacity_bounds as base
else:
    import dev8_capacity_bounds as base


def frontier(candidates, width, height):
    by_width = {}
    for w, h, tree in candidates:
        if w <= width and h <= height and (w not in by_width or h < by_width[w][0]):
            by_width[w] = h, tree
    result = []
    for w, (h, tree) in sorted(by_width.items()):
        if not result or h < result[-1][1]:
            result.append((w, h, tree))
    return tuple(result)


def join(left, right):
    for w1, h1, t1 in left:
        for w2, h2, t2 in right:
            yield max(w1, w2), h1 + base.GAP + h2, ("column", t1, t2)
            yield w1 + base.GAP * base.Q + w2, max(h1, h2), ("row", t1, t2)


def any_order(fronts, width, height):
    @lru_cache(None)
    def subset(mask):
        if mask.bit_count() == 1:
            return fronts[mask.bit_length() - 1]
        best = []
        left = (mask - 1) & mask
        while left:
            right = mask ^ left
            if left < right:
                best.extend(frontier(join(subset(left), subset(right)), width, height))
            left = (left - 1) & mask
        return frontier(best, width, height)

    return subset((1 << len(fronts)) - 1)


def bare_tree(tree, refs):
    kind = tree[0]
    if kind == "leaf":
        return refs[tree[1]]
    return {
        "kind": kind,
        "children": [bare_tree(tree[1], refs), bare_tree(tree[2], refs)],
    }


def owner_fronts(content, leaves, width, height):
    entities = {i["id"]: i["entity"] for i in content["items"] + content["actions"]}
    if not all(entities.values()):
        raise ValueError(
            "Every non-title leaf must have an explicit entity in this extension"
        )
    groups = defaultdict(list)
    for leaf in leaves:
        ref = leaf["ref"]
        states = tuple(
            (w, h, ("leaf", ref, w, h))
            for w, h in leaf["frontier_units"]
            if h <= height
        )
        if ref == "title":
            title = states
        else:
            groups[entities[ref]].append(states)
    blocks = [any_order(group, width, height) for group in groups.values()]
    free = any_order([title, *blocks], width, height)
    body = any_order(blocks, width, height)
    title_lane = frontier(
        (box for box in join(title, body) if box[2][0] == "column"), width, height
    )
    return free, title_lane


def breaks(tree, entries, refs, stage):
    if tree[0] != "leaf":
        return breaks(tree[1], entries, refs, stage) + breaks(
            tree[2], entries, refs, stage
        )
    _, ref, units, _ = tree
    node = refs[ref]
    size, weight = stage._font_style(node, entries, False)
    text = stage._leaf_text(node, entries)
    width = units / base.Q - 4 - (12 if node["kind"] == "button" else 0)
    font = stage._measure()._font(size, weight >= 600)
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for char in paragraph:
            if line and font.getlength(line + char) / 4 > width:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    return [{"ref": ref, "sample_lines_at_witness_width": lines}]


def run(certificates, shared, common, pilot_file):
    reg = json.loads(
        base.verified(common / "registration-v2.private.json", base.REGISTRATION)
    )
    base.verified(pilot_file, reg["source_pins"]["pilot"])
    sys.path.insert(0, str(pilot_file.parent))
    spec = importlib.util.spec_from_file_location(
        "dev8_capacity_frozen_pilot", pilot_file
    )
    pilot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pilot)
    base.verified(Path(pilot.stage.__file__), reg["source_pins"]["program_stages"])
    base.verified(pilot.stage.SNAPSHOT / "measure.py", base.MEASURE)
    base.verified(pilot.stage.REGULAR, base.REGULAR)
    base.verified(pilot.stage.BOLD, base.BOLD)
    records = json.loads(certificates.read_bytes())
    if [r["case"] for r in records] != reg["cases"]:
        raise ValueError("Certificates do not match registration")
    private, public = [], []
    for r in records:
        c = r["case"]
        folder = shared / "cases" / c["task_id"] / "shared"
        content = json.loads(
            base.verified(folder / "content.json", c["content_sha256"])
        )
        source = json.loads(
            base.verified(folder / "selected_source.json", c["selected_source_sha256"])
        )
        width, height = pilot.stage._canvas(c["size"])
        entries, actions = pilot.stage._index(content)
        refs = {
            k: {"kind": "button" if k in actions else "text", "ref": k} for k in entries
        }
        states = [
            base.leaf_boxes(pilot.stage, leaf, entries, width - 2 * base.PAD, height)
            for leaf in refs.values()
        ]
        recomputed = base.capacity(tuple(states), width, height)
        if recomputed != r["bounds"] or len(r["leaves"]) != len(refs):
            raise ValueError("Original bound does not reproduce")
        for n, expected, recorded in zip(
            refs.values(), states, r["leaves"], strict=True
        ):
            if (n["ref"], n["kind"], expected) != (
                recorded["ref"],
                recorded["kind"],
                tuple(map(tuple, recorded["frontier_units"])),
            ):
                raise ValueError("Original leaf frontier does not reproduce")
        row = {
            "size": c["size"],
            "leaves": len(refs),
            "excluded_by_free_bound": recomputed["free_excluded"],
        }
        detail = {"task": c["task_id"], "witnesses": {}}
        if not recomputed["free_excluded"]:
            alternatives = owner_fronts(
                content,
                r["leaves"],
                (width - 2 * base.PAD) * base.Q,
                height - 2 * base.PAD,
            )
            for name, options in zip(
                ("owner_blocks", "owner_blocks_title_alone"), alternatives, strict=True
            ):
                if not options:
                    row[name] = None
                    continue
                # Replay exactly the minimum-height witness; retain measured widths
                # only for analysis. The actual endpoint must choose its own widths.
                _, h, witness = min(options, key=lambda t: (t[1], t[0]))
                tree = {"root": bare_tree(witness, refs)}
                info = {
                    "bare_tree": tree,
                    "optimistic_box_tree": witness,
                    "wraps": breaks(witness, entries, refs, pilot.stage),
                }
                try:
                    native = pilot.fit(tree, content, source)
                except (ValueError, RuntimeError) as exc:
                    info["reference_exit"] = str(exc)
                    passed = False
                else:
                    raw = pilot.native_bytes(native)
                    info["native_sha256"] = hashlib.sha256(raw).hexdigest()
                    info["native_utf8"] = raw.decode("utf8")
                    passed = True
                row[name] = {
                    "min_height_vp": h + 2 * base.PAD,
                    "witness_passes_original_endpoint": passed,
                }
                detail["witnesses"][name] = info
        private.append(detail)
        public.append(row)
    return private, {
        "scope": "same 8 development cases; descriptive witness replays only",
        "conditions": "Each non-title entity is a connected block including its own actions. Item roles keep original fonts.",
        "null_when_checked": "no relaxed block layout at 150vp",
        "cases": public,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for x in ("certificates", "common", "shared", "pilot", "private-out", "public-out"):
        p.add_argument("--" + x, type=Path, required=True)
    a = p.parse_args()
    private, public = run(a.certificates, a.shared, a.common, a.pilot)
    base.save_once(a.private_out, private)
    base.save_once(a.public_out, public)


if __name__ == "__main__":
    main()
