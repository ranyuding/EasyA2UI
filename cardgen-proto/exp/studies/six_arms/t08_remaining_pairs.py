"""Finish untouched T08 pairs in bounded windows and preserve prior incomplete pairs."""

import argparse
import json
import os
from pathlib import Path

from . import t08_formal_runner as runner
from . import t08_paired_outcomes as outcomes
from . import t08_transport_continuation as second
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import save_once
from .technical_yield import read_lines

OUTPUT = "t08_formal_remaining_pairs_20261201"
WINDOW = 20
MAX_CONNECTION_STOPS = 3


def previous(vault, prep, manifest, tasks, binding):
    first, first_sha, first_summary = outcomes.read_completed_run(
        vault / runner.OUTPUT, prep, manifest, tasks, binding
    )
    tail = second.untouched_pairs(manifest["pairs"], first, first_summary)
    tail_binding = {
        **binding,
        "continuation_code_sha256": digest(Path(second.__file__).read_bytes()),
        "prior_terminal_sha256": first_sha,
        "untouched_pair_order_sha256": digest(canonical(tail)),
        "maximum_intents": 2 * len(tail),
    }
    resumed, resumed_sha, resumed_summary = outcomes.read_completed_run(
        vault / second.OUTPUT, prep, {**manifest, "pairs": tail}, tasks, tail_binding
    )
    rest = second.untouched_pairs(tail, resumed, resumed_summary)
    return (
        rest,
        first + resumed,
        [(first_sha, first_summary), (resumed_sha, resumed_summary)],
    )


def ordered_remainder(pairs, rows, summary):
    if summary["status"] == "complete":
        check(len(rows) % 2 == 0 and rows, "A complete window must contain full pairs")
        return len(rows) // 2, False
    try:
        remaining = second.untouched_pairs(pairs, rows, summary)
    except ValueError:
        return len(pairs), True
    return len(pairs) - len(remaining), True


def windows(prep, manifest, tasks, binding, output, rest, issue):
    transport = prep.transport
    found, summaries = [], []
    offset = stops = 0
    output.mkdir(exist_ok=True)
    with transport.seat_lock(output):
        transport.export(
            output / "series.private.json",
            transport.wire({**binding, "origin": outcomes.LIVE}),
        )
        archive_paths = set(output.glob("window_*"))
        seen = set()
        while offset < len(rest) and stops < MAX_CONNECTION_STOPS:
            current = rest[offset : offset + WINDOW]
            path = output / f"window_{offset:03d}"
            check(path.resolve() == path, "Window must remain in custody")
            seen.add(path)
            spec = {**manifest, "pairs": current}
            anchor = {
                **binding,
                "maximum_intents": 2 * len(current),
                "pair_offset": offset,
                "window_order_sha256": digest(canonical(current)),
            }
            if issue is not None:
                if not (path / "summary.public.json").is_file():
                    check(
                        archive_paths <= seen,
                        "Found later archives before the next unfinished window",
                    )
                runner.run(prep, spec, tasks, anchor, path, issue, outcomes.LIVE)
            records, seal, summary = outcomes.read_completed_run(
                path, prep, spec, tasks, anchor
            )
            found.extend(records)
            summaries.append((seal, summary))
            advance, stopped = ordered_remainder(rest[offset:], records, summary)
            check(advance > 0, "Window did not seal any intents")
            offset += advance
            stops += int(stopped)
        check(
            set(output.glob("window_*")) == seen,
            "Found a window outside verified dispatch order",
        )
    return found, summaries


def report(batch, manifest, rows, summaries, approval):
    roster = read_lines(batch / "analysis/roster.jsonl", outcomes.ROSTER)
    families = {r["task_id"]: r["family"] for r in roster}
    check(len(families) == len(roster), "Frozen families contain duplicate tasks")
    local = [row["ledger"]["local_request_id"] for row in rows]
    remote = [
        row["ledger"]["receipt"]["request_id"]
        for row in rows
        if row["provider_completed"]
    ]
    check(
        len(local) == len(set(local)) and len(remote) == len(set(remote)),
        "Request identities repeat between windows",
    )
    segments = [
        {
            k: s[k]
            for k in (
                "status",
                "provider_intents",
                "known_physical_attempts",
                "provider_stop",
            )
        }
        | {"terminal_summary_sha256": sha}
        for sha, s in summaries
    ]
    result = outcomes.summarize(manifest["pairs"], rows, families)
    return {
        **result,
        "series_registration_sha256": approval,
        "provider_intents": len(local),
        "provider_replies": len(remote),
        "known_physical_attempts": sum(s["known_physical_attempts"] for s in segments),
        "unknown_attempt_count": sum(
            row["ledger"]["receipt"].get("physical_attempts") is None for row in rows
        ),
        "unexecuted_intents": manifest["maximum_planned_intents"] - len(local),
        "technical_before_common_repair": {
            arm: sum(
                summary["arms"][arm]["first_technical_pass"] for _, summary in summaries
            )
            for arm in runner.pilot.ARMS
        },
        "segments": segments,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "run", "report"))
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--schedule-sha", required=True)
    parser.add_argument("--series-sha")
    args = parser.parse_args()
    vault, batch = args.vault.resolve(), args.batch.resolve()
    prep, manifest, tasks, binding = runner.load(vault, batch, args.schedule_sha)
    rest, done, prior = previous(vault, prep, manifest, tasks, binding)
    series = {
        **binding,
        "prior_terminal_summary_sha256": [sha for sha, _ in prior],
        "remaining_pairs_sha256": digest(canonical(rest)),
        "series_code_sha256": digest(Path(__file__).read_bytes()),
        "aggregator_code_sha256": digest(Path(outcomes.__file__).read_bytes()),
        "maximum_intents": 2 * len(rest),
        "window_pairs": WINDOW,
        "maximum_connection_stops": MAX_CONNECTION_STOPS,
    }
    approval = digest(canonical(series))
    if args.mode == "check":
        print(
            json.dumps(
                {
                    **series,
                    "series_sha256": approval,
                    "already_sealed_intents": len(done),
                    "new_requests": 0,
                }
            )
        )
        return
    check(args.series_sha == approval, "Remaining-pairs series does not match its lock")
    output = vault / OUTPUT
    check(output.resolve() == output, "Series output must remain in custody")
    issue = None
    if args.mode == "run":
        check(
            bool(os.getenv(runner.pilot.KEY_VARIABLE)),
            "The registered official credential is unavailable",
        )
        issue = prep.transport.make_deepseek_issue(env_var=runner.pilot.KEY_VARIABLE)
    elif not (output / "series.private.json").is_file():
        raise ValueError("No existing series evidence to report")
    found, prepared = windows(prep, manifest, tasks, series, output, rest, issue)
    result = report(batch, manifest, done + found, prior + prepared, approval)
    save_once(output / "paired_observations.public.json", result)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "provider_intents",
                    "provider_replies",
                    "unknown_attempt_count",
                    "unexecuted_intents",
                )
            }
        )
    )


if __name__ == "__main__":
    main()
