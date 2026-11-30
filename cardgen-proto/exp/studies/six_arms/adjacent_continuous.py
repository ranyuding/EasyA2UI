"""Adjacent-arm supplement for paired A2, B1 and B3 on the frozen formal roster."""

import argparse
import hashlib
import json
from collections import defaultdict
from itertools import product
from pathlib import Path

from six_arms.adjacent_yield import PAIRS, PRIMARY, holm
from six_arms.paired_resource_differences import (
    N_BOOT,
    PINS,
    SEED,
    TABLE,
    describe,
    metric_values,
)
from six_arms.technical_yield import ARMS, read_lines
from six_arms.web_geometry_stats import METRICS, PHASES, eligible, validate_row

GEOMETRY = "web_geometry_formal_20261128/edge_formal_observations.private.json"
GEOMETRY_SHA = "1a36df991ba39ecfa1c406bbd5bdeed25018e1e69da1f4ee57697bf009d77143"
RESOURCE_SCALES = {"executor_ms": 1000, "prompt_tokens": 1, "completion_tokens": 1}
SECONDARY = tuple(pair for pair in PAIRS if pair != PRIMARY)
PUBLISHED = TABLE.with_name("adjacent_continuous.json")


def adjust_four(raw):
    """Undefined tests retain their planned slot. Never report their placeholder as a p value."""
    if set(raw) != set(SECONDARY):
        raise ValueError("Expected the four secondary adjacent contrasts")
    adjusted = holm({pair: 1.0 if p is None else p for pair, p in raw.items()})
    return {pair: None if raw[pair] is None else adjusted[pair] for pair in SECONDARY}


def summarize_metric(families, values, metric, scale):
    comparisons = {}
    for pair in PAIRS:
        later, earlier = pair.split("-")
        differences = defaultdict(list)
        for task, family in families.items():
            a, b = values[task, later][metric], values[task, earlier][metric]
            if a is not None and b is not None:
                differences[family].append(a - b)
        details = describe(differences, len(families), scale)
        comparisons[pair] = {
            "measured_pairs": details["known_task_pairs"],
            "unmeasured_pairs": details["missing_task_pairs"],
            "measured_families": len(differences),
            "median_paired_difference": details.get("paired_median_difference"),
            "cluster_bootstrap_ci95": details.get(
                "task_weighted_cluster_bootstrap_ci95"
            ),
        }
        for name in ("query_signed_rank", "family_median_signed_rank"):
            result = details.get(name)
            comparisons[pair][name] = {
                "nonzero": result["nonzero"] if result else 0,
                "p": result["p_two_sided"] if result else None,
            }
    for name in ("query_signed_rank", "family_median_signed_rank"):
        adjusted = adjust_four({p: comparisons[p][name]["p"] for p in SECONDARY})
        for pair, row in comparisons.items():
            row[name]["holm_p_four_secondary"] = adjusted.get(pair)
    return comparisons


def analyze(roster, resources, geometry):
    families = {r["task_id"]: r["family"] for r in roster}
    if not families or len(families) != len(roster) or not all(families.values()):
        raise ValueError("Expected a unique roster with a family for each task")
    expected = set(product(families, ARMS))
    resource_grid = {(r["task_id"], r["arm"]): metric_values(r) for r in resources}
    if (
        set(resource_grid) != expected
        or len(resources) != len(expected)
        or any(r["state"] != "terminal" for r in resources)
    ):
        raise ValueError(
            "Expected exactly one terminal resource record per assigned seat"
        )
    geometry_grids = {phase: {} for phase in PHASES}
    for row in geometry:
        validate_row(row)
        task, arm, phase = row["task"], row["arm"], row["phase"]
        grid = geometry_grids[phase]
        if families.get(task) != row["family"] or (task, arm) in grid:
            raise ValueError("Geometry family mismatch or duplicate seat")
        grid[task, arm] = {m: row[m] if eligible(row) else None for m in METRICS}
    if any(set(grid) != expected for grid in geometry_grids.values()):
        raise ValueError(
            "Expected explicit measured or unavailable states for every geometry seat"
        )

    metrics = {
        "terminal": {
            m: summarize_metric(families, resource_grid, m, scale)
            for m, scale in RESOURCE_SCALES.items()
        }
    }
    for phase, grid in geometry_grids.items():
        metrics[phase] = {m: summarize_metric(families, grid, m, 1) for m in METRICS}
    return {
        "assigned_queries": len(families),
        "assigned_families": len(set(families.values())),
        "contrasts": "Later arm minus earlier arm. Negative differences indicate lower resource use or less CSS text overflow on the measured pairs.",
        "scope": "B1 uses terminal executor time including unsuccessful attempts and excludes rendering. B3 requires complete metering for both seats. A2 requires two measured text-bearing Edge/Blink artifacts at the same checkpoint; missing artifacts, unsupported outputs and empty trees are excluded.",
        "method": "Exact two-sided signed ranks on nonzero paired differences, with averaged tied ranks. The query test treats query signs as independent. The family sensitivity uses one median difference per family; both tests assume symmetric signs under their null. The task-weighted median interval resamples whole observed families and is marginal, not simultaneous.",
        "multiplicity": "Supplementary analysis applying the four secondary adjacent contrasts separately within each metric, checkpoint and test unit. The L5-L4 comparison is outside these families. Undefined p values (no measurements or all differences zero) occupy a slot with 1 for adjustment only and are reported as null. No study-wide or cross-metric adjustment or preregistered continuous primary endpoint is claimed.",
        "secondary_contrasts": list(SECONDARY),
        "bootstrap": {"replicates": N_BOOT, "seed": SEED},
        "source_sha256": {**PINS, GEOMETRY: GEOMETRY_SHA},
        "metrics": metrics,
    }


def frozen_report(root):
    raw = (root / GEOMETRY).read_bytes()
    if hashlib.sha256(raw).hexdigest() != GEOMETRY_SHA:
        raise ValueError("Frozen browser observations changed")
    roster, resources = (read_lines(root / name, sha) for name, sha in PINS.items())
    return analyze(roster, resources, json.loads(raw)["seats"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal_root", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        help="Write a new aggregate; default verifies the published table",
    )
    args = parser.parse_args()
    report = frozen_report(args.formal_root)
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(
                json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n"
            )
    elif json.loads(PUBLISHED.read_bytes()) != report:
        raise ValueError(
            "Published adjacent-arm supplement differs from the frozen observations"
        )
    print(
        "Verified five paired contrasts per metric and four planned secondary slots per adjustment."
    )
