"""Rebuild the formal technical, timing and metered cost columns from anonymous counts."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms.cost_frontier import TECH_LEDGER, usage
from six_arms.formal_deadline_yield import PINS, require
from six_arms.paired_resource_differences import elapsed_microseconds
from six_arms.public_layout_distributions import bin_times, get_quantiles
from six_arms.technical_yield import ARMS, DECISION, read_lines

TABLES = Path(__file__).resolve().parents[4] / "paper/out/tables"
NAME = "formal_table_observations.json"
SCHEMA = "formal-technical-resource-observations-v1"
METER = (
    "intents",
    "metered",
    "known_attempts",
    "unknown_attempt_intents",
    "input_tokens",
    "output_tokens",
)
OUTCOMES = {
    "no_change": {"accepted"},
    "repaired": {"accepted"},
    "not_reached": {"stage_rejected", "callback_failed"},
    "unresolved": {"geometry_unresolved"},
    "skipped_source_check": {"artifact_checks_rejected"},
    "unsupported": {"geometry_unknown"},
}


def from_custody(batch):
    rows = read_lines(batch / TECH_LEDGER, PINS[TECH_LEDGER])
    roster_path = "analysis/roster.jsonl"
    tasks = {r["task_id"] for r in read_lines(batch / roster_path, PINS[roster_path])}
    require(len(tasks) == 219, "Formal task roster differs")
    result = {}
    for arm in ARMS:
        seats = [r for r in rows if r["arm"] == arm]
        require(
            len(seats) == len(tasks) and {r["task_id"] for r in seats} == tasks,
            "Wrong arm roster",
        )
        exits = Counter()
        times = defaultdict(list)
        meters = defaultdict(Counter)
        for row in seats:
            exit_status, status = row["exit_status"], row["status"]
            require(
                row["state"] == "terminal"
                and status in OUTCOMES.get(exit_status, ())
                and row["first_emitted"] is (exit_status != "not_reached"),
                "Unexpected terminal disposition",
            )
            exits[exit_status, status] += 1
            micros = elapsed_microseconds(row["elapsed_ms"])
            times["assigned"].append(micros)
            outcome = DECISION[status]
            if outcome == "pass":
                times["accepted"].append(micros)
            calls = row["calls"]
            tokens, missing = usage(calls)
            meters[outcome].update(
                intents=len(calls),
                metered=len(calls) - missing,
                known_attempts=sum(
                    c["attempts"] for c in calls if c["attempts"] is not None
                ),
                unknown_attempt_intents=sum(c["attempts"] is None for c in calls),
                input_tokens=tokens["prompt_tokens"],
                output_tokens=tokens["completion_tokens"],
            )
        result[arm] = {
            "exit_counts": [[e, s, n] for (e, s), n in sorted(exits.items())],
            "executor_rank_blocks_us": {k: bin_times(v) for k, v in times.items()},
            "meter_by_terminal_decision": {
                k: dict(v) for k, v in sorted(meters.items())
            },
        }
    require(len(tasks) * len(ARMS) == len(rows), "Unexpected additional seats")
    return {
        "schema": SCHEMA,
        "source_sha256": PINS,
        "timing": "Historical executor microseconds, including waits and early stops, excluding native rendering. Sorted rank blocks give [count, mean]; cuts preserve the median for assigned and technically accepted seats separately.",
        "meter": "Sums of provider-reported usage, grouped by terminal technical decision. Unknown usage and physical attempts are not imputed. No prices, item identifiers, cross-arm links, content or visual decisions are published.",
        "arms": result,
    }


def reproduce(data):
    require(data["schema"] == SCHEMA and data["source_sha256"] == PINS, "Unknown input")
    require(set(data["arms"]) == set(ARMS), "Missing or extra arm")
    results = {}
    for arm in ARMS:
        observation = data["arms"][arm]
        counts = Counter()
        seen = set()
        for exit_status, status, n in observation["exit_counts"]:
            require(
                status in OUTCOMES.get(exit_status, ())
                and (exit_status, status) not in seen
                and type(n) is int
                and n > 0,
                "Invalid or duplicate exit count",
            )
            seen.add((exit_status, status))
            counts["assigned"] += n
            counts["emitted"] += n * (exit_status != "not_reached")
            counts["first"] += n * (exit_status == "no_change")
            counts[DECISION[status]] += n
        require(counts["assigned"] == 219, "Wrong assigned denominator")
        blocks = observation["executor_rank_blocks_us"]
        all_times, passed_times = (
            get_quantiles(blocks["assigned"]),
            get_quantiles(blocks["accepted"]),
        )
        require(
            (all_times["n"], passed_times["n"]) == (counts["assigned"], counts["pass"]),
            "Timing denominator differs",
        )
        # With at most 219 members, six fractional digits in the block means
        # preserve the sum to much less than half a microsecond.
        total_us = round(sum(n * mean for n, mean in blocks["assigned"]))
        meter = Counter()
        by_decision = observation["meter_by_terminal_decision"]
        require(
            set(by_decision) == {s for s in ("pass", "fail", "missing") if counts[s]},
            "Wrong meter population",
        )
        for values in by_decision.values():
            require(
                set(values) == set(METER)
                and all(type(v) is int and v >= 0 for v in values.values()),
                "Invalid meter",
            )
            require(
                values["metered"] <= values["intents"]
                and values["unknown_attempt_intents"] <= values["intents"],
                "Invalid receipt denominator",
            )
            meter.update(values)
        results[arm] = {
            "assigned": counts["assigned"],
            "first_emitted": counts["emitted"],
            "first_direct_accept": counts["first"],
            "final_accept": counts["pass"],
            "unknown_final_status": counts["missing"],
            "median_executor_seconds_per_task": all_times["median"] / 1e6,
            "median_executor_seconds_per_accepted": passed_times["median"] / 1e6,
            "total_executor_seconds": total_us / 1e6,
            "seconds_per_final_accept": round(total_us / counts["pass"] / 1e6, 6),
            "request_intents": meter["intents"],
            "metered_requests": meter["metered"],
            "confirmed_physical_attempts": meter["known_attempts"],
            "intents_with_unknown_attempts": meter["unknown_attempt_intents"],
            "prompt_tokens": meter["input_tokens"],
            "completion_tokens": meter["output_tokens"],
            "total_tokens": meter["input_tokens"] + meter["output_tokens"],
        }
    return results


def check_published(results, folder):
    technical = json.loads((folder / "six_arm_evidence_20261128.json").read_bytes())[
        "formal_six_arm_technical_and_time"
    ]
    meter = json.loads((folder / "six_arm_cache_token_cost.json").read_bytes())["arms"]
    require(
        len(technical["rows"]) == len(ARMS), "Expected six published technical rows"
    )
    for arm, values in zip(ARMS, technical["rows"], strict=True):
        published = dict(zip(technical["columns"], values, strict=True))
        require(published.pop("arm") == arm, "Technical row order differs")
        expected = {
            **published,
            **{
                k: meter[arm][k]
                for k in (
                    "metered_requests",
                    "prompt_tokens",
                    "completion_tokens",
                    "total_tokens",
                )
            },
        }
        require(
            all(results[arm][k] == v for k, v in expected.items()),
            f"Published cells differ for {arm}",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", type=Path, default=TABLES / NAME)
    parser.add_argument(
        "--from-custody",
        type=Path,
        help="Compare the observations with the frozen ledger",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write new anonymous observations from custody",
    )
    args = parser.parse_args()
    if args.write and not args.from_custody:
        parser.error("--write requires --from-custody")
    if args.from_custody:
        fresh = from_custody(args.from_custody)
        if args.write:
            with args.observations.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(
                    json.dumps(fresh, ensure_ascii=False, indent=2, allow_nan=False)
                    + "\n"
                )
        require(
            fresh == json.loads(args.observations.read_bytes()),
            "Custody projection differs",
        )
    result = reproduce(json.loads(args.observations.read_bytes()))
    check_published(result, args.observations.parent)
    print(json.dumps(result, indent=2))
