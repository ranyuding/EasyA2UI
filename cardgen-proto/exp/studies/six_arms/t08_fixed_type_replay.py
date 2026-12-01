"""Replay existing T08 drafts with frozen typography and controlled spacing."""

import argparse
import hashlib
import json
from collections import Counter
from math import isfinite
from pathlib import Path
from statistics import median
from time import perf_counter

from . import dev92_width_pixels as pixels
from . import t08_paired_format as paired
from .dev92_readability import ink
from .native_fixed_type_capacity import height_lower_bound
from .native_fixed_type_reflow import candidates, verify_reflow, with_spacing
from .packing_projection import dev8_capacity_bounds as bounds

REGISTRATION = "ac266112a5066e6fabab5fade40c49687886bad92ff1d2da0f7dbf035c1ba13d"
COMPLETION = "63ada89cc6617d0eee31d76ae27f0910db0a834168286d4af5f61aea4f78f5e3"
SOURCE = "t08_paired_format_20261201"
SPACING = {"authored": (None, None), "normal": (10, 4), "compact": (8, 2)}
SEMANTIC_CHECKS = (
    "bound_paths",
    "unknown_sample_paths",
    "action_handlers",
    "visible_fragments",
    "candidate_path_count",
)


def same_semantics(before, after):
    return all(before[k] == after[k] for k in SEMANTIC_CHECKS)


def fit(pilot, original, registry, original_checks, native, oracle, name):
    padding, gap = SPACING[name]
    lower = height_lower_bound(
        original, oracle, native.render_text, padding_cap=padding, gap_cap=gap
    )
    graph = original[1]["updateComponents"]
    root = graph.get("root", "root")
    height = next(n["styles"]["height"] for n in graph["components"] if n["id"] == root)
    record = {
        "height_lower_bound": lower if isfinite(lower) else None,
        "state": "excluded_by_height",
        "attempts": 0,
    }
    if lower > height:
        return record, None
    baseline = with_spacing(original, padding_cap=padding, gap_cap=gap)
    record["state"] = "no_verified_layout"
    for candidate in candidates(baseline, native, oracle):
        record["attempts"] += 1
        verify_reflow(baseline, candidate, native)
        if native.inspect(candidate)[0]:
            continue
        checked = {"entry": {"status": "not_applicable"}}
        pilot.stage._finish(candidate, registry, checked)
        result = checked["first_native"]
        if not same_semantics(original_checks, result["checks"]):
            raise ValueError("Independent provenance or content controls changed")
        if checked["status"] == "accepted" and checked["exit"]["status"] == "no_change":
            record.update(state="accepted", artifact_sha256=result["sha256"])
            raw = result["text"].encode()
            if hashlib.sha256(raw).hexdigest() != result["sha256"]:
                raise ValueError("Resulting A2UI disagrees with its content digest")
            return record, raw
    return record, None


def run(vault, output):
    archive = vault / SOURCE
    frozen = json.loads(
        bounds.verified(archive / "completion.private.json", COMPLETION)
    )
    registration = json.loads(
        bounds.verified(archive / "registration.private.json", REGISTRATION)
    )
    pilot, requests, expected = paired.load(vault)
    if (
        expected != registration
        or frozen["summary"]["registration_sha256"] != REGISTRATION
    ):
        raise ValueError("Archived T08 run no longer matches its registration")
    native = pilot.stage.native
    oracle = native.program._measure()
    bounds.verified(native.program.SNAPSHOT / "measure.py", bounds.MEASURE)
    bounds.verified(native.program.REGULAR, bounds.REGULAR)
    bounds.verified(native.program.BOLD, bounds.BOLD)
    output.mkdir()
    saved = output / "inputs"
    saved.mkdir()
    receipts, cards = [], {}
    expected_seats = [(r["task"], a) for r in registration["pairs"] for a in r["arms"]]
    if len(expected_seats) != 16:
        raise ValueError("Expected 16 paired seats")
    for (task, arm), model in zip(expected_seats, frozen["observations"], strict=True):
        if (task, arm) != (model["task"], model["arm"]) or not model[
            "provider_completed"
        ]:
            raise ValueError("Archived requests are unpaired")
        original = model["evaluation"]
        entry = registration["cases"][task]
        if original["source_canonical_sha256"] != entry["source_sha256"]:
            raise ValueError("Frozen business input differs from the original")
        record = {
            "task": task,
            "arm": arm,
            "size": entry["size"],
            "original_state": original["status"],
            "stages": {},
        }
        receipts.append(record)
        if original["status"] == "artifact_checks_rejected":
            continue
        if (
            original["status"] != "geometry_unresolved"
            or original["first_native"]["sha256"] != original["final_native"]["sha256"]
        ):
            raise ValueError(
                "Expected a retained native original after rejected common geometry repair"
            )
        final = original["final_native"]
        raw = final["text"].encode()
        if hashlib.sha256(raw).hexdigest() != final["sha256"]:
            raise ValueError("Native input no longer matches the archived hash")
        record["original_sha256"] = final["sha256"]
        parsed = native.parse(raw)
        record["optimistic_zero_spacing_height"] = height_lower_bound(
            parsed, oracle, native.render_text, padding_cap=0, gap_cap=0
        )
        for name in SPACING:
            start = perf_counter()
            outcome, result = fit(
                pilot, parsed, requests[task][0], final["checks"], native, oracle, name
            )
            outcome["elapsed_ms"] = (perf_counter() - start) * 1000
            record["stages"][name] = outcome
            if result:
                digest = outcome["artifact_sha256"]
                key = f"{entry['size']}:{digest}"
                if key not in cards:
                    (saved / f"{digest}.jsonl").write_bytes(result)
                cards[key] = result
    bounds.save_once(output / "replay.private.json", receipts)
    clipped = "2x4:" + pixels.WIDE_POSITIVE
    clean_path = (
        vault
        / "dev92_alternate_width_20261201/new_candidates/046997ad38df69be09d05b728fa427209d954f0f6b24ba076ea87ccae67839f0.jsonl"
    )
    clean = "2x4:" + clean_path.stem
    cards[clipped] = bounds.verified(
        vault
        / "layout_4arm_dev92_20261201/posthoc_v2_capacity_diagnostic"
        / f"{pixels.WIDE_POSITIVE}.jsonl",
        pixels.WIDE_POSITIVE,
    )
    cards[clean] = bounds.verified(clean_path, clean_path.stem)
    checked = ink(vault, output / "ink", cards)
    if checked[clipped] or not checked[clean]:
        raise ValueError("Known browser controls did not reproduce")
    by_arm = {}
    winners = {}
    for arm in paired.ARMS:
        rows = [r for r in receipts if r["arm"] == arm and r["stages"]]
        by_arm[arm] = {
            "geometry_eligible": len(rows),
            "source_rejected": 8 - len(rows),
            "spacing": {},
        }
        winners[arm] = set()
        for name in SPACING:
            results = [r["stages"][name] for r in rows]
            accepted = [r for r in rows if r["stages"][name]["state"] == "accepted"]
            clean_rows = [
                r
                for r in accepted
                if checked[f"{r['size']}:{r['stages'][name]['artifact_sha256']}"]
            ]
            by_arm[arm]["spacing"][name] = {
                "states": dict(Counter(r["state"] for r in results)),
                "browser_clean": len(clean_rows),
                "layout_ms_median": median(r["elapsed_ms"] for r in results),
            }
            winners[arm].update(r["task"] for r in clean_rows)
    d, t = (winners[a] for a in paired.ARMS)
    summary = {
        "arms": by_arm,
        "unique_rendered_candidate_artifacts_excluding_controls": len(cards) - 2,
        "browser_clean_after_any_spacing": {
            "both": len(d & t),
            "direct_only": len(d - t),
            "controlled_text_only": len(t - d),
            "neither": 8 - len(d | t),
        },
        "new_model_calls": 0,
        "new_native_frames": 0,
        "replay_sha256": hashlib.sha256(
            (output / "replay.private.json").read_bytes()
        ).hexdigest(),
        "ink_sha256": hashlib.sha256(
            (output / "ink/receipts.private.json").read_bytes()
        ).hexdigest(),
    }
    bounds.save_once(output / "summary.public.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault or out.exists():
        parser.error("Expected a new private directory under the vault")
    print(json.dumps(run(vault, out)))


if __name__ == "__main__":
    main()
