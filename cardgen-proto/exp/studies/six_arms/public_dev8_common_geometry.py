"""Recompute the independent eight-card common-renderer geometry diagnostic."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

ARCHIVE = Path(__file__).resolve().parents[4] / "paper/out/tables"


def four_arms(base_rows, replay):
    if (
        replay["schema"] != "dev8-common-selector-replay-v1"
        or replay["new_model_calls"] != 0
    ):
        raise ValueError("Unexpected selector evidence")
    output = {}
    pairs = list(zip(base_rows, replay["rows"], strict=True))
    for arm in ("L5", "L5b", "L5c", "L6"):
        values = []
        modes = Counter()
        for original, selectors in pairs:
            if arm in ("L5", "L6"):
                value = original[arm]["passed"]
                modes["actual_common_run"] += 1
            else:
                selected = selectors[arm]
                value = selected["passed"]
                mode = selected["evidence"]
                options = original["default_menu"]
                expected = len(options) if arm == "L5b" else options.count("passed")
                if selected["offered"] != expected or (not expected) != (
                    mode == "empty_menu"
                ):
                    raise ValueError("Selector candidate inventory differs")
                if mode == "empty_menu" and value is not False:
                    raise ValueError("Empty menu cannot emit")
                if (
                    mode == "choice_invariant"
                    and not selected["all_offered_same_result"]
                ):
                    raise ValueError("Mixed outcomes require a witnessed choice")
                if mode not in {
                    "exact_reply",
                    "empty_menu",
                    "unique_feasible",
                    "choice_invariant",
                    "unknown",
                }:
                    raise ValueError("Unexpected selection evidence")
                if mode == "unknown" and value is not None:
                    raise ValueError("Unknown choice cannot determine a mixed menu")
                if arm == "L5c" and expected and value is False:
                    raise ValueError("Screened common-gate option was not feasible")
                modes[mode] += 1
            values.append(value)
        output[arm] = {
            "passed": values.count(True),
            "failed": values.count(False),
            "unresolved": values.count(None),
            "evidence": dict(sorted(modes.items())),
        }
    return {
        "arms": output,
        "selector_unique_historical_requests": sum(
            s["distinct_reused_requests"] for _, s in pairs
        ),
        "selector_physical_calls_in_replay": 0,
        "selector_layout_ms": None,
    }


def summarize(rows):
    if len(rows) != 8 or Counter(r["size"] for r in rows) != {"2x2": 4, "2x4": 4}:
        raise ValueError("Expected four registered cards at each size")
    if any(r["L5"]["physical_calls"] != 1 for r in rows):
        raise ValueError("Each L5 comparison requires one completed official request")
    summary = {}
    for arm in ("L5", "L6"):
        values = [r[arm] for r in rows]
        if any(v["passed"] != (v["outcome"] == "passed") for v in values):
            raise ValueError("Inconsistent predeclared gate")
        summary[arm] = {
            "passed": sum(v["passed"] for v in values),
            "outcomes": dict(sorted(Counter(v["outcome"] for v in values).items())),
            "median_selection_ms": round(median(v["selection_ms"] for v in values), 3),
            "median_layout_ms": round(median(v["elapsed_ms"] for v in values), 3),
        }
    summary["L5"]["median_official_http_ms"] = round(
        median(r["L5"]["http_ms"] for r in rows), 3
    )
    summary["L5"]["physical_calls"] = sum(r["L5"]["physical_calls"] for r in rows)
    summary["L5"]["tokens"] = {
        key: sum(r["L5"]["usage"][key] for r in rows)
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
            "total_tokens",
        )
    }
    summary["L5"]["invoiced_amount"] = None
    summary["L6"]["physical_calls"] = 0
    paired = Counter()
    menu = Counter()
    full = Counter()
    for row in rows:
        l5, l6 = (row[k]["passed"] for k in ("L5", "L6"))
        paired[
            {
                (True, True): "both",
                (True, False): "L5_only",
                (False, True): "L6_only",
                (False, False): "neither",
            }[l5, l6]
        ] += 1
        candidates = row["default_menu"]
        menu.update(candidates)
        full["cards_with_projected_tree"] += bool(candidates)
        full["cards_with_passing_projection"] += "passed" in candidates
        full["both_arms_failed_but_one_projection_passed"] += (
            not l5 and not l6 and "passed" in candidates
        )
        full["both_arms_and_all_tested_projections_failed"] += (
            not l5 and not l6 and "passed" not in candidates
        )
        full["no_passing_projection_but_at_least_one_arm_passed"] += (
            "passed" not in candidates and (l5 or l6)
        )
    return {
        "cases": len(rows),
        **summary,
        "paired": {k: paired[k] for k in ("both", "L5_only", "L6_only", "neither")},
        "paired_median_L5_minus_L6_layout_ms": round(
            median(r["L5"]["elapsed_ms"] - r["L6"]["elapsed_ms"] for r in rows), 3
        ),
        "menu": {
            **dict(full),
            "tested_projections": sum(menu.values()),
            "projection_outcomes": dict(sorted(menu.items())),
        },
        "scope": "Post-hoc development diagnostic. L5 and L6 share the semantic content, ownership, standard typography and complete renderer gate. The menu bound covers only default trees admitted by catalog14.build_menu. A card with no passing tested tree has unresolved physical feasibility. Layout latency includes unsuccessful attempts; upfront shared planning and device time are excluded. Provider billed currency is unavailable.",
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "observations",
        type=Path,
        nargs="?",
        default=ARCHIVE / "dev8_common_geometry_observations.json",
    )
    cli.add_argument("--check", type=Path)
    cli.add_argument(
        "--selector-replay",
        type=Path,
        default=ARCHIVE / "dev8_common_selector_replay.json",
    )
    args = cli.parse_args()
    evidence = json.loads(args.observations.read_bytes())
    if (
        evidence["schema"] != "dev8-common-geometry-observations-v1"
        or evidence["after_commercial_results_known"] is not True
    ):
        raise ValueError("Incorrect supplemental cohort")
    result = summarize(evidence["rows"])
    replay = json.loads(args.selector_replay.read_bytes())
    if (
        replay["base_observations_sha256"]
        != hashlib.sha256(args.observations.read_bytes()).hexdigest()
    ):
        raise ValueError("Selector evidence is linked to a different eight-card table")
    result["four_arm_common_gate"] = four_arms(evidence["rows"], replay)
    if args.check and json.loads(args.check.read_bytes()) != result:
        raise ValueError("Published result differs from archived observations")
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
