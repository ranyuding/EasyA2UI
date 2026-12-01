"""Compare the observed L4→L5 gain to the four other adjacent changes."""

import argparse
import json
import random
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path
from statistics import quantiles

from . import formal_arm_content_yield as content
from .fixed_content_repeats import check
from .paired_delivery_bounds import verified

TABLE = content.TABLE.with_name("formal_adjacent_gains.json")
SOURCE_SHA = "a17c377d8dceff1b588a8a0e493138ddd02bce15b229d05b5298f0a08d4d4beb"
ARMS = content.ARMS
GEOMETRY = ("L4", "L5")
OTHERS = tuple(step for step in pairwise(ARMS) if step != GEOMETRY)
METRICS = ("technical", "joint")
PHASE = "after_common_repair"
REPLICATES = 20_000
SEED = 20261201
BONFERRONI_CUTS = 40 * len(OTHERS) * len(METRICS)


def weights(other):
    delta = Counter({"L4": -1, "L5": 1})
    before, after = other
    delta[before] += 1
    delta[after] -= 1
    return {arm: value for arm, value in delta.items() if value}


def family_histogram(states, roster, other, metric):
    coeff = weights(other)
    groups = defaultdict(list)
    for task, row in roster.items():
        observed = sum(
            value * (states[task, arm][metric] == "pass")
            for arm, value in coeff.items()
        )
        groups[row["family"]].append(observed)
    counts = Counter((len(rows), sum(rows)) for rows in groups.values())
    return [list(key) + [count] for key, count in sorted(counts.items())]


def summarize(histogram, arms, other, tasks, families):
    coeff = weights(other)
    point = sum(c * arms[a]["pass"] for a, c in coeff.items())
    low = point + sum(min(0, c) * arms[a].get("missing", 0) for a, c in coeff.items())
    high = point + sum(max(0, c) * arms[a].get("missing", 0) for a, c in coeff.items())
    check(
        all(len(b) == 3 and all(type(x) is int for x in b) for b in histogram)
        and histogram == sorted(histogram)
        and len({(n, d) for n, d, _ in histogram}) == len(histogram)
        and all(n >= 1 and abs(d) <= 2 * n and count > 0 for n, d, count in histogram)
        and sum(n * count for n, _, count in histogram) == tasks
        and sum(count for _, _, count in histogram) == families
        and sum(d * count for _, d, count in histogram) == point,
        "Anonymous family histogram disagrees with the source endpoint",
    )
    population = [(n, d) for n, d, count in histogram for _ in range(count)]
    rng = random.Random(SEED)
    sample_rates = []
    for _ in range(REPLICATES):
        sample = rng.choices(population, k=families)
        sample_rates.append(sum(d for _, d in sample) / sum(n for n, _ in sample))
    cuts = quantiles(sample_rates, n=BONFERRONI_CUTS, method="inclusive")
    return {
        "net_obtained_passes": point,
        "finite_net_bounds_allowing_missing": [low, high],
        "obtained_rate_gap_pp": round(100 * point / tasks, 4),
        "bonferroni_percentile_interval_pp": [
            round(100 * cuts[0], 4),
            round(100 * cuts[-1], 4),
        ],
        "family_histogram": histogram,
    }


def assemble(histograms, source):
    cohort = source["cohorts"]["all_assigned"]
    tasks, families = cohort["tasks"], cohort["families"]
    arms = cohort["phases"][PHASE]["arms"]
    metrics = {}
    for metric in METRICS:
        counts = {arm: arms[arm][metric] for arm in ARMS}
        gains = {
            left + "_" + right: counts[right]["pass"] - counts[left]["pass"]
            for left, right in pairwise(ARMS)
        }
        metrics[metric] = {
            "adjacent_net_obtained_passes": gains,
            "geometry_gain_minus_other_gain": {
                name: summarize(histograms[metric][name], counts, step, tasks, families)
                for step in OTHERS
                for name in ["_".join(step)]
            },
        }
    return {
        "schema": "formal-adjacent-gains-v1",
        "scope": "Exploratory final obtained-pass comparison of the previously registered L4/L5 change versus each other adjacent change. Joint pass requires technical acceptance, 80% reference-value coverage, and nonempty fully sourced numeric text. L1/L2 also changes the stage interface. End-to-end comparisons do not isolate stages or score complete delivery.",
        "inference": "Eight Bonferroni-adjusted percentile intervals based on paired task-family resampling. Sums in a draw use its own task count. Missing status is uncredited for observed rates only. The separate finite bounds let each unresolved arm outcome vary once, including arms shared by two changes.",
        "source_sha256": SOURCE_SHA,
        "resamples": REPLICATES,
        "seed": SEED,
        "assigned_tasks": tasks,
        "families": families,
        "metrics": metrics,
    }


def build(batch, vault, source):
    rows, roster, _ = content.score_checkpoints(batch, vault)
    check(content.report(rows, roster) == source, "Original six-arm composites differ")
    states = {(r["task"], r["arm"]): r for r in rows if r["phase"] == PHASE}
    return assemble(
        {
            metric: {
                "_".join(step): family_histogram(states, roster, step, metric)
                for step in OTHERS
            }
            for metric in METRICS
        },
        source,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--formal-root", type=Path)
    cli.add_argument("--emit-aggregate", action="store_true")
    args = cli.parse_args()
    source = json.loads(verified(content.TABLE, SOURCE_SHA))
    if args.formal_root:
        root = args.formal_root.resolve()
        result = build(root, root.parent, source)
    elif args.emit_aggregate:
        cli.error("Aggregate creation requires the original formal custody directory")
    else:
        saved = json.loads(TABLE.read_bytes())
        result = assemble(
            {
                metric: {
                    name: item["family_histogram"]
                    for name, item in data["geometry_gain_minus_other_gain"].items()
                }
                for metric, data in saved["metrics"].items()
            },
            source,
        )
    if args.emit_aggregate:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        check(
            result == json.loads(TABLE.read_bytes()), "Published adjacent gains differ"
        )
        print("Verified eight adjacent gain differences and their family intervals.")


if __name__ == "__main__":
    main()
