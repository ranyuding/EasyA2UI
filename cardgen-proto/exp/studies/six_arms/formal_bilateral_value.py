"""Audit the explicit left/right battery requirement in the original six-arm batch."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import formal_bilateral_value_observation as observation
from . import formal_date_readout as date
from .composite_cost_stats import ARMS, PHASES
from .formal_delivery_deadline_replay import DATE_SHA
from .packing_projection.dev8_capacity_bounds import verified
from .paired_delivery_bounds import GRIDS

TABLE = date.TABLE.with_name("formal_bilateral_value.json")
EXPECTED = {
    "native_observations": GRIDS["original"][1],
    "original_requests": date.COUNTDOWN.entries.REQUEST_INDEX_SHA,
    "frozen_inputs": date.COUNTDOWN.entries.MANIFEST,
    "direct_delivery": DATE_SHA,
}
SUPPORTED = "both_visible_order_supported"
SWAPPED = "confirmed_pair_swapped"
OUTCOMES = {SUPPORTED, SWAPPED, "no_capture", observation.INDETERMINATE}
SCOPE = (
    "Exploratory audit of affirmative requests to show both left and right earbud "
    "battery values. Uses sealed native same-seat control strings and source "
    "associations in the original assigned cases. Does not independently certify "
    "visual glyphs, later dynamic updates, every mandatory fact, or full delivery."
)


def summarize(tasks, phase, grid, states, verdicts):
    outcomes = {
        arm: dict(sorted(Counter(verdicts[t, arm, phase] for t in tasks).items()))
        for arm in ARMS
    }
    identity = {
        (
            grid[key]["artifact_sha256"],
            grid[key]["provenance"]["capture"]["screenshot_sha256"],
        )
        for key in ((t, arm, phase) for t in tasks for arm in ARMS)
        if verdicts[key] == SUPPORTED
    }
    pairs = Counter(
        (verdicts[t, "L5", phase] == SUPPORTED, verdicts[t, "L6", phase] == SUPPORTED)
        for t in tasks
    )
    return {
        "requests": len(tasks),
        "by_arm": outcomes,
        "distinct_supported_artifact_image_pairs": len(identity),
        "supported_complete_delivery_states": dict(
            sorted(
                Counter(
                    states[t, arm, phase]
                    for t in tasks
                    for arm in ARMS
                    if verdicts[t, arm, phase] == SUPPORTED
                ).items()
            )
        ),
        "native_support_pair_L5_L6": {
            "both": pairs[True, True],
            "L5_only": pairs[True, False],
            "L6_only": pairs[False, True],
            "neither_confirmed": pairs[False, False],
        },
    }


def build(batch):
    task_inputs = observation.screen(batch)
    frame_index = date.COUNTDOWN.frames.load_frame_index(batch)
    reference = json.loads(verified(date.TABLE, DATE_SHA))
    verdicts = {}
    confirmed_negatives = set()
    by_phase = {}

    def consume(name, tasks, phase, grid, states):
        if not name.startswith("219/"):
            return
        if not task_inputs or not task_inputs.keys() <= tasks:
            raise ValueError("Explicit bilateral scope is outside the assigned tasks")
        for task, case in task_inputs.items():
            for arm in ARMS:
                key = task, arm, phase
                verdict, failure_identity = observation.observe(
                    batch, grid[key], case, frame_index
                )
                if verdict not in OUTCOMES or (verdict == SWAPPED) != (
                    failure_identity is not None
                ):
                    raise ValueError("Bilateral verdict and original evidence disagree")
                verdicts[key] = verdict
                if failure_identity is not None:
                    confirmed_negatives.add((key, failure_identity))
        by_phase[phase] = summarize(task_inputs, phase, grid, states, verdicts)

    if date.build(batch, on_cohort=consume) != reference or set(by_phase) != set(
        PHASES
    ):
        raise ValueError("Frozen direct evidence differs from the recorded source")
    return {
        "scope": SCOPE,
        "source_sha256": EXPECTED,
        "checkpoints": by_phase,
        "confirmed_negative_seats_across_checkpoints": len(confirmed_negatives),
        "distinct_negative_artifact_image_pairs": len(
            {identity for _, identity in confirmed_negatives}
        ),
        "new_model_requests": 0,
        "new_human_reviews": 0,
        "new_device_runs": 0,
    }


def verify_public(report):
    if (
        report["scope"] != SCOPE
        or report["source_sha256"] != EXPECTED
        or set(report["checkpoints"]) != set(PHASES)
        or any(
            report[key] != 0
            for key in ("new_model_requests", "new_human_reviews", "new_device_runs")
        )
    ):
        raise ValueError("Unexpected bilateral battery evidence scope")
    negative_seats = 0
    for row in report["checkpoints"].values():
        n = row["requests"]
        by_arm = row["by_arm"]
        states = row["supported_complete_delivery_states"]
        pairs = row["native_support_pair_L5_L6"]
        support = sum(counts.get(SUPPORTED, 0) for counts in by_arm.values())
        if (
            type(n) is not int
            or n < 1
            or by_arm.keys() != set(ARMS)
            or any(sum(counts.values()) != n for counts in by_arm.values())
            or any(
                kind not in OUTCOMES or type(count) is not int or count < 1
                for counts in by_arm.values()
                for kind, count in counts.items()
            )
            or not 0 <= row["distinct_supported_artifact_image_pairs"] <= support
            or sum(states.values()) != support
            or sum(pairs.values()) != n
            or pairs["both"] + pairs["L5_only"] != by_arm["L5"].get(SUPPORTED, 0)
            or pairs["both"] + pairs["L6_only"] != by_arm["L6"].get(SUPPORTED, 0)
        ):
            raise ValueError("Bilateral battery counts do not reconcile")
        negative_seats += sum(counts.get(SWAPPED, 0) for counts in by_arm.values())
    if report["confirmed_negative_seats_across_checkpoints"] != negative_seats or not (
        0 <= report["distinct_negative_artifact_image_pairs"] <= negative_seats
    ):
        raise ValueError("Bilateral negative evidence counts do not reconcile")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    if args.emit_aggregate and args.formal_root is None:
        parser.error("Supply the original custody root for a replay")
    report = verify_public(
        build(args.formal_root.resolve())
        if args.formal_root
        else json.loads(TABLE.read_bytes())
    )
    if args.emit_aggregate:
        print(json.dumps(report, sort_keys=True, indent=2))
    elif report != json.loads(TABLE.read_bytes()):
        raise SystemExit("Published result differs from the original archived controls")
    else:
        print(json.dumps(report["checkpoints"]["after_common_repair"], sort_keys=True))
