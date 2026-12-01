"""Continue a native-prompt DEV10 queue only after an initial authentication stop."""

import argparse
import json
import os
from pathlib import Path

from ..content_choice import transport
from ..portable_layout_engine import load_engine
from . import dev_native_prompt_pair as pair
from .dev_run import sha, write_new


def suffix(root, plan, targets, pin):
    previous = pair.read_json(root / "summary.json", pin)
    pair.REQUIRE(
        previous["assigned"] == plan["max_initial_intents"]
        and previous["accounted"] == len(previous["rows"]) == 1
        and previous["stop"]["http_status"] == 401,
        "Only the first official authentication rejection permits this suffix",
    )
    (first,) = previous["rows"]
    initial = targets[0]
    variant = initial["order"][0]
    pair.REQUIRE(
        (first["index"], first["variant"], first["assessment"]["status"])
        == (initial["index"], variant, "transport_unconfirmed")
        and first["usage"] is None,
        "Original attempted seat changed or already has a result",
    )
    folders = [
        d
        for target in targets
        for name in target["order"]
        if (d := root / "seats" / f"{target['index']:02d}" / name).exists()
    ]
    seat = root / "seats" / f"{initial['index']:02d}" / variant
    pair.REQUIRE(
        folders == [seat] and pair.read_json(seat / "result.json") == first,
        "A purportedly unstarted seat already has a receipt",
    )
    stage = seat / "calls" / initial["stage"]
    seal = pair.read_json(stage / "seal.json")
    provider = pair.read_json(stage / "call.json", seal["receipt_sha256"])
    pair.REQUIRE(
        seal["state"] == "failed"
        and seal["messages_sha256"]
        == transport.sha(transport.wire(initial["messages"][variant]))
        and provider["http_status"] == 401
        and not (stage / "response.txt").exists(),
        "Authentication failure is not sealed to the original request",
    )
    return [{**initial, "order": initial["order"][1:]}, *targets[1:]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--plan-sha", required=True)
    parser.add_argument("--summary-sha", required=True)
    args = parser.parse_args()
    archive, baseline, root = (
        path.resolve(strict=True)
        for path in (args.archive, args.baseline, args.original)
    )
    engine = load_engine(native_alignment=True)
    plan, targets = pair.register(engine, archive, baseline)
    path = root / "plan.json"
    pair.REQUIRE(
        sha(path) == args.plan_sha and path.read_bytes() == transport.wire(plan),
        "Original registration changed",
    )
    pending = suffix(root, plan, targets, args.summary_sha)
    official = os.environ.get("FUSION_OFFICIAL_API_KEY")
    pair.REQUIRE(
        official and official != os.environ.get("DEEPSEEK_API_KEY"),
        "A distinct configured official credential is required",
    )
    os.environ["DEEPSEEK_API_KEY"] = official
    output = root / "unstarted_official"
    output.mkdir(exist_ok=False)
    followup = {
        "purpose": plan["purpose"],
        "original_plan_sha256": args.plan_sha,
        "original_summary_sha256": args.summary_sha,
        "provider": plan["provider"],
        "max_initial_intents": sum(len(t["order"]) for t in pending),
        "queue": [[t["index"], v] for t in pending for v in t["order"]],
    }
    write_new(output / "plan.json", followup)
    print(json.dumps(pair.dispatch(engine, followup, pending, output), sort_keys=True))


if __name__ == "__main__":
    main()
