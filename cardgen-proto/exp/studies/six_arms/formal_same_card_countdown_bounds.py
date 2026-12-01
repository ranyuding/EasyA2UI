"""Join the latest verified first-frame omission to the historical same-card comparison."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import formal_same_card_bounds as same
from . import formal_subday_countdown as countdown
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import save_once
from .paired_delivery_bounds import verified

SAME_SHA = "e064376efc6b7e530e8c3b524c24ead880b23bff442a92ecb3a1aeeb171c9f0d"
COUNTDOWN_SHA = "573428facb4a4f57d4ac468a4119cb60a1b75a71d0d1fa9da92c48b4dccf021f"
TABLE = same.TABLE.with_name("formal_same_card_countdown_bounds.json")
OMISSIONS = {"no_time_value", "time_label_only"}


def sources():
    historical = json.loads(verified(same.TABLE, SAME_SHA))
    updated = json.loads(verified(countdown.TABLE, COUNTDOWN_SHA))
    same.verify_public(historical)
    countdown.verify_public(updated)
    return historical["cohorts"], updated["cohorts"]


def checked_transition(batch, grid, states, phase, task, witness, frames):
    check(
        witness["only_days"], "The matched candidate registry supports a sub-day value"
    )
    case = witness["case"]
    result = states.copy()
    for arm in countdown.entries.ARMS:
        seat = task, arm, phase
        row = grid[seat]
        provenance = row["provenance"]
        check(
            (row["task_id"], row["arm"], row["checkpoint"]) == seat
            and (
                provenance["packaged_request_sha256"],
                provenance["raw_request_sha256"],
                provenance["registry_sha256"],
            )
            == (
                case["request_sha256"],
                case["original_sha256"],
                case["registry_sha256"],
            ),
            "Observation is not linked to this task, checkpoint and input",
        )
        verdict, identity = countdown.observe(batch, row, frames)
        check(
            verdict in OMISSIONS and identity is not None,
            "No witnessed first-frame omission",
        )
        capture = provenance["capture"]
        check(
            identity
            == (
                row["artifact_sha256"],
                capture["screenshot_sha256"],
                capture["proof_sha256"],
            ),
            "Native witness identity differs from the original observation",
        )
        check(states[seat] == "unknown", "New omission collides with resolved evidence")
        result[seat] = "fail"
    return result


def move_one_pair(bins, captures, matching):
    def key(row):
        return (*row["states"], *row["captures"], row["matching_card"])

    ledger = Counter({key(row): row["tasks"] for row in bins})
    old = ("unknown", "unknown", *captures, matching)
    new = ("fail", "fail", *captures, matching)
    check(
        ledger[old] > 0 and all(captures), "No captured unresolved pair in the baseline"
    )
    ledger[old] -= 1
    ledger[new] += 1
    return [
        {"states": [a, b], "captures": [ca, cb], "matching_card": eq, "tasks": n}
        for (a, b, ca, cb, eq), n in sorted(ledger.items())
        if n
    ]


def verify_public(table, historical, updated):
    check(
        table["source_sha256"]
        == {"historical_same_card": SAME_SHA, "countdown_witness": COUNTDOWN_SHA}
        and table["cohorts"].keys() == historical.keys() == updated.keys(),
        "Published join does not identify the two frozen source tables",
    )
    for key, rows in table["cohorts"].items():
        check(
            rows.keys() == historical[key].keys(),
            "Missing pair in an experimental checkpoint",
        )
        exact = updated[key]["direct_with_first_frame_omission"]
        for pair, row in rows.items():
            affected = row["affected_pair"]
            bins = move_one_pair(
                historical[key][pair]["direct"]["bins"],
                affected["captures"],
                affected["matching_card"],
            )
            check(
                row["bins"] == bins and row["summary"] == same.summarize(bins),
                "Paired bins no longer reconcile",
            )
            check(
                row["summary"]["unrestricted_net_bounds"]
                == exact["paired_bounds"][pair],
                "Wrong latest count-difference bound",
            )
            for i, arm in enumerate(pair.split("-")):
                margins = Counter()
                for b in bins:
                    margins[b["states"][i]] += b["tasks"]
                check(
                    margins == Counter(exact["arms"][arm]),
                    "Pair margins differ from the six-way evidence",
                )


def build(batch):
    historical, updated = sources()
    matched, _ = countdown.screen(batch)
    check(len(matched) == 1, "The pinned screen must identify one affected task")
    ((task, witness),) = matched.items()
    frames = countdown.frames.load_frame_index(batch)
    cohorts = {}
    for (
        key,
        tasks,
        phase,
        grid,
        earlier,
        scenarios,
    ) in countdown.previous.checked_cohorts(batch):
        states = scenarios["direct"]
        check(
            task in tasks
            and earlier["direct"]["total"]["fail"]
            == (373 if len(tasks) == 219 else 372),
            "Wrong historical checkpoint",
        )
        resolved = checked_transition(batch, grid, states, phase, task, witness, frames)
        check(
            countdown.previous.summarize(resolved, tasks, phase)
            == updated[key]["direct_with_first_frame_omission"],
            "Latest six-arm aggregate did not replay",
        )
        rows = cohorts[key] = {}
        for pair, predecessor in historical[key].items():
            other = pair.split("-")[1]
            pair_flags = same.pair_rows(batch, grid, tasks, phase, other)
            check(
                same.histogram(pair_flags, states, phase, other)
                == predecessor["direct"]["bins"],
                "Historical same-card evidence did not replay",
            )
            ca, cb, equal = pair_flags[task]
            bins = same.histogram(pair_flags, resolved, phase, other)
            rows[pair] = {
                "affected_pair": {"captures": [ca, cb], "matching_card": equal},
                "bins": bins,
                "summary": same.summarize(bins),
            }
    table = {
        "schema": "formal-same-card-countdown-bounds-v1",
        "source_sha256": {
            "historical_same_card": SAME_SHA,
            "countdown_witness": COUNTDOWN_SHA,
        },
        "scope": "Same-task observed first-frame omission, direct delivery evidence only. Both checkpoints and original/sensitivity denominators are reported separately.",
        "equal_outcome_sensitivity": "Treat byte-identical cards with matching first-frame evidence and no handlers as equal in eventual delivery. Their individual unknown outcomes remain unknown.",
        "visual_units_scope": "Captured positions with unresolved complete delivery, before subtracting separately completed reviews. Reuse between matching cards depends on an authorized reuse rule. These counts do not supply missing binding, business or action evidence.",
        "cohorts": cohorts,
    }
    verify_public(table, historical, updated)
    return table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out and args.formal_root is None:
        parser.error("Creating a table requires the frozen formal inputs")
    if args.formal_root:
        table = build(args.formal_root)
    else:
        table = json.loads(TABLE.read_bytes())
        verify_public(table, *sources())
    if args.out:
        save_once(args.out, table)
    elif args.formal_root:
        check(
            table == json.loads(TABLE.read_bytes()),
            "Published join differs from the replay",
        )
    print(
        json.dumps(
            {
                k: {
                    pair: r["summary"]["net_bounds_if_equal"]
                    for pair, r in value.items()
                }
                for k, value in table["cohorts"].items()
            }
        )
    )


if __name__ == "__main__":
    main()
