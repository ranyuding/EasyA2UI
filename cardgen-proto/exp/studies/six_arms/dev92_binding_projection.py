"""Offline DEV92 equivalence of pointer and normalized dot bindings under single-path updates."""

import argparse
import copy
import json
import re
from collections import Counter
from pathlib import Path, PureWindowsPath

from . import emit_fidelity, native_compatibility, selected_bindings
from .dev92_visual_pairs import load_pairs
from .harness_v2 import program_stages
from .packing_projection.dev8_capacity_bounds import verified
from .reference_content import surface_data

SEAT_INDEX = "841bdac7114bd604ed3904ade21c8d84a73c49f85ad65929a8809d1f80649670"
STEP = re.compile(r"\.([a-zA-Z_][a-zA-Z_0-9]*)|\[(0|[1-9][0-9]*)\]")
QUOTED = re.compile(r"'([^'\\]*)'")
DOT_ROOT = "$__dataModel"


def dot_tokens(value):
    """Parse the emitted dot grammar without calling the producer's token conversion."""
    if not isinstance(value, str) or not (
        value.startswith("{{ ") and value.endswith(" }}")
    ):
        raise ValueError("Invalid normalized expression")
    expr = value[3:-3]
    result = []
    while expr:
        quoted = QUOTED.match(expr)
        if quoted:
            result.append(("text", quoted[1]))
            expr = expr[quoted.end() :]
        elif expr.startswith(DOT_ROOT):
            expr = expr[len(DOT_ROOT) :]
            steps = []
            while match := STEP.match(expr):
                steps.append(match[1] if match[1] is not None else int(match[2]))
                expr = expr[match.end() :]
            if not steps:
                raise ValueError("Missing normalized path")
            result.append(("steps", tuple(steps)))
        else:
            raise ValueError("Unsupported normalized token")
        if not expr:
            break
        if not expr.startswith(" + ") or not expr[3:]:
            raise ValueError("Missing normalized operand")
        expr = expr[3:]
    if not result:
        raise ValueError("Empty normalized expression")
    return result


def display(parts, data):
    out = []
    for kind, value in parts:
        if kind == "text":
            out.append(value)
        elif kind == "path":
            out.append(program_stages._sample(data, value))
        else:
            current = data
            for step in value:
                if (isinstance(step, int) and isinstance(current, list)) or (
                    isinstance(step, str) and isinstance(current, dict)
                ):
                    current = current[step]
                else:
                    raise TypeError("Wrong container for normalized member/index")
            out.append(program_stages._sample({"v": current}, "/v"))
    return "".join(out)


def dependencies(parts):
    return {
        value if kind == "path" else "/" + "/".join(map(str, value))
        for kind, value in parts
        if kind != "text"
    }


def change_one(data, path):
    updated = copy.deepcopy(data)
    parent = updated
    parts = [p.replace("~1", "/").replace("~0", "~") for p in path[1:].split("/")]
    for i, item in enumerate(parts):
        key = int(item) if isinstance(parent, list) else item
        original = parent[key]
        if i + 1 < len(parts):
            parent = original
            continue
        if isinstance(original, bool):
            new = not original
        elif isinstance(original, str):
            new = original + "测"
        else:
            new = -original if original else type(original)(1)
        if type(original) is not type(new) or new == original:
            raise ValueError("Failed to generate a distinct scalar of the same type")
        parent[key] = new
    return updated


def inspect(raw, *, allow_joined_paths=False):
    normalized, changes = native_compatibility.normalize(
        raw, dot_bindings=True, allow_joined_paths=allow_joined_paths
    )
    graph, data, _ = surface_data(raw)
    new_graph, _, _ = surface_data(normalized)
    original_messages = [json.loads(l) for l in raw.splitlines()]
    restored = [json.loads(l) for l in normalized.splitlines()]
    nodes = restored[1]["updateComponents"]["components"]
    counters = Counter(cards=1, unresolved_original_controls=0)
    carriers = []
    for old, new, restored_node in zip(
        graph["components"], new_graph["components"], nodes, strict=True
    ):
        field = selected_bindings.TEXT_FIELDS.get(old["component"])
        if field is None:
            continue
        counters["display_controls"] += 1
        a, b = old[field], new[field]
        changed = a != b
        if changed:
            if old["component"] != "Text":
                raise ValueError("Unexpected rewritten component")
            restored_node[field] = a
            counters["rewritten_controls"] += 1
        original_paths = selected_bindings._dependencies(a)
        if original_paths is None:
            if changed:
                raise ValueError("Unresolved original expression was modified")
            counters["unresolved_original_controls"] += 1
            continue
        before = emit_fidelity.tokens(a)
        after = dot_tokens(b) if changed else before
        counters["reference_set_mismatches"] += dependencies(after) != original_paths
        if original_paths:
            counters["dynamic_controls"] += 1
        carriers.append((before, after, original_paths, changed))
    if (
        json.dumps(restored, sort_keys=True)
        != json.dumps(original_messages, sort_keys=True)
        or changes.get("dot_binding", 0) != counters["rewritten_controls"]
    ):
        raise ValueError("Unexpected change outside the identified Text expressions")
    affected = set().union(*(refs for _, _, refs, _ in carriers))
    changed_paths = set().union(*(refs for _, _, refs, changed in carriers if changed))
    counters.update(
        cards_with_rewrite=bool(changed_paths),
        source_paths=len(affected),
        rewritten_paths=len(changed_paths),
        first_frame_comparisons=len(carriers),
    )
    first = [(display(a, data), display(b, data)) for a, b, _, _ in carriers]
    counters["first_frame_value_mismatches"] += sum(a != b for a, b in first)
    for path in sorted(affected):
        updated = change_one(data, path)
        for (before, after, refs, changed), (old_a, old_b) in zip(
            carriers, first, strict=True
        ):
            a = display(before, updated)
            b = display(after, updated)
            counters["post_update_comparisons"] += 1
            counters["post_update_value_mismatches"] += a != b
            expected_change = path in refs
            counters["wrong_change_pattern"] += (a != old_a) != expected_change or (
                b != old_b
            ) != expected_change
            if changed and expected_change:
                counters["rewritten_control_targeted_updates"] += 1
    return counters


def study(vault):
    vault = Path(vault)
    root = vault / "layout_4arm_dev92_20261201"
    rows = json.loads(
        verified(
            vault / "dev92_offline_web_geometry_20261201/seat_index.private.json",
            SEAT_INDEX,
        )
    )
    tasks = {r["task"] for r in rows}
    if (
        len(tasks) != 92
        or len(rows) != 368
        or {(r["task"], r["arm"]) for r in rows}
        != {(task, arm) for task in tasks for arm in ("L5", "L5b", "L5c", "L6")}
    ):
        raise ValueError("Unexpected development roster")
    original = {}
    for r in rows:
        if r["status"] != "pass":
            if r["key"] or r["source"]:
                raise ValueError("Non-passing seat includes an artifact")
            continue
        size, digest = r["key"].split(":")
        rel = PureWindowsPath(r["source"])
        if (
            size not in ("2x2", "2x4")
            or rel.drive
            or rel.is_absolute()
            or ".." in rel.parts
        ):
            raise ValueError("Unexpected artifact identity")
        original[r["key"]] = verified(root.joinpath(*rel.parts), digest)
    pairs, cards = load_pairs(vault)
    paired = {k: v["a2ui"] for k, v in cards.items()}
    if any(original[k] != paired[k] for k in original.keys() & paired.keys()):
        raise ValueError("Shared artifact mismatch")
    results = {k: inspect(raw) for k, raw in (original | paired).items()}

    def total(keys):
        acc = Counter()
        for k in keys:
            acc.update(results[k])
        return dict(sorted(acc.items()))

    states = Counter(r["status"] for r in rows)
    return {
        "roster": 92,
        "four_arm_seats": len(rows),
        "four_arm_verdicts": dict(sorted(states.items())),
        "model_program_pairs": len(pairs),
        "shared_distinct_artifacts": len(original.keys() & paired.keys()),
        "original_four_arms": total(original),
        "later_paired_artifacts": total(paired),
        "distinct_union": total(results),
        "scope": "One same-type scalar change per referenced path with the component tree fixed. Offline expression projection only.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = study(args.vault)
    text = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            out.write(text)
    else:
        print(text, end="")
