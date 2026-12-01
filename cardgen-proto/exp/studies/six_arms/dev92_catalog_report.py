"""Combine the frozen selector run with the same developer cohort and pixel evidence."""

import argparse
import importlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from . import dev92_catalog_run as catalog
from . import four_layout_development as comparison
from .cache_token_cost import METER, RATES, check_identities
from .dev92_catalog_pixels import audit_new
from .dev92_catalog_summary import summarize, timing
from .dev92_width_pixels import PIXEL_PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified


def observation(seat):
    event_usage = [(e["usage"] or {}).get("total_tokens") for e in seat["phase_calls"]]
    sampled = seat["status"] != "upstream_unavailable"
    return {
        "task_id": seat["task_id"],
        "input_sha256": seat["input_sha256"],
        "arm": seat["arm"],
        "plan_sha256": seat["plan_sha256"],
        "verdict": seat["verdict"],
        "artifact_sha256": seat["native_sha256"],
        "reason_code": seat["status"],
        "layout_ms": seat["layout_ms"],
        "model_calls": len(event_usage) if sampled else None,
        "total_tokens": sum(event_usage)
        if sampled and all(x is not None for x in event_usage)
        else None,
    }


def price_new(events):
    receipts = {}
    totals = dict.fromkeys(METER, 0)
    for event in events:
        if event["origin"] == "new":
            request_id = event["request_id"]
            if request_id in receipts:
                raise ValueError("Duplicate new response accounting")
            receipts[request_id] = event["usage"]
    for usage in receipts.values():
        if usage:
            check_identities(usage)
            for k in METER:
                totals[k] += usage[k]
    usd = {
        k: str(
            sum(
                Decimal(t) * r
                for t, r in zip(
                    (
                        totals["prompt_cache_hit_tokens"],
                        totals["prompt_cache_miss_tokens"],
                        totals["completion_tokens"],
                    ),
                    rate,
                    strict=True,
                )
            )
            / 10**9
        )
        for k, rate in RATES.items()
    }
    return {
        "metered_requests": sum(bool(v) for v in receipts.values()),
        "unmetered_new_receipts": sum(not v for v in receipts.values()),
        "tokens": totals,
        "uniform_usd_rate_scenarios": usd,
        "rate_source": "https://api-docs.deepseek.com/quick_start/pricing/",
        "scope": "Metered new receipts only; uniform rate scenarios, no invoice or inferred charges",
    }


def previous_pixels(vault):
    path = next(p for p in PIXEL_PINS if p.endswith("/nodes.private.json"))
    rows = json.loads(verified(vault / path, PIXEL_PINS[path]))
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["key"]].append(row)
    result = {}
    for key, nodes in grouped.items():
        if any(
            n["layout_identity"] and (n["vertical_pixel"] or n["horizontal_pixel"])
            for n in nodes
        ):
            result[key] = "clipped"
        elif all(n["layout_identity"] for n in nodes):
            result[key] = "clean"
        else:
            result[key] = "unassessed"
    return result


def paired_coverage(roster, updated):
    index = {(o["task_id"], o["arm"]): o["verdict"] for o in updated}
    counts = Counter()
    for r in roster:
        task = r["task_id"]
        model = [index[task, a] for a in ("L5", "L5b", "L5c")]
        program = index[task, "L6"]
        counts["any_model_arm_pass"] += "pass" in model
        counts["program_covers_known_model_pass"] += (
            "pass" in model and program == "pass"
        )
        counts["new_model_witness_L6_failed"] += "pass" in model and program == "fail"
        counts["program_only_all_model_arms_failed"] += (
            program == "pass" and model == ["fail"] * 3
        )
    return dict(counts)


def l5c_l6_on_common_pass(updated):
    index = {(o["task_id"], o["arm"]): o for o in updated}
    pairs = [
        (row, index[task, "L6"])
        for (task, arm), row in index.items()
        if arm == "L5c" and row["verdict"] == index[task, "L6"]["verdict"] == "pass"
    ]
    same = sum(a["artifact_sha256"] == b["artifact_sha256"] for a, b in pairs)
    return {
        "both_pass": len(pairs),
        "same_artifact": same,
        "different_artifact": len(pairs) - same,
        "L5c_minus_L6_layout_ms": timing(
            [a["layout_ms"] - b["layout_ms"] for a, b in pairs]
        ),
    }


def report(vault, root, registered):
    base = vault / "layout_4arm_dev92_20261201"
    raw = verified(root / "registration.private.json", registered)
    runner_sha = json.loads(raw)["sources"]["runner"]
    verified(root / "registered_runner.py", runner_sha)
    plan, indexed, baseline, delta, recovery, old = catalog.prepare(base, runner_sha)
    if plan != json.loads(raw):
        raise ValueError("Registration no longer reproduces")
    run = old.run
    seats = catalog.evaluate(
        root, plan, indexed, recovery, old, online=False, resume=True
    )
    terminal = root / "completed.private.json"
    if run.read(terminal) != {"registration_sha256": registered, "seats": seats}:
        raise ValueError("Updated selector terminal proof differs")
    # The imported source was pinned by catalog.prepare before its path was exposed.
    previous_result = importlib.import_module("merge_rounds").report(
        base / "program_v2_verified"
    )
    updated = {(s["task_id"], s["arm"]): s for s in seats}
    old_rows, new_rows, roster, pending = [], [], [], {}
    earlier_pixels = previous_pixels(vault)
    shape = {"old": [], "new": []}
    for case in baseline:
        task, size = case["task_id"], case["size"]
        roster.append(
            {k: case[k] for k in ("task_id", "family_id", "size", "input_sha256")}
        )
        for arm in comparison.ARMS:
            key = (task, arm)
            prior = delta.get(key, case["arms"][arm])
            if arm == "L6":
                prior = run.read(base / "program_v2_verified" / task / "result.json")
            later = updated.get(key, prior)
            for rows, seat, state in (
                (old_rows, prior, "old"),
                (new_rows, later, "new"),
            ):
                rows.append(observation(seat))
                digest = seat["native_sha256"]
                artifact = f"{size}:{digest}" if digest else None
                shape[state].append((task, arm, artifact, seat["verdict"]))
                if artifact and artifact not in earlier_pixels:
                    if state != "new" or key not in updated:
                        raise ValueError("Frozen artifact has no prior pixel evidence")
                    path = root / "cases" / task / arm / "native.jsonl"
                    pending[artifact] = {
                        "key": artifact,
                        "size": size,
                        "a2ui": verified(path, digest),
                    }

    result = summarize(
        roster,
        old_rows,
        new_rows,
        [{**s, "menu_count": s["candidate_count"]} for s in seats],
    )
    pixel_folder = root / "pixel_recheck"
    if (pixel_folder / "summary.public.json").is_file():
        pixel = run.read(pixel_folder / "summary.public.json")
    else:
        pixel = audit_new(vault, pixel_folder, pending.values())
    measured = json.loads(
        verified(pixel_folder / "verdicts.private.json", pixel["verdicts_sha256"])
    )
    verified(pixel_folder / "evidence.private.json", pixel["evidence_sha256"])
    if set(measured) != pending.keys():
        raise ValueError("Pixel evidence belongs to a different set of new artifacts")
    findings = earlier_pixels | measured
    histograms = {}
    for name, cases in shape.items():
        histograms[name] = {
            a: dict(
                Counter(findings[k] if k else v for _, arm, k, v in cases if a == arm)
            )
            for a in comparison.ARMS
        }
    pixel_pairs, pairs = {}, {}
    for name, rows in shape.items():
        pairs[name] = {(t, a): findings[k] if k else v for t, a, k, v in rows}
    for a in catalog.ARMS:
        pixel_pairs[a] = dict(
            Counter(
                f"{pairs['old'][r['task_id'], a]}/{pairs['new'][r['task_id'], a]}"
                for r in roster
            )
        )
    event_list = [e for s in seats for e in s["phase_calls"]]
    c_updates = {s["task_id"]: s for s in seats if s["arm"] == "L5c"}
    options = Counter()
    for case in baseline:
        if case["plan"]["layout_ready"]:
            t = case["task_id"]
            before = delta.get((t, "L5c"), case["arms"]["L5c"])[
                "distinct_feasible_count"
            ]
            after = (
                c_updates[t]["distinct_feasible_count"] if t in c_updates else before
            )
            options[(min(2, before), min(2, after))] += 1
    result.update(
        scope="Post-hoc development menu change on the original 92 fixed learned content plans; L5 and original L6 invariant. Same initial technical gate; browser Text is measured separately.",
        source_sha256={
            "registration": registered,
            "terminal": run.digest(terminal),
            **previous_result["source_sha256"],
        },
        changed_subjects=len(plan["changes"]),
        new_registered_request_intents=len(plan["new_payloads"]),
        feasibility_class_transitions={
            f"{a}/{b}": n for (a, b), n in sorted(options.items())
        },
        feasibility_class_2_means="two or more distinct artifacts",
        coverage=paired_coverage(roster, new_rows),
        common_L5c_L6_pass=l5c_l6_on_common_pass(new_rows),
        pixels={
            "unique_new_artifacts": pixel,
            "all_seats_by_arm": histograms,
            "selector_transitions": pixel_pairs,
        },
        new_request_price=price_new(event_list),
    )
    save_once(root / "selector_comparison_v2.public.json", result)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "calls_on_changed_selectors",
                    "all_seat_transitions",
                    "coverage",
                    "common_L5c_L6_pass",
                    "pixels",
                    "new_request_price",
                )
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--registered", required=True)
    args = parser.parse_args()
    report(args.vault.resolve(), args.run.resolve(), args.registered)
