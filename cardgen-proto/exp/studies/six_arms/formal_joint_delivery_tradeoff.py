"""Compare resource use and executor time at the exact formal proxy endpoint."""

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from . import cost_frontier as cost
from . import formal_content_button_exact as exact
from . import formal_deadline_native as native
from .formal_deadline_yield import ARMS, PINS, whole_second
from .packing_projection.dev8_capacity_bounds import save_once, verified

EXACT_SHA = "dd9d5ceb487a81cd779ccf2e03e28476b209a3af88383872b943ff2912c51cf3"
COST_SHA = "b4cfbca1d68a6b1a35d4612a5944527bc923c808de3f23c5fedddc6b6e8de902"
DRAW_COUNT = 10_000
SEED = 20261124
FINAL = "after_common_repair"


def signed_times(batch, artifacts):
    roster = native.read(batch, "analysis/roster.jsonl")
    timing = native.read(batch, cost.TECH_LEDGER)
    screens = native.read(batch, cost.NATIVE_LEDGER)
    endpoints = native.read(batch, native.ENDPOINT)
    _, matches = native.join(roster, timing, screens, endpoints)
    proofs = {
        (row["task_id"], row["arm"]): row["provenance"]
        for row in endpoints
        if row["checkpoint"] == "raw_first"
    }
    times = {}
    for row in timing:
        task, arm = key = (row["task_id"], row["arm"])
        proof = proofs[key]
        receipt = json.loads(
            verified(batch / proof["outcome_ref"], proof["outcome_sha256"])
        )
        run = receipt["execution"]
        final = run.get("final_native")
        identity = final["sha256"] if final else None
        if (
            (receipt["task"], receipt["arm"]) != key
            or identity != artifacts[task, arm, FINAL]
            or (run["status"], run["elapsed_ms"]) != (row["status"], row["elapsed_ms"])
            or matches[key]["captured"]
            and identity is None
        ):
            raise ValueError(
                "Timing ledger, outcome receipt and final artifact do not match"
            )
        whole_second(row["elapsed_ms"])
        times[key] = {**row, "native_screen_pass": matches[key]["native_control"]}
    return times


def unit_cost(measured, unmetered, confirmed, possible):
    if not 0 < confirmed <= possible or measured < 0 or unmetered < 0:
        raise ValueError("Invalid pass or resource denominator")
    return {
        "confirmed_known_cost_per_card": measured / confirmed,
        "lower_including_unresolved_quality": measured / possible,
        "upper_including_unresolved_quality": None
        if unmetered
        else measured / confirmed,
    }


def cost_panel(tasks, joint, times, frozen):
    if frozen["source_sha256"]["seats"] != PINS[cost.TECH_LEDGER]:
        raise ValueError("Published resource metrics use another timing ledger")
    results = {}
    for arm in ARMS:
        rollup = cost.totals([times[t, arm] for t in tasks])
        if any(rollup.get(k) != v for k, v in frozen["all_assigned"][arm].items()):
            raise ValueError("Resource totals differ from their sealed publication")
        counts = Counter(joint[t, arm, FINAL]["joint"] for t in tasks)
        wins, possible = counts["pass"], counts["pass"] + counts["missing"]
        metrics = {}
        for name, resource, missing in (
            ("provider_tokens", "total_tokens", "unknown_usage_calls"),
            ("executor_seconds", "executor_seconds", None),
            ("physical_attempts", "known_physical_attempts", "unknown_attempt_intents"),
        ):
            metrics[name] = unit_cost(
                rollup[resource], rollup[missing] if missing else 0, wins, possible
            )
        results[arm] = {
            "confirmed_quality": wins,
            "possible_quality": possible,
            "resource_rollup": {k: rollup[k] for k in frozen["all_assigned"][arm]},
            "resource_per_qualifying_card": metrics,
        }
    comparisons = {}
    for metric, l6 in results["L6"]["resource_per_qualifying_card"].items():
        upper = l6["upper_including_unresolved_quality"]
        lower, arm = min(
            (
                r["resource_per_qualifying_card"][metric][
                    "lower_including_unresolved_quality"
                ],
                a,
            )
            for a, r in results.items()
            if a != "L6"
        )
        comparisons[metric] = {
            "l6_upper": upper,
            "best_other_lower": lower,
            "best_other_arm": arm,
            "l6_guaranteed_lower_than_other_arms": upper is not None and upper < lower,
        }
    return {"arms": results, "l6_conservative_comparisons": comparisons}


def deadline_counts(tasks, joint, bins):
    confirmed = {a: Counter() for a in ARMS}
    unresolved = {a: Counter() for a in ARMS}
    for (task, arm), seconds in bins.items():
        state = joint[task, arm, FINAL]["joint"]
        if state in ("pass", "missing"):
            (confirmed if state == "pass" else unresolved)[arm][seconds] += 1
    curve = []
    for seconds in range(max(bins.values()) + 1):
        obtained = {
            a: sum(n for t, n in confirmed[a].items() if t <= seconds) for a in ARMS
        }
        possible = {
            a: obtained[a] + sum(n for t, n in unresolved[a].items() if t <= seconds)
            for a in ARMS
        }
        flags = Counter(
            tuple(
                joint[t, a, FINAL]["joint"] == "pass" and bins[t, a] <= seconds
                for a in ("L5", "L6")
            )
            for t in tasks
        )
        curve.append(
            {
                "seconds": seconds,
                "confirmed": obtained,
                "possible_including_unresolved_quality": possible,
                "paired_l5_l6": {
                    "both": flags[True, True],
                    "l5_only": flags[True, False],
                    "l6_only": flags[False, True],
                    "neither_observed": flags[False, False],
                },
                "l6_minus_l5_missingness_bounds_tasks": [
                    obtained["L6"] - possible["L5"],
                    possible["L6"] - obtained["L5"],
                ],
            }
        )
    return curve


def simultaneous_band(tasks, joint, bins, curve):
    by_family = defaultdict(Counter)
    sizes = Counter(tasks[t]["family"] for t in tasks)
    for task, row in tasks.items():
        changes = by_family[row["family"]]
        for arm, sign in (("L5", -1), ("L6", 1)):
            if joint[task, arm, FINAL]["joint"] == "pass":
                changes[bins[task, arm]] += sign
    # The draw order is public and independent of private family IDs.
    cluster_types = Counter(
        (n, tuple(sorted((t, d) for t, d in by_family[f].items() if d)))
        for f, n in sizes.items()
    )
    return replay_band(curve, len(tasks), cluster_types)


def replay_band(curve, tasks, cluster_types):
    clusters = [
        cluster for cluster, n in sorted(cluster_types.items()) for _ in range(n)
    ]
    if not clusters or sum(n for n, _ in clusters) != tasks:
        raise ValueError("Anonymous family sizes do not cover the formal roster")
    observed = []
    events = Counter()
    for (size, changes), repeats in cluster_types.items():
        if min(size, repeats) < 1 or any(
            not 0 <= sec < len(curve) for sec, _ in changes
        ):
            raise ValueError("Invalid anonymous family trajectory")
        for sec, net in changes:
            events[sec] += repeats * net
    running = 0
    for sec, row in enumerate(curve):
        running += events[sec]
        if (
            row["seconds"] != sec
            or running != row["confirmed"]["L6"] - row["confirmed"]["L5"]
        ):
            raise ValueError("Family trajectories do not reproduce the paired curve")
        observed.append(running / tasks)
    rng, deviations = random.Random(SEED), []
    for _ in range(DRAW_COUNT):
        picks = Counter(rng.choices(clusters, k=len(clusters)))
        count, events = 0, [0] * len(curve)
        for (size, changes), repeats in picks.items():
            count += size * repeats
            for sec, delta in changes:
                events[sec] += delta * repeats
        net, maximum = 0, 0.0
        for event, original in zip(events, observed, strict=True):
            net += event
            maximum = max(maximum, abs(net / count - original))
        deviations.append(maximum)
    cap = sorted(deviations)[math.ceil(0.95 * len(deviations)) - 1]
    return {
        "contrast": "L6_minus_L5_confirmed_rates",
        "bootstrap_seed": SEED,
        "bootstrap_replicates": DRAW_COUNT,
        "critical_sup_absolute_rate_deviation": cap,
        "anonymous_family_event_histogram": [
            [n, list(changes), count]
            for (n, changes), count in sorted(cluster_types.items())
        ],
        "band_by_second": [
            [max(-1.0, delta - cap), min(1.0, delta + cap)] for delta in observed
        ],
    }


def verify_public(report):
    band = report["paired_simultaneous_band"]
    rows = band["anonymous_family_event_histogram"]
    clusters = {
        (size, tuple(map(tuple, events))): repeat for size, events, repeat in rows
    }
    if len(clusters) != len(rows) or sum(clusters.values()) != report["families"]:
        raise ValueError("Invalid public family frequencies")
    replayed = replay_band(
        report["terminal_by_inclusive_executor_deadline"],
        report["assigned_per_arm"],
        clusters,
    )
    # Compare the JSON representation because the published tuples are arrays.
    if json.loads(json.dumps(replayed)) != band:
        raise ValueError("The simultaneous band did not reproduce")


def analyze(batch, vault):
    published = json.loads(
        verified(exact.TABLES / "formal_content_button_exact.json", EXACT_SHA)
    )
    frozen_cost = json.loads(
        verified(exact.TABLES / "six_arm_cost_frontier.json", COST_SHA)
    )
    roster, artifacts, joint, _ = exact.joined_decisions(batch, vault)
    if (
        exact.decision_digest(artifacts, joint)
        != published["private_seat_decisions_sha256"]
    ):
        raise ValueError("The joint quality index differs from its publication")
    times = signed_times(batch, artifacts)
    bins = {key: whole_second(row["elapsed_ms"]) for key, row in times.items()}
    curve = deadline_counts(roster, joint, bins)
    costs = cost_panel(roster, joint, times, frozen_cost)
    differences = [
        times[t, "L5"]["elapsed_ms"] - times[t, "L6"]["elapsed_ms"]
        for t in roster
        if all(joint[t, a, FINAL]["joint"] == "pass" for a in ("L5", "L6"))
    ]
    return {
        "scope": "All assigned tasks of the frozen formal batch. Exploratory joint proxy of technical, content and emitted-button evidence; use original terminal executor clocks, which end before capture and review. No timed cancellation was executed.",
        "missingness": "The fixed executor-completion clock gates both known and possible successes at each inclusive second. Unknown proxy outcomes completing by the cutoff may contribute to the upper count only. The bootstrap describes obtained confirmations and is separate from these finite-cohort missingness bounds.",
        "unit_cost_scope": "All actual executions, including rejected or slow work, contribute their measured charge. Unknown meters are treated as nonnegative and without a finite public upper bound. A qualifying card means this exploratory joint proxy. No invoice or true cancellation cost is implied.",
        "assigned_per_arm": len(roster),
        "families": len({r["family"] for r in roster.values()}),
        "terminal_by_inclusive_executor_deadline": curve,
        "paired_simultaneous_band": simultaneous_band(roster, joint, bins, curve),
        "both_joint_confirmed_executor_time": {
            "paired_cases": len(differences),
            "median_l5_minus_l6_ms": median(differences),
            "l6_faster_cases": sum(d > 0 for d in differences),
        },
        "resource_accounting": costs,
        "source_sha256": {
            "exact_quality": EXACT_SHA,
            "cost_aggregate": COST_SHA,
            **native.SOURCE,
        },
        "new_model_calls": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--batch", type=Path)
    mode.add_argument("--public", type=Path)
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.public:
        if args.vault or args.out:
            parser.error("Public verification has no private input or output")
        verify_public(json.loads(args.public.read_bytes()))
        print("Reproduced the paired deadline band from anonymous family frequencies")
    else:
        if (
            not args.vault
            or not args.out
            or not args.out.resolve().is_relative_to(args.vault.resolve())
        ):
            parser.error("Verify the anonymous report in custody before release")
        save_once(args.out, analyze(args.batch, args.vault))
