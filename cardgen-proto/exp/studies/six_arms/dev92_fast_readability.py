"""Compare reference-font candidate selection with independent browser evidence."""

import argparse
import hashlib
import json
from collections import Counter
from functools import cache
from pathlib import Path
from statistics import median
from time import perf_counter

from . import dev92_readability as reading
from . import dev92_visual_render as render
from . import dev92_width_pixels as pixels
from . import portable_enhanced_layout, small_layout_scoped
from . import web_geometry_browser as web
from .harness_v2 import program_stages as stage
from .packing_projection import dev8_capacity_bounds as bounds
from .portable_layout_menus import leaf_sequence
from .reference_content import surface_data


def sum_profile(profile):
    return tuple(map(sum, zip(*profile.values(), strict=True)))


def best(candidates, profiles, baseline):
    baseline_score = profiles[baseline]
    if baseline_score is None:
        return baseline
    valid = [k for k in candidates if reading.dominates(profiles[k], baseline_score)]
    return min(valid, key=lambda k: sum_profile(profiles[k])) if valid else baseline


def line_positions(text, font, width):
    """Preserve Unicode code point offsets across both soft and explicit breaks."""
    rows = []
    offset = 0
    for y, line in enumerate(portable_enhanced_layout.wrap(text, font, width)):
        if text[offset : offset + len(line)] != line:
            raise ValueError("Reference line break changed text")
        rows.extend((char, [y]) for char in line)
        offset += len(line)
        if text[offset : offset + 1] == "\n":
            rows.append(("\n", []))
            offset += 1
    if offset != len(text):
        raise ValueError("Reference line break did not cover text")
    return rows


def reference_scorer(content, oracle):
    entries, _ = stage._index(content)
    sequence = leaf_sequence(stage.program_route(content)["root"])
    bound = []
    for kind, ref in sequence:
        text = stage._leaf_text({"kind": kind, "ref": ref}, entries)
        spans = (
            small_layout_scoped._value_spans(text, entries[ref], stage)
            if kind == "text"
            else ()
        )
        bound.append((kind, ref, text, tuple(spans)))

    @cache
    def profiles(text, spans, font_size, font_weight, width):
        font = oracle._font(font_size, font_weight >= 600)
        return reading.leaf_profile(text, line_positions(text, font, width), spans)

    def score(raw):
        graph, data, _ = surface_data(raw)
        leaves = (
            n for n in graph["components"] if n["component"] in ("Text", "Button")
        )
        result = {}
        for n, (kind, ref, expected, spans) in zip(leaves, bound, strict=True):
            component, field = (
                ("Text", "content") if kind == "text" else ("Button", "label")
            )
            if (
                n["component"] != component
                or web.resolve_value(n[field], data) != expected
            ):
                raise ValueError(
                    "Artifact changed the frozen semantic order or display text"
                )
            if kind == "text":
                style = n["styles"]
                width = style["width"] - 2 * style.get("padding", 0)
                p = profiles(
                    expected, spans, style["fontSize"], style["fontWeight"], width
                )
                if p is None:
                    return None
                result[ref] = p
        return result

    return score


def cases(vault, replay):
    alt = vault / "dev92_alternate_width_20261201"
    base = vault / "layout_4arm_dev92_20261201"
    roster = json.loads((replay / "receipts.private.json").read_bytes())
    stable = [{k: v for k, v in row.items() if k != "search_ms"} for row in roster]
    identity = json.dumps(
        stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    if hashlib.sha256(identity.encode()).hexdigest() != reading.LAYOUT_ROSTER:
        raise ValueError("Recorded candidate cohort changed")
    archived = json.loads(
        bounds.verified(alt / "receipts.private.json", reading.ARCHIVED_WIDTH_REPLAY)
    )
    passes = json.loads(
        bounds.verified(
            alt / "pixel_audit/qualified_additions.private.json",
            reading.ARCHIVED_QUALIFIED,
        )
    )
    if len(roster) != 92:
        raise ValueError("Expected the full development cohort")
    old_rows = {r["task_id"]: r for r in archived if r["arm"] == "L6"}
    result = []
    for row in roster:
        if not row["candidates"]:
            continue
        task, size = row["task"], row["size"]
        old = old_rows[task]["previous"]
        directory = base / "program_v2_verified" / task
        old_hash = old["artifact_sha256"]
        if old["verdict"] != "pass":
            old_hash = passes[task]
            directory = alt / "new_candidates"
            old_path = directory / f"{old_hash}.jsonl"
        else:
            old_path = directory / "native.jsonl"
        baseline = f"{size}:{old_hash}"
        cards = {baseline: bounds.verified(old_path, old_hash)}
        for candidate in row["candidates"]:
            digest = candidate["sha256"]
            cards[f"{size}:{digest}"] = bounds.verified(
                replay / "candidates" / f"{digest}.jsonl", digest
            )
        content = json.loads(
            bounds.verified(
                base / "runner/output/cases" / task / "shared/content.json",
                row["content_sha256"],
            )
        )
        result.append((task, size, baseline, cards, content))
    return result


def run(vault, replay, output):
    data = cases(vault, replay)
    for name, path in stage.measurement_files().items():
        bounds.verified(
            path,
            {
                "measure.py": bounds.MEASURE,
                "regular.ttf": bounds.REGULAR,
                "bold.ttf": bounds.BOLD,
            }[name],
        )
    oracle = stage._measure()
    steps = []
    for task, size, baseline, cards, content in data:
        started = perf_counter()
        score = reference_scorer(content, oracle)
        program = {key: score(raw) for key, raw in cards.items()}
        choice = best(cards, program, baseline)
        steps.append(
            {
                "task": task,
                "size": size,
                "baseline": baseline,
                "predicted": choice,
                "reference": program,
                "scoring_ms": (perf_counter() - started) * 1000,
            }
        )
    output.mkdir()
    # Predictions are persisted before starting any browser measurement.
    bounds.save_once(output / "predictions.private.json", steps)
    screens = output / "screens"
    screens.mkdir()
    compact = []
    for index, ((task, size, baseline, cards, content), step) in enumerate(
        zip(data, steps, strict=True), 1
    ):
        local = screens / str(index)
        local.mkdir()
        frames, _, runtime = render.capture(
            [{"key": key, "size": size, "a2ui": raw} for key, raw in cards.items()],
            local,
            character_lines=True,
        )
        browser = {
            key: reading.card_profile(frame, content)
            for key, frame in zip(cards, frames, strict=True)
        }
        good = (
            [k for k in cards if reading.dominates(browser[k], browser[baseline])]
            if browser[baseline]
            else []
        )
        compact.append(
            {
                "task": task,
                "baseline": baseline,
                "predicted": step["predicted"],
                "browser": browser,
                "passing_guard": good,
                "browser_runtime": runtime["product"],
            }
        )
    primary = {step["task"]: step for step in compact}
    shortlist = {}
    for task, _, baseline, cards, _ in data:
        step = primary[task]
        for key in (baseline, step["predicted"], *step["passing_guard"]):
            shortlist[key] = cards[key]
    clip_key = "2x4:" + pixels.WIDE_POSITIVE
    shortlist[clip_key] = bounds.verified(
        vault
        / "layout_4arm_dev92_20261201/posthoc_v2_capacity_diagnostic"
        / f"{pixels.WIDE_POSITIVE}.jsonl",
        pixels.WIDE_POSITIVE,
    )
    ink_results = reading.ink(vault, output / "ink", shortlist)
    if ink_results[clip_key]:
        raise ValueError("Known clipping case failed to reproduce")
    counts = Counter()
    agreement = Counter()
    for r, trial in zip(compact, steps, strict=True):
        if r["task"] != trial["task"]:
            raise ValueError("Reference and browser cases no longer align")
        for key, predicted in trial["reference"].items():
            observed = r["browser"][key]
            if predicted is None or observed is None:
                continue
            agreement["paired_artifacts"] += 1
            agreement["identical_field_profiles"] += predicted == observed
            potential = sum_profile(predicted)
            measured = sum_profile(observed)
            agreement["overpredicted_token_split_artifacts"] += (
                potential[0] > measured[0]
            )
            agreement["underpredicted_token_split_artifacts"] += (
                potential[0] < measured[0]
            )
        before = r["baseline"]
        quick = r["predicted"]
        if not ink_results[before]:
            raise ValueError("An existing success failed the independent ink control")
        good = [k for k in r["passing_guard"] if ink_results[k]]
        measured = best(good, r["browser"], before)
        counts["cases_with_browser_improvement"] += measured != before
        counts["reference_selects_alternative"] += quick != before
        counts["reference_selects_browser_qualified_improvement"] += quick in good
        counts["reference_selects_other_alternative"] += (
            quick != before and quick not in good
        )
        counts["reference_equals_best_browser_artifact"] += quick == measured
        r["best_browser"] = measured
        r["reference_choice_has_clipping_or_unassessed_ink"] = not ink_results[quick]
    bounds.save_once(output / "browser.private.json", compact)
    result = {
        "cases": len(data),
        "artifacts": sum(len(x[3]) for x in data),
        "counts": dict(counts),
        "agreement": dict(agreement),
        "pixel_checks": len(shortlist),
        "reference_scoring_ms_median": median(x["scoring_ms"] for x in steps),
        "reference_scoring_ms_max": max(x["scoring_ms"] for x in steps),
        "reference_predictions_sha256": hashlib.sha256(
            (output / "predictions.private.json").read_bytes()
        ).hexdigest(),
        "browser_sha256": hashlib.sha256(
            (output / "browser.private.json").read_bytes()
        ).hexdigest(),
    }
    bounds.save_once(output / "summary.public.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--replay", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    vault, replay, output = (
        args.vault.resolve(),
        args.replay.resolve(),
        args.out.resolve(),
    )
    if replay.parent != vault or output.parent != vault or output == replay:
        parser.error(
            "Expected separate private replay and output directories under the vault"
        )
    print(json.dumps(run(vault, replay, output)))


if __name__ == "__main__":
    main()
