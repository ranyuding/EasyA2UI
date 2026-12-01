"""Compare the development width fallback with the frozen four-arm evidence."""

import argparse
import importlib.util
import json
import math
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter

from . import four_layout_development as comparison
from . import web_geometry_browser as web
from .packing_projection.dev8_capacity_bounds import save_once, verified

PIXEL_PINS = {
    "dev92_offline_web_geometry_20261201/vertical_pixel_audit_v1/measure.py": "a4347856efcf6261953d678f59c0fcb7322501f936dabce20baded1fd80750f8",
    "dev92_offline_web_geometry_20261201/vertical_pixel_audit_v1/nodes.private.json": "60842e788672daee394c9182cf1d929e0c5028c748c773145fc9482fcd896d33",
    "dev92_offline_web_geometry_20261201/vertical_pixel_audit_v1/summary.private.json": "d8ac03c8167e46b4e4450d83bc8a3fc2deeecd4f1b8a41583f87decb161f6531",
    "dev_fixed_font_paired_reflow_pixel_20261201/audit.py": "3947853885104f5459cb0783fa432c7acc918509ddd1b9715592084fc3d6f18f",
    "dev_fixed_font_paired_reflow_pixel_20261201/stage.js": "e59171bd5cb73250ea416eb86053d046f9d0cfde238211c78df3400d81ca63b8",
}
WIDE_POSITIVE = "40b44c833dd816756d03b83d77f3a503ac75fb9b4c9310c8d8c64dcf4db063d5"


def clean(nodes, expected):
    if not nodes or len(nodes) != expected:
        return False
    return all(
        n["layout_identity"]
        and n["tile_ok"]
        and n["window_covered"]
        and n["nonspace"]
        and n["expanded_visible_ink"]
        and n["visible_ink"]
        and not (n["vertical_pixel"] or n["horizontal_pixel"])
        for n in nodes
    )


def percentile95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def run(vault, replay):
    evidence = {name: verified(vault / name, sha) for name, sha in PIXEL_PINS.items()}
    original, prior_nodes, script, js = (
        next(k for k in evidence if k.endswith("/" + filename))
        for filename in (
            "summary.private.json",
            "nodes.private.json",
            "audit.py",
            "stage.js",
        )
    )
    baseline = json.loads(evidence[original])
    positives = {
        n["key"]
        for n in json.loads(evidence[prior_nodes])
        if n["vertical_pixel"] or n["horizontal_pixel"]
    }
    receipts = json.loads((replay / "receipts.private.json").read_bytes())
    roster = json.loads((replay / "roster.private.json").read_bytes())
    if len(roster) != 92 or len(receipts) != 4 * len(roster):
        raise ValueError("The full four-arm roster is required")
    lookup = {(r["task_id"], r["arm"]): r for r in receipts}
    cards, controls = {}, {}
    base = vault / "layout_4arm_dev92_20261201"
    wide_control = "2x4:" + WIDE_POSITIVE
    if wide_control in positives:
        controls[wide_control] = True
        cards[wide_control] = verified(
            base / "posthoc_v2_capacity_diagnostic" / (WIDE_POSITIVE + ".jsonl"),
            WIDE_POSITIVE,
        )
    picked = {}
    catalog = Counter()
    for r in receipts:
        arm, size, task = (r[k] for k in ("arm", "size", "task_id"))
        h = r["previous"]["artifact_sha256"]
        key = f"{size}:{h}"
        if key in positives and key not in controls:
            controls[key] = True
            cards[key] = verified(
                base / "runner/output/cases" / task / arm / "native.jsonl", h
            )
        if size == "2x4" and h and arm == "L6" and False not in controls.values():
            controls[key] = False
            cards[key] = verified(
                base / "program_v2_verified" / task / "native.jsonl", h
            )
        for option in r["candidates"]:
            if "sha256" in option:
                digest = option["sha256"]
                candidate_key = f"{size}:{digest}"
                picked.setdefault(task, candidate_key)
                cards[candidate_key] = verified(
                    replay / "new_candidates" / (digest + ".jsonl"), digest
                )
        menu = r.get("catalog_diagnostic")
        if menu:
            added = menu["added_feasible_sha256"]
            catalog["subjects_with_added_candidates"] += bool(menu["added"])
            catalog["subjects_with_added_fit"] += bool(added)
            if not menu["prior_distinct_feasible"] and added:
                catalog["zero_to_feasible"] += 1
                catalog["zero_to_unique"] += len(added) == 1
                catalog["zero_to_multiple"] += len(added) > 1
                catalog["zero_to_feasible_with_exact_l6_bytes"] += (
                    lookup[task, "L6"]["previous"]["artifact_sha256"] in added
                )

    pixels = replay / "pixel_audit"
    pixels.mkdir(exist_ok=False)
    (pixels / "stage.js").write_bytes(evidence[js])
    spec = importlib.util.spec_from_file_location(
        "frozen_dev_pixel_audit", vault / script
    )
    meter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(meter)
    meter.D = pixels
    meter.source_program = vault / next(
        k for k in evidence if k.endswith("/measure.py")
    )
    keys = list(cards)
    template = web.legacy()
    prepared = [
        web.prepare({"key": k, "size": k.split(":", 1)[0], "a2ui": cards[k]}, template)
        for k in keys
    ]
    nodes, images, runtime = meter.meter(keys, prepared)
    pixel_nodes = defaultdict(list)
    for n in nodes:
        pixel_nodes[n["key"]].append(n)
    if baseline["runtime"] != runtime:
        raise ValueError("Browser runtime differs from the comparison")
    audits = {
        key: clean(pixel_nodes[key], len(item[1]))
        for key, item in zip(keys, prepared, strict=True)
    }
    measured_positive = {
        k
        for k in controls
        if any(
            n["layout_identity"] and (n["vertical_pixel"] or n["horizontal_pixel"])
            for n in pixel_nodes[k]
        )
    }
    if measured_positive != positives or not all(
        audits[k] for k, positive in controls.items() if not positive
    ):
        raise ValueError("Known pixel controls changed")

    # Measure a cold, isolated browser probe per eligible task. Recheck the
    # same outcomes measured in the controlled mixed batch above.
    browser_ms = {}
    for r in (lookup[task, "L6"] for task in picked):
        task_keys = [
            f"{r['size']}:{o['sha256']}" for o in r["candidates"] if "sha256" in o
        ]
        meter.D = pixels / f"timing_{len(browser_ms) + 1}"
        meter.D.mkdir()
        (meter.D / "stage.js").write_bytes(evidence[js])
        started = perf_counter()
        task_prepared = [
            web.prepare({"key": k, "size": r["size"], "a2ui": cards[k]}, template)
            for k in task_keys
        ]
        individual, _, local_runtime = meter.meter(task_keys, task_prepared)
        if local_runtime != runtime or any(
            clean([n for n in individual if n["key"] == k], len(p[1])) != audits[k]
            for k, p in zip(task_keys, task_prepared, strict=True)
        ):
            raise ValueError("Pixel gate changed in a single-task browser")
        browser_ms[r["task_id"]] = (perf_counter() - started) * 1000

    observations = []
    for r in receipts:
        record = r["previous"].copy()
        if r["arm"] == "L6" and r["replay_layout_ms"] is not None:
            record["layout_ms"] = r["replay_layout_ms"]
            if r["task_id"] in picked:
                key = picked[r["task_id"]]
                record.update(
                    verdict="pass",
                    artifact_sha256=key.split(":", 1)[1],
                    reason_code="width_fallback",
                )
        observations.append(record)
    result = comparison.summarize(roster, observations)
    coverage = Counter()
    for task in {r["task_id"] for r in receipts}:
        other_pass = any(
            lookup[task, a]["previous"]["verdict"] == "pass"
            for a in ("L5", "L5b", "L5c")
        )
        l6_pass = lookup[task, "L6"]["previous"]["verdict"] == "pass" or task in picked
        coverage["any_model_arm_pass"] += other_pass
        coverage["program_covers_known_model_pass"] += other_pass and l6_pass
        coverage["program_only_with_all_other_arms_failed"] += l6_pass and all(
            lookup[task, a]["previous"]["verdict"] == "fail"
            for a in ("L5", "L5b", "L5c")
        )
    baseline_ink = {
        a: c["seats"]["verified"] - c["seats"]["either"]
        for a, c in baseline["arms"].items()
    }
    saves = sum(audits[k] for k in picked.values())
    # Browser validation is a separate program variant. It selects the first
    # technically valid candidate that passes an independent pixel check.
    clean_alternatives = {}
    for r in receipts:
        for option in r["candidates"]:
            digest = option.get("sha256")
            if audits.get(f"{r['size']}:{digest}"):
                clean_alternatives[r["task_id"]] = digest
                break
    candidates_with_pixel_gate = []
    for r in receipts:
        previous = r["previous"].copy()
        if r["arm"] == "L6" and r["replay_all_candidates_ms"] is not None:
            previous["layout_ms"] = r["replay_all_candidates_ms"] + browser_ms.get(
                r["task_id"], 0
            )
            if r["task_id"] in clean_alternatives:
                previous.update(
                    artifact_sha256=clean_alternatives[r["task_id"]],
                    verdict="pass",
                    reason_code="width_fallback_with_pixel_gate",
                )
        candidates_with_pixel_gate.append(previous)
    gated = comparison.summarize(roster, candidates_with_pixel_gate)["cohorts"]["all"]
    gated_times = [
        r["layout_ms"]
        for r in candidates_with_pixel_gate
        if r["arm"] == "L6" and r["layout_ms"] is not None
    ]
    save_once(pixels / "qualified_additions.private.json", clean_alternatives)
    result.update(
        scope="Development-only replay; frozen model replies and unchanged menus in arm totals; alternate menu audited separately",
        new_model_calls=0,
        new_native_device_runs=0,
        coverage=dict(coverage),
        catalog_fit_only=dict(catalog),
        new_width_candidates=len(cards) - len(controls),
        new_width_technical_pass=len(picked),
        new_width_first_fit_browser_clean=saves,
        new_width_any_candidate_browser_clean=len(clean_alternatives),
        pixel_gated_L6={
            **{k: gated["arms"]["L6"][k] for k in ("pass", "fail", "unknown")},
            "L6_minus_L5": gated["pairs"]["L6_minus_L5"],
            "added_with_browser_check": len(clean_alternatives),
            "offline_layout_latency": {
                "n": len(gated_times),
                "median_ms": median(gated_times),
                "p95_ms": percentile95(gated_times),
                "browser_launches": len(browser_ms),
                "browser_probe_ms_min": min(browser_ms.values(), default=None),
                "browser_probe_ms_max": max(browser_ms.values(), default=None),
                "method": "Sum measured local program search for each ready input and a cold browser audit only for inputs with new technical candidates",
            },
        },
        browser_text_ink_clean={**baseline_ink, "L6": baseline_ink["L6"] + saves},
        layout_latency={
            a: {
                "n": len(ms),
                "median_ms": median(ms),
                "p95_ms": percentile95(ms),
                "source": "offline program search through its first technical pass or exhaustion"
                if a == "L6"
                else "archived live measurements",
            }
            for a in comparison.ARMS
            if (
                ms := [
                    r["layout_ms"]
                    for r in observations
                    if r["arm"] == a and r["layout_ms"] is not None
                ]
            )
        },
        browser_runtime=runtime["product"],
        browser_controls=len(controls),
        browser_method_sha256=PIXEL_PINS,
        sources=json.loads((replay / "baseline.public.json").read_bytes())[
            "source_sha256"
        ],
        replay_receipts_sha256=sha256(
            (replay / "receipts.private.json").read_bytes()
        ).hexdigest(),
        replay_roster_sha256=sha256(
            (replay / "roster.private.json").read_bytes()
        ).hexdigest(),
    )
    save_once(
        pixels / "pixel_receipts.private.json",
        {"nodes": nodes, "png_hashes": images, "runtime": runtime, "passed": audits},
    )
    save_once(replay / "comparison.public.json", result)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "new_width_candidates",
                    "new_width_technical_pass",
                    "new_width_first_fit_browser_clean",
                    "new_width_any_candidate_browser_clean",
                    "browser_text_ink_clean",
                    "layout_latency",
                    "coverage",
                    "catalog_fit_only",
                    "pixel_gated_L6",
                )
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--replay", required=True, type=Path)
    args = parser.parse_args()
    run(args.vault.resolve(), args.replay.resolve())
