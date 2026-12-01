"""Summarize a paired four-arm development run, including unobserved seats."""

import argparse
import json
import math
import re
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path
from statistics import median

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms.preregistered.paired_stats import analyze_pairs

ARMS = ("L5", "L5b", "L5c", "L6")
SIZES = ("2x2", "2x4")
DECISIONS = {"pass": True, "fail": False, "unknown": None}
CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
SHA = re.compile(r"[0-9a-f]{64}")


def read_lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines() if line]


def sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def seat_index(roster, observations):
    index = {}
    plans = {}
    for seat in observations:
        task, arm, verdict = seat["task_id"], seat["arm"], seat["verdict"]
        subject = roster.get(task)
        if (
            subject is None
            or (task, arm) in index
            or arm not in ARMS
            or verdict not in DECISIONS
            or seat["input_sha256"] != subject["input_sha256"]
            or not CODE.fullmatch(seat["reason_code"])
        ):
            raise ValueError("Unmatched, duplicated or invalid layout observation")
        plan, artifact = seat["plan_sha256"], seat.get("artifact_sha256")
        if plan is None:
            if verdict != "unknown":
                raise ValueError("A layout verdict requires a fixed shared plan")
        elif not sha(plan) or plans.setdefault(task, plan) != plan:
            raise ValueError("Arms used different plans for one request")
        if (verdict == "pass" or artifact is not None) and not sha(artifact):
            raise ValueError("A successful layout requires its native artifact digest")
        elapsed = seat.get("layout_ms")
        if elapsed is not None and (
            type(elapsed) not in (float, int)
            or not math.isfinite(elapsed)
            or elapsed < 0
        ):
            raise ValueError("Invalid observed layout time")
        for field in ("model_calls", "total_tokens"):
            value = seat.get(field)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Invalid observed model use")
        index[task, arm] = seat
    return index


def arm_totals(seats):
    verdicts = Counter(s["verdict"] for s in seats)
    elapsed = [s["layout_ms"] for s in seats if s.get("layout_ms") is not None]
    usage = {}
    for field in ("model_calls", "total_tokens"):
        measured = [s[field] for s in seats if s.get(field) is not None]
        usage[field] = {
            "observed": len(measured),
            "sum": sum(measured) if measured else None,
        }
    return {
        **{k: verdicts[k] for k in DECISIONS},
        "non_passing_reasons": dict(
            sorted(
                Counter(
                    s["reason_code"] for s in seats if s["verdict"] != "pass"
                ).items()
            )
        ),
        "layout_ms_observed": len(elapsed),
        "layout_ms_median": median(elapsed) if elapsed else None,
        **usage,
    }


def compare(subjects, index):
    def verdict(task, arm):
        return DECISIONS[index[task, arm]["verdict"]]

    arms = {
        arm: arm_totals([index[r["task_id"], arm] for r in subjects]) for arm in ARMS
    }
    pairs = {}
    for left, right in combinations(ARMS, 2):
        rows = [
            {
                "family": r["family_id"],
                "input_sha256": r["input_sha256"],
                "left": verdict(r["task_id"], left),
                "right": verdict(r["task_id"], right),
            }
            for r in subjects
        ]
        pair = analyze_pairs(rows, descriptive=True)
        pairs[f"{right}_minus_{left}"] = {
            key: pair[key]
            for key in (
                "n_known",
                "n_unknown",
                "paired_table",
                "effect",
                "effect_bounds",
            )
        }
    reference = pairs["L6_minus_L5"]
    gaps = reference["paired_table"]["left_only"]
    if gaps:
        coverage = "observed_program_gap"
    elif reference["n_unknown"]:
        coverage = "unknown_pairs_remain"
    elif not arms["L5"]["pass"]:
        coverage = "no_model_passes_to_test"
    else:
        coverage = "covers_model_successes_on_this_cohort"
    return {
        "assigned": len(subjects),
        "families": len({r["family_id"] for r in subjects}),
        "arms": arms,
        "pairs": pairs,
        "L6_coverage_relative_to_L5": coverage,
    }


def summarize(roster, observations):
    records = {row["task_id"]: row for row in roster}
    if (
        not records
        or len(records) != len(roster)
        or len({r["input_sha256"] for r in roster}) != len(records)
        or any(not sha(r["input_sha256"]) or r["size"] not in SIZES for r in roster)
    ):
        raise ValueError("Invalid frozen request roster")
    index = seat_index(records, observations)
    for task in records:
        for arm in ARMS:
            index.setdefault(
                (task, arm), {"verdict": "unknown", "reason_code": "not_observed"}
            )
    cohorts = {"all": roster}
    for size in SIZES:
        members = [r for r in roster if r["size"] == size]
        if members:
            cohorts[size] = members
    return {
        "scope": "Technical layout evidence on the fixed development cohort",
        "cohorts": {name: compare(members, index) for name, members in cohorts.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roster", type=Path, help="Frozen raw-request roster JSONL")
    parser.add_argument("observations", type=Path, help="Technical verdicts JSONL")
    args = parser.parse_args()
    rows = read_lines(args.roster)
    if len(rows) != 92:
        parser.error("The registered development experiment requires 92 real tasks.")
    print(json.dumps(summarize(rows, read_lines(args.observations)), indent=2))


if __name__ == "__main__":
    main()
