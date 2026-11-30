"""Six-arm observed final technical acceptance by an inclusive executor deadline.

Custodians can regenerate anonymous one-second bins from the frozen ledgers.
Readers need only the published bins and cost table to recompute the curves.
"""

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

ARMS = ("L1", "L2", "L3", "L4", "L5", "L6")
STATES = {
    "accepted": "accepted",
    "stage_rejected": "rejected",
    "geometry_unresolved": "rejected",
    "artifact_checks_rejected": "rejected",
    "geometry_unknown": "unknown",
    "callback_failed": "unknown",
}
PINS = {
    "analysis/roster.jsonl": "ffcecb4ce1cf0f0fb0ea9e3a43140c1b119420f619d335ad621bd2063e9a39c2",
    "tech_metrics/continuation_final/seats.private.jsonl": "8a14e60a953e8b7e445df7985c7512ceefff94f0fcc404cc62bf6a6c51f83e72",
}
TABLES = Path(__file__).resolve().parents[4] / "paper/out/tables"
METHOD = {
    "endpoint": "Obtained final common technical acceptance by executor completion on one original assigned run. All 219 tasks remain in every arm's denominator.",
    "time": "Original elapsed_ms includes network waits and early exits, ending before device rendering. This analysis does not stop, restart or simulate cancelling the executor.",
    "grid": "Every whole second from zero through the ceiling of the latest timed acceptance across all six arms. Equality with the deadline counts.",
    "unavailable": "Rejected, unknown, and accepted without a measured duration do not contribute to timed successes. Outcome and timing gaps are counted separately.",
    "interpretation": "Descriptive post-hoc sensitivity on the frozen cohort. No deployment deadline, tuned crossover, visual quality or action delivery criterion was registered here.",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def whole_second(ms):
    require(
        type(ms) in (int, float) and math.isfinite(ms) and ms >= 0,
        "Invalid executor time",
    )
    return math.ceil(ms / 1000)


def tally(roster, seats):
    tasks = {row["task_id"] for row in roster}
    require(len(tasks) == len(roster) == 219, "Expected all registered tasks")
    by_arm = {arm: {} for arm in ARMS}
    outcomes = {arm: Counter() for arm in ARMS}
    for row in seats:
        arm, task = row["arm"], row["task_id"]
        require(arm in by_arm and task in tasks, "Unexpected seat")
        require(
            task not in by_arm[arm] and row["status"] in STATES,
            "Duplicate or invalid seat",
        )
        state = STATES[row["status"]]
        ms = row["elapsed_ms"]
        cutoff = whole_second(ms) if ms is not None else None
        by_arm[arm][task] = cutoff if state == "accepted" else None
        outcomes[arm][state] += 1
        outcomes[arm]["missing_executor_time"] += ms is None
        outcomes[arm]["accepted_without_time"] += state == "accepted" and ms is None
    require(
        all(set(rows) == tasks for rows in by_arm.values()),
        "Incomplete six-arm allocation",
    )
    arms = {}
    for arm, rows in by_arm.items():
        counts = Counter(s for s in rows.values() if s is not None)
        arms[arm] = {
            "outcomes": {
                k: outcomes[arm][k]
                for k in (
                    "accepted",
                    "rejected",
                    "unknown",
                    "missing_executor_time",
                    "accepted_without_time",
                )
            },
            "first_grid_second_and_count": [list(x) for x in sorted(counts.items())],
        }
    pairs = Counter((by_arm["L5"][t], by_arm["L6"][t]) for t in tasks)
    # Give null a stable position after all measured times, without a public case key.
    paired = sorted(
        pairs, key=lambda pair: tuple(math.inf if s is None else s for s in pair)
    )
    return {
        "arms": arms,
        "paired_first_grid_second_L5_L6_and_count": [
            [a, b, pairs[a, b]] for a, b in paired
        ],
    }


def curve(observations, assigned, reference):
    def count(n):
        return type(n) is int and n >= 0

    require(
        reference["source_sha256"]["seats"]
        == PINS["tech_metrics/continuation_final/seats.private.jsonl"],
        "Reference cost table uses a different seat ledger",
    )
    require(set(observations["arms"]) == set(ARMS), "Expected the six registered arms")
    hist = {}
    for arm in ARMS:
        r = observations["arms"][arm]
        rows = r["first_grid_second_and_count"]
        require(
            all(count(s) and count(n) and n > 0 for s, n in rows),
            "Invalid seconds or frequency",
        )
        h = dict(rows)
        require(len(rows) == len(h), "Duplicate time bin")
        hist[arm] = h
        state = r["outcomes"]
        require(all(count(v) for v in state.values()), "Invalid outcome count")
        require(
            state["rejected"] + state["accepted"] + state["unknown"] == assigned,
            "Outcome denominator differs",
        )
        require(
            state["accepted_without_time"] <= state["missing_executor_time"] <= assigned
            and sum(h.values()) + state["accepted_without_time"] == state["accepted"],
            "Timed and untimed outcomes differ",
        )
        ref = reference["all_assigned"][arm]
        require(
            (assigned, state["accepted"], state["unknown"])
            == (ref["assigned"], ref["technical_pass"], ref["unknown_technical"]),
            "Frozen formal totals differ",
        )

    pairs = {}
    for a, b, n in observations["paired_first_grid_second_L5_L6_and_count"]:
        require(
            (a is None or count(a)) and (b is None or count(b)) and count(n) and n > 0,
            "Invalid paired observation",
        )
        require((a, b) not in pairs, "Duplicate paired bin")
        pairs[a, b] = n
    require(sum(pairs.values()) == assigned, "Paired denominator differs")
    for i, arm in enumerate(("L5", "L6")):
        marginal = Counter()
        for pair, n in pairs.items():
            if pair[i] is not None:
                marginal[pair[i]] += n
        require(dict(marginal) == hist[arm], "Paired and arm time bins disagree")

    last = max((s for h in hist.values() for s in h), default=0)
    results = []
    for sec in range(last + 1):
        success = {
            arm: sum(n for s, n in h.items() if s <= sec) for arm, h in hist.items()
        }
        both = sum(
            n
            for (a, b), n in pairs.items()
            if a is not None and a <= sec and b is not None and b <= sec
        )
        l5, l6 = success["L5"], success["L6"]
        results.append(
            {
                "seconds": sec,
                "obtained": success,
                "L5_L6": {
                    "both": both,
                    "L5_only": l5 - both,
                    "L6_only": l6 - both,
                    "neither_obtained": assigned - l5 - l6 + both,
                },
            }
        )
    return results


def read_frozen(root, name):
    raw = (root / name).read_bytes()
    require(
        hashlib.sha256(raw).hexdigest() == PINS[name], "Frozen ledger digest differs"
    )
    return [json.loads(line) for line in raw.splitlines()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument(
        "--public",
        type=Path,
        help="Recompute the published curves from their anonymous bins",
    )
    inputs.add_argument("--batch", type=Path, help="Custodian's frozen six-arm batch")
    parser.add_argument(
        "--reference", type=Path, default=TABLES / "six_arm_cost_frontier.json"
    )
    parser.add_argument(
        "--output", type=Path, help="Create a new aggregate when reading the batch"
    )
    args = parser.parse_args()
    reference = json.loads(args.reference.read_bytes())
    if args.public:
        require(args.output is None, "Public mode verifies an existing aggregate")
        packet = json.loads(args.public.read_bytes())
        require(
            packet["assigned_per_arm"] == 219
            and packet["source_sha256"] == PINS
            and packet["schema"] == "formal-deadline-yield-v1"
            and packet["method"] == METHOD,
            "Different analysis identity",
        )
        results = curve(packet["observations"], 219, reference)
        require(packet["by_deadline"] == results, "Published cutoff curves differ")
    else:
        observations = tally(*(read_frozen(args.batch, k) for k in PINS))
        results = curve(observations, 219, reference)
        packet = {
            "schema": "formal-deadline-yield-v1",
            "assigned_per_arm": 219,
            "method": METHOD,
            "source_sha256": PINS,
            "observations": observations,
            "by_deadline": results,
        }
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="\n") as f:
                json.dump(packet, f, ensure_ascii=False, indent=2)
                f.write("\n")
        else:
            require(
                packet
                == json.loads((TABLES / "formal_deadline_yield.json").read_bytes()),
                "Published aggregate differs from frozen batch",
            )
    print(
        f"Verified {len(results)} whole-second cutoffs across six arms and 219 assigned tasks."
    )


if __name__ == "__main__":
    main()
