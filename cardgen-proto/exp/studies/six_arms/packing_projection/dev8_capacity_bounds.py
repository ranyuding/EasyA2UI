"""Development-only capacity certificates for the frozen common Row/Column endpoint.

The 37-card method enumerates all greedy-wrap changes at substring advances.
Here the canvas is per case and leaf heights come from the pinned endpoint itself.
The subset DP permits every binary Row/Column partition, arbitrary child widths,
unlimited depth and arbitrary order. Any n-ary layout can be reassociated this
way without changing its gap count. Feasibility in the relaxation does not
prove feasibility with the actual width allocator, ownership or native gates.
"""

import argparse
import hashlib
import importlib.util
import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

Q = 256  # 64 FreeType units/px, with the actual font measured at 4x.
GAP = 4
PAD = 10
REGISTRATION = "3242ae93677e4fadc0e140104bfe2a6a131f21af7419089087459be334714636"
MEASURE = "c5ebc7d13c94a73f2e48af6df51a045b8dd8b61c68a40c2dfc0ec69e16526f17"
REGULAR = "297b088424be212207df2ce8b98e335468b782aa6b96832af0b8b773d711e2b1"
BOLD = "43a424b85e47fb53a17b3b32026a71801f86f8e022ca6798d186b47d39fa5f01"
SOURCE37 = "93b855c213ac1f0a623b98d1dc50cabcce0548877d660c5c4938d5b43cefa222"


def verified(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Custody hash mismatch: {path.name}")
    return raw


def load_stage(path):
    spec = importlib.util.spec_from_file_location("dev8_capacity_stage", path)
    stage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stage)
    verified(stage.SNAPSHOT / "measure.py", MEASURE)
    verified(stage.REGULAR, REGULAR)
    verified(stage.BOLD, BOLD)
    return stage


def pareto(boxes):
    best = {}
    for w, h in boxes:
        if w not in best or h < best[w]:
            best[w] = h
    out = []
    for w, h in sorted(best.items()):
        if not out or h < out[-1][1]:
            out.append((w, h))
    return tuple(out)


def leaf_boxes(stage, node, entries, width, canvas_height, *, minimum_width=0):
    text = stage._leaf_text(node, entries)
    size, weight = stage._font_style(node, entries, False)
    button = node["kind"] == "button"
    inset = 12 if button else 0
    oracle = stage._measure()
    err = stage._module("measure", stage.SNAPSHOT / "measure.py").CapacityError
    font = oracle._font(size, weight >= 600)
    widths = {0}
    for line in text.split("\n"):
        for start in range(len(line)):
            for end in range(start + 1, len(line) + 1):
                units = font.getlength(line[start:end]) * 64
                if units != int(units):
                    raise ValueError("Unexpected advance quantum")
                widths.add(int(units))
    if max(widths) == 0:
        raise ValueError(
            "Zero-ink-only leaf requires a strict-width boundary treatment"
        )
    options = []
    minimum = round(minimum_width * Q)
    for advance in widths:
        w = advance + (4 + inset) * Q
        if w < minimum or w > width * Q:
            continue
        try:
            m = oracle.text(
                text,
                w / Q - inset,
                size,
                bold=weight >= 600,
                max_lines=1 if button else max(1, int(canvas_height / size)),
                line_height=1.3,
            )
        except err:
            continue
        options.append((w, max(30, m.height + 6) if button else m.height))
    return pareto(options)


def combinations(left, right, width, height):
    for aw, ah in left:
        for bw, bh in right:
            col_h = ah + GAP + bh
            if col_h <= height:
                yield max(aw, bw), col_h
            row_w = aw + GAP * Q + bw
            if row_w <= width:
                yield row_w, max(ah, bh)


def area_height(leaves, width):
    """Extend each box by one gap on its bottom and right before summing area.

    For a row or column the extended child boxes fit inside the extended parent,
    including its outermost gap. Leaf minima therefore give a lower bound for
    every slicing tree, even when different leaves use different line counts.
    """
    if any(not states for states in leaves):
        return None
    area = sum(min((w + GAP * Q) * (h + GAP) for w, h in states) for states in leaves)
    return (area + width + GAP * Q - 1) // (width + GAP * Q) - GAP


def capacity(leaves, canvas_width, canvas_height):
    # The first leaf is the title; subsequent leaves follow the frozen input.
    width = (canvas_width - 2 * PAD) * Q
    available = canvas_height - 2 * PAD
    if not leaves:
        raise ValueError("A capacity certificate needs at least one leaf")
    leaves = tuple(pareto((w, h) for w, h in states if w <= width) for states in leaves)
    area = area_height(leaves, width)

    @lru_cache(None)
    def ordered(start, end):
        if end == start + 1:
            return leaves[start]
        return pareto(
            box
            for cut in range(start + 1, end)
            for box in combinations(
                ordered(start, cut), ordered(cut, end), width, float("inf")
            )
        )

    @lru_cache(None)
    def free(indices, height):
        # Identical frontiers may swap identities geometrically. Keep their
        # multiplicities; never merge their content or count them only once.
        states = tuple(shapes[i] for i in indices)
        lower = area_height(states, width)
        if lower is None or lower > height:
            return ()
        if len(indices) == 1:
            return tuple((w, h) for w, h in states[0] if h <= height)
        candidates = []
        seen = set()
        # Fix index 0 on the left to skip mirror splits.
        for mask in range(1, (1 << len(indices)) - 1, 2):
            left = tuple(x for i, x in enumerate(indices) if mask & (1 << i))
            right = tuple(x for i, x in enumerate(indices) if not mask & (1 << i))
            key = tuple(sorted((left, right)))
            if key in seen:
                continue
            seen.add(key)
            candidates.extend(
                combinations(free(left, height), free(right, height), width, height)
            )
        return pareto(candidates)

    def minimum(boxes):
        return min((h + 2 * PAD for _, h in boxes), default=None)

    shapes = tuple(sorted(set(leaves)))
    ids = tuple(shapes.index(states) for states in leaves)
    all_ids = tuple(sorted(ids))
    fixed_min = minimum(ordered(0, len(ids)))
    # Already-feasible ordered layouts bound the unrestricted search from above.
    budget = available if fixed_min is None else min(available, fixed_min - 2 * PAD)
    free_min = minimum(free(all_ids, budget))
    if len(leaves) == 1:
        title_min = free_min
    elif leaves[0]:
        head = min(h for _, h in leaves[0])
        body = free(tuple(sorted(ids[1:])), available - head - GAP)
        title_min = min((2 * PAD + head + GAP + h for _, h in body), default=None)
    else:
        title_min = None
    return {
        "area_lower_vp": None if area is None else area + 2 * PAD,
        "free_min_if_fits_vp": free_min,
        "title_own_row_min_if_fits_vp": title_min,
        "input_order_min_vp": fixed_min,
        "free_excluded": free_min is None,
        "title_own_row_excluded": title_min is None,
        "input_order_excluded": fixed_min is None or fixed_min > canvas_height,
    }


def run(common, shared, stage_file):
    reg = json.loads(verified(common / "registration-v2.private.json", REGISTRATION))
    verified(stage_file, reg["source_pins"]["program_stages"])
    stage = load_stage(stage_file)
    if len(reg["cases"]) != 8 or len({c["task_id"] for c in reg["cases"]}) != 8:
        raise ValueError("Expected eight distinct registered cases")
    private = []
    for case in reg["cases"]:
        tid = case["task_id"]
        source = shared / "cases" / tid / "shared"
        content = json.loads(verified(source / "content.json", case["content_sha256"]))
        verified(source / "selected_source.json", case["selected_source_sha256"])
        if content["size"] != case["size"]:
            raise ValueError("Mismatched canvas")
        entries, actions = stage._index(content)
        leaves = [
            {"kind": "button" if ref in actions else "text", "ref": ref}
            for ref in entries
        ]
        if leaves[0]["ref"] != "title" or not any(
            stage._font_style(n, entries, False) != stage._font_style(n, entries, True)
            for n in leaves
        ):
            raise ValueError("Title or standard-font assumption does not apply")
        w, h = stage._canvas(case["size"])
        boxes = tuple(leaf_boxes(stage, n, entries, w - 2 * PAD, h) for n in leaves)
        bounds = capacity(boxes, w, h)
        observed = []
        for arm in ("L5", "L6"):
            folder = common / "cases" / tid / arm
            result = json.loads((folder / "result.json").read_bytes())
            if any(
                result[k] != case[k]
                for k in ("task_id", "size", "content_sha256", "selected_source_sha256")
            ):
                raise ValueError("Result is from a different registered case")
            if result["passed"]:
                verified(folder / "native.jsonl", result["native_sha256"])
                observed.append(arm)
        if bounds["free_excluded"] and observed:
            raise ValueError("Capacity assertion contradicted by emitted artifact")
        private.append(
            {
                "case": case,
                "leaves": [
                    dict(**node, frontier_units=states)
                    for node, states in zip(leaves, boxes, strict=True)
                ],
                "accepted_arms": observed,
                "bounds": bounds,
            }
        )
    counts = {
        k: sum(row["bounds"][k] for row in private)
        for k in (
            "free_excluded",
            "title_own_row_excluded",
            "input_order_excluded",
        )
    }
    rows = []
    for row in private:
        case = row["case"]
        rows.append(dict(size=case["size"], leaves=len(row["leaves"]), **row["bounds"]))
    rows.sort(
        key=lambda r: (
            r["size"],
            r["leaves"],
            r["input_order_min_vp"] or 0,
            r["area_lower_vp"] or 0,
        )
    )
    public = {
        "scope": "8 registered development tasks; frozen reference geometry; 150vp height",
        "width_unit": "1/256vp",
        "outer_inset_vp": PAD,
        "gap_vp": GAP,
        "null_in_fit_columns": "no relaxed Row/Column slicing fits the canvas under that constraint",
        "order": "title, frozen item order, frozen action order; title-own-row allows arbitrary body order",
        "limitation": "A liberal fit is not proof of native delivery, binding, action or visual quality.",
        "excluded_counts": counts,
        "rows": rows,
        "size_counts": dict(Counter(row["size"] for row in rows)),
        "native_pass_arms_reverified": sum(
            len(row["accepted_arms"]) for row in private
        ),
        "common_registration_sha256": REGISTRATION,
        "original_37_prover_sha256": SOURCE37,
        "standard_stage_sha256": reg["source_pins"]["program_stages"],
        "reference_measure_sha256": MEASURE,
        "regular_font_sha256": REGULAR,
        "bold_font_sha256": BOLD,
    }
    return private, public


def save_once(path, value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if raw != path.read_bytes():
            raise ValueError(f"Existing evidence differs: {path.name}")
    else:
        with path.open("xb") as handle:
            handle.write(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("common", "shared", "stage", "private-out", "public-out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    private, public = run(args.common, args.shared, args.stage)
    save_once(args.private_out, private)
    save_once(args.public_out, public)
    print(json.dumps(public["excluded_counts"]))


if __name__ == "__main__":
    main()
