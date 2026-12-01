"""Verify deadline bounds against the original sealed execution and direct evidence."""

import argparse
import json
from pathlib import Path

from . import formal_date_readout as date
from . import formal_joint_delivery_tradeoff as reference
from .confirmation_deadline_sensitivity import ARMS, summarize
from .packing_projection.dev8_capacity_bounds import verified

TABLE = date.TABLE.with_name("confirmation_deadline_sensitivity.json")
DATE_SHA = "19eeafecb016e5e696d2df293fe05b0ed2ddd14f446b59c7f4aeb3bff6fe5add"


def replay_original(batch, vault):
    frozen_date = json.loads(verified(date.TABLE, DATE_SHA))
    roster, artifacts, _, _ = reference.exact.joined_decisions(batch, vault)
    timing = reference.signed_times(batch, artifacts)
    results = {}

    def add(key, tasks, phase, _grid, states):
        if phase != reference.FINAL:
            return
        final_states = {}
        for task in tasks:
            for arm in ARMS:
                clock = timing[task, arm]
                # A callback failure is an unconfirmed attempt even if local elapsed time exists.
                elapsed = (
                    None
                    if clock["status"] == "callback_failed"
                    else clock["elapsed_ms"]
                )
                final_states[task, arm] = states[task, arm, phase], elapsed
        results[key.split("/", 1)[0]] = summarize(tasks, final_states)

    if date.build(batch, on_cohort=add) != frozen_date or set(results) != {
        "217",
        "219",
    }:
        raise ValueError(
            "Original direct evidence or checkpoints differ from the frozen table"
        )
    if len(roster) != results["219"]["assigned_cases"]:
        raise ValueError("Original assigned roster changed")
    return {
        "scope": "Retrospective timing sensitivity on the original directly supported delivery evidence. Used to validate the computation, with no held-out confirmation and no new generation, device render or grading.",
        "original_date_and_prior_direct_evidence_sha256": DATE_SHA,
        "timing_seats_sha256": reference.PINS[reference.cost.TECH_LEDGER],
        "cohorts": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, type=Path)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    result = replay_original(args.batch.resolve(), args.vault.resolve())
    if args.emit_aggregate:
        print(json.dumps(result, indent=2, sort_keys=True))
    elif result != json.loads(TABLE.read_bytes()):
        raise SystemExit("Published deadline sensitivity differs")
    else:
        print("Verified deadline bounds against the original frozen receipts.")
