"""Recompute T08 format shape and equal-coverage price from sealed responses."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import t08_formal_runner as runner
from . import t08_paired_outcomes as outcome
from . import t08_remaining_pairs as series
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import save_once


def panel(rows):
    replies = [r for r in rows if r["provider_completed"]]
    counts = Counter(r["task"] for r in replies)
    check(
        all(count <= 2 for count in counts.values()), "More than two replies per pair"
    )
    arms = {}
    for arm in outcome.ARMS:
        same_arm = [r for r in replies if r["arm"] == arm]
        parsed = [
            r["format"]["wire_shape"]
            for r in same_arm
            if r["format"]["wire_shape"] is not None
        ]
        paired = [outcome.observation(r) for r in same_arm if counts[r["task"]] == 2]
        arms[arm] = {
            "verified_replies": len(same_arm),
            "decoded": len(parsed),
            "median_written_fields": runner.pilot.med([x[0] for x in parsed]),
            "median_written_depth": runner.pilot.med([x[1] for x in parsed]),
            "median_transcription_ms": runner.pilot.med(
                [r["format"]["compile_ms"] for r in same_arm]
            ),
            "both_receipts_pairs": len(paired),
            "paired_usage_list_price": outcome.list_price(paired),
        }
    return {
        "scope": "Format shape counts parseable response text. Price compares the same tasks with two verified provider replies, under the published tariff, not actual bills.",
        "arms": arms,
    }


def replay(vault, batch, schedule_sha, series_sha):
    prep, manifest, tasks, binding = runner.load(vault, batch, schedule_sha)
    rest, previous_rows, prior = series.previous(vault, prep, manifest, tasks, binding)
    output = vault / series.OUTPUT
    check(output.resolve() == output, "Expected canonical custody directory")
    frozen = json.loads((output / "series.private.json").read_bytes())
    check(
        frozen.pop("origin") == outcome.LIVE
        and digest(canonical(frozen)) == series_sha,
        "Wrong execution provenance or series registration",
    )
    recovered, summaries = series.windows(
        prep, manifest, tasks, frozen, output, rest, None
    )
    rows = previous_rows + recovered
    combined = (output / "paired_observations.public.json").read_bytes()
    check(
        series.report(batch, manifest, rows, prior + summaries, series_sha)
        == json.loads(combined),
        "Final paired evidence no longer reproduces",
    )
    return {**panel(rows), "combined_summary_sha256": digest(combined)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("vault", "batch", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    for field in ("schedule-sha", "series-sha"):
        parser.add_argument("--" + field, required=True)
    args = parser.parse_args()
    vault = args.vault.resolve()
    check(
        args.out.resolve().parent == vault / series.OUTPUT, "Store the panel in custody"
    )
    result = replay(vault, args.batch.resolve(), args.schedule_sha, args.series_sha)
    save_once(args.out.resolve(), result)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
