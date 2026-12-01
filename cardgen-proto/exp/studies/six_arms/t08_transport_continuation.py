"""Continue only untouched full T08 pairs after a sealed connection error."""

import argparse
import json
import os
from pathlib import Path

from . import t08_formal_runner as runner
from . import t08_paired_outcomes as outcomes
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import save_once
from .technical_yield import read_lines

OUTPUT = "t08_formal_after_connect_error_20261201"


def untouched_pairs(pairs, rows, terminal):
    check(
        terminal["status"] == "stopped_provider_receipt" and rows,
        "No sealed transport stop",
    )
    ledger = rows[-1]["ledger"]
    receipt = ledger["receipt"]
    check(
        ledger["state"] == "failed"
        and receipt.get("error_class") == "ConnectError"
        and receipt.get("transport_error_type") == "TransportUncertain"
        and all(
            receipt.get(k) is None
            for k in ("http_status", "request_id", "physical_attempts", "usage")
        )
        and ledger["raw_sha256"] is None
        and all(row["provider_completed"] for row in rows[:-1]),
        "Continuation permits only a sealed connection error without an HTTP reply",
    )
    expected = [(p["task"], a) for p in pairs for a in p["arms"]]
    check(
        [(r["task"], r["arm"]) for r in rows] == expected[: len(rows)],
        "Started prefix changed",
    )
    tail = pairs[(len(rows) + 1) // 2 :]
    check(bool(tail), "No untouched full pairs")
    return tail


def combined(batch, manifest, initial, continued, first_summary, tail_summary, hashes):
    roster = read_lines(batch / "analysis/roster.jsonl", outcomes.ROSTER)
    families = {r["task_id"]: r["family"] for r in roster}
    check(len(families) == len(roster), "Duplicate frozen family roster task")
    entries = initial + continued
    check(
        len({r["ledger"]["local_request_id"] for r in entries}) == len(entries),
        "Duplicate intent across segments",
    )
    replies = [
        r["ledger"]["receipt"]["request_id"] for r in entries if r["provider_completed"]
    ]
    check(len(replies) == len(set(replies)), "Duplicate provider reply across segments")
    report = outcomes.summarize(manifest["pairs"], entries, families)
    segments = []
    for summary in (first_summary, tail_summary):
        segments.append(
            {
                k: summary[k]
                for k in (
                    "status",
                    "assigned_pairs",
                    "provider_intents",
                    "known_physical_attempts",
                    "provider_stop",
                )
            }
        )
    return {
        **report,
        "experimental_scope": "Post-interruption continuation of only untouched adjacent pairs, same frozen inputs and prompt order.",
        "provider_intents": len(entries),
        "provider_replies": len(replies),
        "known_physical_attempts": sum(s["known_physical_attempts"] for s in segments),
        "unknown_intent_attempts": sum(
            r["ledger"]["receipt"].get("physical_attempts") is None for r in entries
        ),
        "segments": segments,
        "source_sha256": hashes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "run", "report"))
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--schedule-sha", required=True)
    parser.add_argument("--continuation-sha")
    args = parser.parse_args()
    vault, batch = args.vault.resolve(), args.batch.resolve()
    prep, manifest, tasks, original_binding = runner.load(
        vault, batch, args.schedule_sha
    )
    initial, initial_sha, first_summary = outcomes.read_completed_run(
        vault / runner.OUTPUT, prep, manifest, tasks, original_binding
    )
    remaining = untouched_pairs(manifest["pairs"], initial, first_summary)
    binding = {
        **original_binding,
        "continuation_code_sha256": digest(Path(__file__).read_bytes()),
        "prior_terminal_sha256": initial_sha,
        "untouched_pair_order_sha256": digest(canonical(remaining)),
        "maximum_intents": 2 * len(remaining),
    }
    continuation_sha = digest(canonical(binding))
    output = vault / OUTPUT
    check(output.resolve() == output, "Continuation must remain in custody")
    if args.mode == "check":
        print(
            json.dumps(
                {
                    **binding,
                    "continuation_sha256": continuation_sha,
                    "original_intents": len(initial),
                    "new_requests": 0,
                }
            )
        )
        return
    check(args.continuation_sha == continuation_sha, "Wrong continuation binding")
    remainder = {**manifest, "pairs": remaining}
    if args.mode == "run":
        check(
            bool(os.getenv(runner.pilot.KEY_VARIABLE)),
            "The registered official credential is unavailable",
        )
        issue = prep.transport.make_deepseek_issue(env_var=runner.pilot.KEY_VARIABLE)
        runner.run(prep, remainder, tasks, binding, output, issue, outcomes.LIVE)
    continued, tail_sha, tail_summary = outcomes.read_completed_run(
        output, prep, remainder, tasks, binding
    )
    report = combined(
        batch,
        manifest,
        initial,
        continued,
        first_summary,
        tail_summary,
        {
            "first_sealed_summary": initial_sha,
            "continuation_sealed_summary": tail_sha,
            "continuation": continuation_sha,
            "schedule": args.schedule_sha,
            "family_roster": outcomes.ROSTER,
        },
    )
    save_once(output / "paired_observations.public.json", report)
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "provider_intents",
                    "provider_replies",
                    "unknown_intent_attempts",
                    "segments",
                )
            }
        )
    )


if __name__ == "__main__":
    main()
