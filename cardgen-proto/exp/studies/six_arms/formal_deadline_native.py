"""Compare observed technical and native control outcomes at original execution times."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from six_arms.cost_frontier import NATIVE_LEDGER, TECH_LEDGER
from six_arms.formal_deadline_yield import ARMS, PINS, TABLES, require, whole_second
from six_arms.preregistered.paired_stats import _cluster_bootstrap

ENDPOINT = "pre_score_evidence/endpoint/observations.private.jsonl"
SOURCE = {
    **PINS,
    NATIVE_LEDGER: "a4ceaee6a1b502865a9628362ed19c5f9c52f443470d63316ed5d5ffc18b5432",
    ENDPOINT: "620c51e4c95436dfa15b0cf2bd429ece8cd873b88716d481a3f7f3afc047fad2",
}
FINAL = "after_common_repair"
POINTS = ((5, "L6", "L1"), (6, "L5", "L1"), (7, "L1", "L5"), (8, "L1", "L5"))
TABLE = TABLES / "formal_deadline_native.json"


def read(root, name):
    raw = (root / name).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SOURCE[name], "Frozen source changed")
    return (
        json.loads(raw)
        if name == NATIVE_LEDGER
        else [json.loads(s) for s in raw.splitlines()]
    )


def indexed(rows, key):
    index = {key(row): row for row in rows}
    require(len(index) == len(rows), "Repeated formal observation")
    return index


def join(roster, technical, native, endpoints):
    by_task = indexed(roster, lambda r: r["task_id"])
    keys = {(t, a) for t in by_task for a in ARMS}
    require(len(by_task) == 219, "Expected the frozen 219-task roster")

    def seat(r):
        return r["task_id"], r["arm"]

    tech = indexed(technical, seat)
    obs = indexed([r for r in native if r["checkpoint"] == FINAL], seat)
    physical = indexed([r for r in endpoints if r["checkpoint"] == FINAL], seat)
    require(
        tech.keys() == obs.keys() == physical.keys() == keys, "Incomplete formal join"
    )
    grid = {}
    for key, row in tech.items():
        screen, end = obs[key], physical[key]
        status = row["status"] == "accepted"
        native_pass = screen["complete_no_leaf_box_issue"]
        require(
            row["state"] == "terminal"
            and status == screen["tech_pass"]
            and screen["artifact_sha256"] == end["artifact_sha256"]
            and bool(end["artifact_sha256"]) == row["final_present"]
            and (not native_pass or screen["capture"]),
            "Native result is not for this execution's final artifact",
        )
        grid[key] = {
            "second": whole_second(row["elapsed_ms"])
            if row["elapsed_ms"] is not None
            else None,
            "technical": status,
            "native_control": native_pass,
            "technical_and_native_control": status and native_pass,
            "captured": screen["capture"],
        }
    return by_task, grid


def before(row, endpoint, seconds):
    return row[endpoint] and row["second"] is not None and row["second"] <= seconds


def point_comparison(tasks, grid, seconds, left, right):
    groups = defaultdict(lambda: [0, 0])
    pairs = Counter()
    for t, row in tasks.items():
        a, b = (
            before(grid[t, arm], "native_control", seconds) for arm in (left, right)
        )
        pairs[a, b] += 1
        group = groups[row["family"]]
        group[0] += int(b) - int(a)
        group[1] += 1
    # Resample whole families. Anonymous group frequencies can reproduce this order.
    counts = Counter(tuple(g) for g in groups.values())
    bootstrap = _cluster_bootstrap(
        sorted(tuple(g) for g in groups.values()), 10_000, 20261124
    )
    return {
        "seconds": seconds,
        "contrast": right + "_minus_" + left,
        "obtained_both": pairs[True, True],
        "left_only": pairs[True, False],
        "right_only": pairs[False, True],
        "neither_observed": pairs[False, False],
        "difference": (pairs[False, True] - pairs[True, False]) / len(tasks),
        "clusters": [[net, size, n] for (net, size), n in sorted(counts.items())],
        "pointwise_bootstrap": bootstrap,
    }


def summarize(tasks, grid, reference):
    axes = ("technical", "native_control", "technical_and_native_control")
    rows = {}
    for arm in ARMS:
        slots = [grid[t, arm] for t in tasks]
        counts = {axis: sum(s[axis] for s in slots) for axis in axes}
        expected = reference["all_assigned"][arm]
        require(
            (len(slots), counts["technical"], counts["native_control"])
            == (
                expected["assigned"],
                expected["technical_pass"],
                expected["native_screen_pass"],
            ),
            "Final totals do not match the existing audit",
        )
        rows[arm] = counts | {
            "missing_duration": sum(s["second"] is None for s in slots),
            "no_native_capture": sum(not s["captured"] for s in slots),
        }
    last = max(max(8, s["second"] or 0) for s in grid.values())
    deadlines = []
    for sec in range(last + 1):
        counts = {
            axis: {
                arm: sum(before(grid[t, arm], axis, sec) for t in tasks) for arm in ARMS
            }
            for axis in axes
        }
        deadlines.append({"seconds": sec, **counts})
    return {
        "method": "Observed terminal outcomes joined to recorded executor elapsed time before device capture. Counts are descriptive on the full assigned cohort. First-frame native control evidence covers text and leaf rectangles; lack of evidence is not a failed complete-delivery verdict. Point intervals are supplementary and not simultaneous.",
        "source_sha256": SOURCE,
        "assigned_per_arm": len(tasks),
        "families": len({r["family"] for r in tasks.values()}),
        "terminal": rows,
        "by_inclusive_executor_deadline": deadlines,
        "selected_native_control_point_comparisons": [
            point_comparison(tasks, grid, sec, left, right)
            for sec, left, right in POINTS
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.batch
    tasks, grid = join(
        *(
            read(root, name)
            for name in ("analysis/roster.jsonl", TECH_LEDGER, NATIVE_LEDGER, ENDPOINT)
        )
    )
    reference = json.loads((TABLES / "six_arm_cost_frontier.json").read_bytes())
    require(
        reference["source_sha256"]["seats"] == SOURCE[TECH_LEDGER]
        and reference["source_sha256"]["native"] == SOURCE[NATIVE_LEDGER],
        "Reference source mismatch",
    )
    result = summarize(tasks, grid, reference)
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    else:
        require(result == json.loads(TABLE.read_bytes()), "Published curve differs")
    print(json.dumps(result["by_inclusive_executor_deadline"][5:9], ensure_ascii=False))


if __name__ == "__main__":
    main()
