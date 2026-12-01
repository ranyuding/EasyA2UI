"""Record protected-value breaks and prefer a measured no-regression layout."""

import argparse
import hashlib
import importlib.util
import json
from collections import Counter, defaultdict
from pathlib import Path

from . import dev92_visual_render as render
from . import dev92_width_pixels as pixels
from . import small_layout_scoped as reading
from . import web_geometry_browser as web
from .harness_v2 import program_stages as stage
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .portable_layout_menus import leaf_sequence

LAYOUT_ROSTER = "38db8f9964dfe8c0cfd46318407f871fc3be88b6da7ded32228cd2066125f919"
ARCHIVED_QUALIFIED = "86f87d98e84a0279447dfac3a7643fb80e326c8cc8fcce883531f7fac0a5ce7a"
ARCHIVED_WIDTH_REPLAY = (
    "45ef70a88dcbbba13efee0ffdb28e32f53d6c1ceb53403910fe879bd76d8d077"
)


def leaf_profile(text, characters, spans):
    """Treat unresolved glyph positions as unknown, never as an intact value."""
    if "".join(char for char, _ in characters) != text:
        raise ValueError("Character positions do not match displayed text")
    if any(len(rows) != 1 for char, rows in characters if not char.isspace()):
        return None
    glyphs = Counter(rows[0] for char, rows in characters if not char.isspace())
    breaks = sum(
        len({rows[0] for char, rows in characters[start:end] if not char.isspace()}) > 1
        for start, end in spans
    )
    single_glyph_column = len(glyphs) >= 3 and max(glyphs.values()) == 1
    return breaks, int(single_glyph_column), max(0, len(glyphs) - 1)


def card_profile(frame, content):
    entries, _ = stage._index(content)
    sequence = leaf_sequence(stage.program_route(content)["root"])
    profile = {}
    width, height = frame["canvas"]
    for leaf, (kind, ref) in zip(frame["leaves"], sequence, strict=True):
        if leaf["role"] != {"text": "Text", "button": "Button"}[kind]:
            raise ValueError("Browser changed the expected leaf order")
        x, y, w, h = leaf["box"]
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
            return None
        expected = stage._leaf_text({"kind": kind, "ref": ref}, entries)
        if leaf["text"] != expected:
            raise ValueError("Artifact differs from frozen content or reading order")
        if kind != "text":
            continue
        spans = reading._value_spans(expected, entries[ref], stage)
        score = leaf_profile(expected, leaf["characters"], spans)
        if score is None:
            return None
        profile[ref] = score
    return profile


def dominates(new, original):
    if new is None or new.keys() != original.keys():
        return False
    deltas = [a - b for k in original for a, b in zip(new[k], original[k], strict=True)]
    return bool(deltas) and max(deltas) <= 0 and min(deltas) < 0


def ink(vault, output, cards):
    evidence = {
        name: verified(vault / name, sha) for name, sha in pixels.PIXEL_PINS.items()
    }
    locate = {Path(name).name: name for name in evidence}
    output.mkdir()
    (output / "stage.js").write_bytes(evidence[locate["stage.js"]])
    spec = importlib.util.spec_from_file_location(
        "sealed_ink_audit", vault / locate["audit.py"]
    )
    meter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(meter)
    meter.D = output
    meter.source_program = vault / locate["measure.py"]
    template = web.legacy()
    keys = list(cards)
    prepared = [
        web.prepare(
            {"key": key, "size": key.split(":", 1)[0], "a2ui": cards[key]}, template
        )
        for key in keys
    ]
    nodes, images, runtime = meter.meter(keys, prepared)
    if runtime != json.loads(evidence[locate["summary.private.json"]])["runtime"]:
        raise ValueError("Browser pixel checker changed")
    groups = defaultdict(list)
    for leaf in nodes:
        groups[leaf["key"]].append(leaf)
    passed = {
        key: pixels.clean(groups[key], len(page[1]))
        for key, page in zip(keys, prepared, strict=True)
    }
    save_once(
        output / "receipts.private.json",
        {"runtime": runtime, "passed": passed, "images": images, "nodes": nodes},
    )
    return passed


def audit(vault, study):
    archived = vault / "dev92_alternate_width_20261201"
    qualified = json.loads(
        verified(
            archived / "pixel_audit/qualified_additions.private.json",
            ARCHIVED_QUALIFIED,
        )
    )
    width_rows = json.loads(
        verified(archived / "receipts.private.json", ARCHIVED_WIDTH_REPLAY)
    )
    roster = json.loads((study / "receipts.private.json").read_bytes())
    deterministic = [
        {k: v for k, v in row.items() if k != "search_ms"} for row in roster
    ]
    registration = json.dumps(
        deterministic, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    if hashlib.sha256(registration.encode()).hexdigest() != LAYOUT_ROSTER:
        raise ValueError("Frozen owner layout roster or candidate set changed")
    base = vault / "layout_4arm_dev92_20261201"
    incumbents = {r["task_id"]: r for r in width_rows if r["arm"] == "L6"}
    if len(incumbents) != len(roster) or len(roster) != 92:
        raise ValueError("Incomplete program replay cohort")
    (case,) = [
        row for row in roster if row["size"] == "2x4" and row["task"] in qualified
    ]
    task = case["task"]
    if not case["candidates"] or incumbents[task]["previous"]["verdict"] != "fail":
        raise ValueError("Expected the previously rescued wide fallback")
    content = json.loads(
        verified(
            base / "runner/output/cases" / task / "shared/content.json",
            case["content_sha256"],
        )
    )
    registered = {}
    for folder, options in (
        (archived / "new_candidates", incumbents[task]["candidates"]),
        (study / "candidates", case["candidates"]),
    ):
        for option in options:
            digest = option.get("sha256")
            if digest:
                registered.setdefault(
                    "2x4:" + digest, verified(folder / f"{digest}.jsonl", digest)
                )
    original = "2x4:" + qualified[task]
    control = "2x4:" + pixels.WIDE_POSITIVE
    cards = [
        {"key": key, "size": "2x4", "a2ui": raw} for key, raw in registered.items()
    ]
    scratch = study / "readability"
    scratch.mkdir()
    frames, _, runtime = render.capture(cards, scratch, character_lines=True)
    profiles = {
        card["key"]: card_profile(frame, content)
        for card, frame in zip(cards, frames, strict=True)
    }
    if profiles[original] is None:
        raise ValueError("Incumbent could not be scored")
    better = [k for k in registered if dominates(profiles[k], profiles[original])]
    subset = {k: registered[k] for k in (original, *better)}
    subset[control] = verified(
        base / "posthoc_v2_capacity_diagnostic" / f"{pixels.WIDE_POSITIVE}.jsonl",
        pixels.WIDE_POSITIVE,
    )
    checked = ink(vault, scratch / "ink", subset)
    if not checked[original] or checked[control]:
        raise ValueError("Browser ink controls did not reproduce")
    records = [k for k in better if checked[k]]
    selected = (
        min(
            records,
            key=lambda k: tuple(map(sum, zip(*profiles[k].values(), strict=True))),
        )
        if records
        else original
    )
    save_once(
        scratch / "results.private.json",
        {
            "task": task,
            "original": original,
            "qualifying": records,
            "selected": selected,
            "profiles": profiles,
            "runtime": runtime,
            "no_regression_shortlist": better,
        },
    )
    (scratch / "selected.png").write_bytes(
        frames[list(registered).index(selected)]["png"]
    )
    result = {
        "measured_artifacts": len(registered),
        "no_regression_candidates": len(better),
        "ink_clean_no_regression_candidates": len(records),
        "changed": selected != original,
        "before": list(map(sum, zip(*profiles[original].values(), strict=True))),
        "after": list(map(sum, zip(*profiles[selected].values(), strict=True))),
        "browser_runtime": runtime["product"],
        "frozen_task_seats": len(roster),
        "results_sha256": hashlib.sha256(
            (scratch / "results.private.json").read_bytes()
        ).hexdigest(),
    }
    save_once(scratch / "summary.public.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--study", required=True, type=Path)
    args = parser.parse_args()
    vault, study = args.vault.resolve(), args.study.resolve()
    if study.parent != vault:
        parser.error("Expected a private replay directory under the vault")
    print(json.dumps(audit(vault, study)))


if __name__ == "__main__":
    main()
