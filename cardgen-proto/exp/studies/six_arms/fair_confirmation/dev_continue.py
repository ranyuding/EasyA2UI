"""Continue only the never-started suffix after a DEV10 connection failure."""

import argparse
import json
from pathlib import Path

from ..content_choice import transport
from ..portable_layout_engine import load_engine
from .dev_run import live_run, register, sha, write_new
from .paired import summarize


def read_seats(folder, seats, sources):
    outcomes = []
    for case, arm in seats:
        path = folder / "seats" / case / arm / "result.json"
        row = json.loads(path.read_bytes())
        if row["arm"] != arm or row["source_sha256"] != sources[case]["source_sha256"]:
            raise ValueError(
                "A completed seat differs from the registered DEV10 assignment"
            )
        outcomes.append((case, row))
    return outcomes


def remaining(initial, plan, summary_sha):
    summary_file = initial / "summary.json"
    if sha(summary_file) != summary_sha:
        raise ValueError("Initial diagnostic summary differs")
    summary = json.loads(summary_file.read_bytes())
    position = summary["seats_observed"]
    if not 0 < position < len(plan["queue"]) or summary["stop_reason"] != {
        "http_status": None
    }:
        raise ValueError(
            "The initial run did not stop at an eligible transport interruption"
        )
    done, missing = plan["queue"][:position], plan["queue"][position:]
    previous = read_seats(initial, done, plan["roster"])
    if previous[-1][1]["status"] != "transport_unconfirmed":
        raise ValueError(
            "The last initial seat did not record a transport interruption"
        )
    case, arm = done[-1]
    stage = previous[-1][1]["failed_stage"]
    last_call = initial / "seats" / case / arm / "calls" / stage
    seal = json.loads((last_call / "seal.json").read_bytes())
    register_sha = sha(last_call / "call.json")
    response = json.loads((last_call / "call.json").read_bytes())
    if (
        seal["state"] != "failed"
        or seal["receipt_sha256"] != register_sha
        or response["error_class"] not in ("ConnectTimeout", "ConnectError")
        or response["http_status"] is not None
        or response["request_id"] is not None
    ):
        raise ValueError("Final receipt does not establish a connection failure")
    if any((initial / "seats" / case / arm).exists() for case, arm in missing):
        raise ValueError("A purportedly unused seat already has a directory")
    return previous, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("initial", type=Path)
    parser.add_argument("--initial-summary-sha", required=True)
    parser.add_argument("--prior-suffix-sha", action="append", default=[])
    args = parser.parse_args()
    engine = load_engine()
    initial = args.initial.resolve(strict=True)
    plan, cases, sources = register(engine, args.archive.resolve(strict=True))
    if (initial / "plan.json").read_bytes() != transport.wire(plan):
        raise ValueError("The preregistered development plan or runtime changed")
    folder = initial
    sliced_plan = plan
    previous = []
    for summary_sha in (args.initial_summary_sha, *args.prior_suffix_sha):
        if (folder / "plan.json").read_bytes() != transport.wire(sliced_plan):
            raise ValueError("The prior suffix differs from the frozen residual queue")
        completed, suffix = remaining(folder, sliced_plan, summary_sha)
        previous.extend(completed)
        sliced_plan = {**plan, "queue": suffix}
        folder = folder / "unstarted_suffix"
    output = folder
    output.mkdir(exist_ok=False)
    write_new(output / "plan.json", sliced_plan)
    receipt = live_run(
        engine, sliced_plan, cases, sources, output, transport.make_deepseek_issue()
    )
    outcomes = previous + read_seats(
        output, suffix[: receipt["seats_observed"]], plan["roster"]
    )
    write_new(
        output / "combined_summary.json",
        {
            "purpose": plan["purpose"],
            "observed": len(outcomes),
            "stop_reason": receipt["stop_reason"],
            "initial_summary_sha256": args.initial_summary_sha,
            "continuation_summary_sha256": receipt["summary_sha256"],
            "all": summarize(plan["roster"], outcomes, estimate_interval=False),
            "per_case_provenance": {
                kind: summarize(
                    {
                        case: row
                        for case, row in plan["roster"].items()
                        if cases[case]["type"] == kind
                    },
                    [
                        (case, row)
                        for case, row in outcomes
                        if cases[case]["type"] == kind
                    ],
                    estimate_interval=False,
                )
                for kind in plan["case_provenance"]
            },
        },
    )
    print(
        json.dumps(
            {
                "observed": len(outcomes),
                "continued": receipt["seats_observed"],
                "combined_summary_sha256": sha(output / "combined_summary.json"),
                "stop_reason": receipt["stop_reason"],
            }
        )
    )


if __name__ == "__main__":
    main()
