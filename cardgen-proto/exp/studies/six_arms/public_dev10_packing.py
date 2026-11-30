"""Recompute development layout outcomes from the published anonymous observations.

Only the Python standard library and the observations JSON are required.
"""

import argparse
import json
import math
from collections import Counter
from itertools import chain
from pathlib import Path
from statistics import mean, median

METHODS = ("baseline_L5b", "baseline_L5c", "enhanced_L5b", "enhanced_L5c")
TIES = ("both_same_native", "both_different_native", "neither_produced")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timing(values):
    require(
        values
        and all(
            type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values
        ),
        "Expected finite nonnegative timing observations",
    )
    return {"median": round(median(values), 3), "mean": round(mean(values), 3)}


def collect_stratum(block):
    verdicts = []
    for frequency, marks, tie in block["paired_verdict_frequencies"]:
        require(type(frequency) is int and frequency > 0, "Invalid frequency")
        require(
            len(marks) == len(METHODS) and set(marks) <= {"0", "1"},
            "Invalid pass vector",
        )
        require(
            tie in TIES and (tie != "neither_produced") == (marks[3] == "1"),
            "Inconsistent tie verdict",
        )
        verdicts.extend([(marks, tie)] * frequency)
    require(set(block["methods"]) == set(METHODS), "Incomplete method coverage")
    for index, method in enumerate(METHODS):
        obs = block["methods"][method]
        n = len(verdicts)
        passed = sum(marks[index] == "1" for marks, _ in verdicts)
        require(
            all(len(obs[k]) == n for k in ("local_ms", "layout_ms", "menu_class")),
            "Incomplete timing or menu",
        )
        require(
            len(obs["missing_arguments_on_pass"]) == passed,
            "Incomplete passing-seat observations",
        )
        require(
            set(obs["menu_class"]) <= {0, 1, 2}, "Menu must be zero, one or multiple"
        )
        require(
            all(type(x) is int and x >= 0 for x in obs["missing_arguments_on_pass"]),
            "Invalid argument count",
        )
        require(
            type(obs["new_calls"]) is int and obs["new_calls"] >= 0,
            "Invalid paired calls",
        )
        if method.endswith("L5c"):
            require(
                sum(x > 0 for x in obs["menu_class"]) == passed,
                "Screening and pass counts differ",
            )
    return verdicts


def assess(blocks):
    all_verdicts = list(chain.from_iterable(collect_stratum(b) for b in blocks))
    out = {"baseline": {}, "enhanced": {}}
    for i, method in enumerate(METHODS):
        mode, arm = method.split("_")
        obs = [block["methods"][method] for block in blocks]
        sizes = list(chain.from_iterable(s["menu_class"] for s in obs))
        missing = list(chain.from_iterable(s["missing_arguments_on_pass"] for s in obs))
        menu_field = (
            "feasible_skeletons_per_task"
            if arm == "L5c"
            else "eligible_skeletons_per_task_before_geometry"
        )
        out[mode][arm] = {
            "assigned": len(all_verdicts),
            "technical_pass": sum(marks[i] == "1" for marks, _ in all_verdicts),
            "selection_calls_required": sum(
                x > (1 if arm == "L5c" else 0) for x in sizes
            ),
            "new_calls_in_paired_replay": sum(s["new_calls"] for s in obs),
            "passing_seats_missing_action_arguments": sum(x > 0 for x in missing),
            "missing_action_arguments_on_passing_seats": sum(missing),
            "local_ms": timing([t for s in obs for t in s["local_ms"]]),
            "layout_ms": timing([t for s in obs for t in s["layout_ms"]]),
            menu_field: {
                "none": sizes.count(0),
                "one": sizes.count(1),
                "multiple": sizes.count(2),
            },
        }
    return out, all_verdicts


def joint(verdicts, left, right):
    cells = {"both": 0, "left_only": 0, "right_only": 0, "neither": 0}
    labels = {"00": "neither", "10": "left_only", "01": "right_only", "11": "both"}
    for marks, _ in verdicts:
        cells[labels[marks[left] + marks[right]]] += 1
    return cells


def recompute(data):
    require(
        data["schema"] == "dev10-anonymous-packing-v1"
        and tuple(data["method_order"]) == METHODS,
        "Unknown schema",
    )
    groups = data["strata"]
    require(
        set(groups) == {"strict_upstream", "owner_incomplete"},
        "Unknown planning strata",
    )
    cohorts, comparisons = {}, {}
    for name, blocks in (
        ("strict_upstream", [groups["strict_upstream"]]),
        ("all_including_conditional", list(groups.values())),
    ):
        cohorts[name], verdicts = assess(blocks)
        comparisons[name] = {
            "enhanced_L5b_vs_L5c": joint(verdicts, 2, 3),
            "baseline_vs_enhanced_L5b": joint(verdicts, 0, 2),
            "baseline_vs_enhanced_L5c": joint(verdicts, 1, 3),
        }
    require(
        len(verdicts) == 10
        and cohorts["strict_upstream"]["baseline"]["L5b"]["assigned"] == 7,
        "Wrong allocation",
    )
    ties = Counter(key for _, key in verdicts)
    repeat_count = data["tie_break"]["repeats_per_task_policy"]
    require(repeat_count == 5, "Unexpected timing repeat count")
    tie_times = {}
    for policy in ("first", "conditional"):
        rows = data["tie_break"]["layout_ms"][policy]
        require(
            len(rows) == len(verdicts) and all(len(v) == repeat_count for v in rows),
            "Missing tie-break sample",
        )
        for row in rows:
            timing(row)
        tie_times[policy] = timing([median(row) for row in rows])
    device = Counter()
    for n, origin, warning in data["capture_frequencies"]:
        require(
            type(n) is int
            and n > 0
            and origin in ("fresh_supplement", "frozen_host_capture")
            and type(warning) is bool,
            "Invalid capture frequency",
        )
        device["qualified_l5c_first_frames"] += n
        device["with_host_warnings"] += n * warning
        device[origin] += n
    enhanced = cohorts["all_including_conditional"]["enhanced"]["L5c"]
    require(
        device["qualified_l5c_first_frames"] == enhanced["technical_pass"],
        "Incomplete capture coverage",
    )
    calls = data["preliminary_calls_per_policy_window"]
    require(
        set(calls) == {"L5b", "L5c"} and all(len(v) == 2 for v in calls.values()),
        "Invalid call window",
    )
    for values in calls.values():
        require(
            all(type(v) is int and v >= 0 for v in values),
            "Invalid physical request count",
        )
    require(data["tie_break"]["new_calls"] == 0, "Expected an offline tie-break replay")
    return {
        "cohorts": cohorts,
        "paired_technical_pass": comparisons,
        "enhanced_l5c_device": dict(device),
        "preliminary_physical_requests_excluded_from_paired_table": {
            arm: sum(values) for arm, values in calls.items()
        },
        "first_feasible_vs_conditional_model_pick": {
            "assigned": len(verdicts),
            "technical_pass_each_policy": ties["both_same_native"]
            + ties["both_different_native"],
            **{name: ties[name] for name in TIES},
            "multiple_feasible": enhanced["feasible_skeletons_per_task"]["multiple"],
            "repeats_per_task_policy": repeat_count,
            "new_model_calls": data["tie_break"]["new_calls"],
            "estimated_layout_ms_from_per_task_medians": tie_times,
        },
    }


def check_published(result, published):
    for key in (
        "cohorts",
        "enhanced_l5c_device",
        "preliminary_physical_requests_excluded_from_paired_table",
    ):
        require(result[key] == published[key], "Published result differs: " + key)
    for k, v in result["first_feasible_vs_conditional_model_pick"].items():
        require(
            published["first_feasible_vs_conditional_model_pick"][k] == v,
            "Published tie-break differs: " + k,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    parser.add_argument("--check-published", type=Path)
    args = parser.parse_args()
    stats = recompute(json.loads(args.observations.read_bytes()))
    if args.check_published:
        check_published(stats, json.loads(args.check_published.read_bytes()))
    print(json.dumps(stats, indent=2, allow_nan=False))
