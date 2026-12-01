"""Measure frozen formal joint quality within simultaneous time and token caps."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import formal_joint_delivery_tradeoff as tradeoff
from .packing_projection.dev8_capacity_bounds import save_once, verified

DEADLINES = (3, 4, 5, 6, 7, 8, 10, None)
TOKEN_CAPS = (2000, 3000, 4000, 5000, 6000, 8000, 10000, None)
PUBLIC_BASELINE_SHA = "1e23d86a17adeb4aa88c90e74dd0403d7e267f65ade11aef1bdb6b8de7852809"


def state(quality, elapsed_ms, known_tokens, missing_meters, seconds, token_cap):
    if (
        quality == "fail"
        or (seconds is not None and elapsed_ms > seconds * 1000)
        or (token_cap is not None and known_tokens > token_cap)
    ):
        return "fail"
    if quality == "pass" and (token_cap is None or missing_meters == 0):
        return "pass"
    return "missing"


def cell(tasks, values, seconds, token_cap):
    decisions = {
        (task, arm): state(*values[task, arm], seconds, token_cap)
        for task in tasks
        for arm in tradeoff.ARMS
    }
    arm_states = {
        arm: Counter(decisions[t, arm] for t in tasks) for arm in tradeoff.ARMS
    }
    confirmed = {arm: counts["pass"] for arm, counts in arm_states.items()}
    possible = {
        arm: counts["pass"] + counts["missing"] for arm, counts in arm_states.items()
    }
    pairs = Counter(f"{decisions[t, 'L5']}/{decisions[t, 'L6']}" for t in tasks)
    return {
        "seconds": seconds,
        "total_tokens": token_cap,
        "confirmed": confirmed,
        "possible": possible,
        "paired_l5_l6_states": dict(sorted(pairs.items())),
        "l6_minus_l5_missingness_bounds_tasks": [
            confirmed["L6"] - possible["L5"],
            possible["L6"] - confirmed["L5"],
        ],
        "strict_leader_under_all_unresolved_completions": next(
            (
                arm
                for arm, n in confirmed.items()
                if all(n > upper for other, upper in possible.items() if other != arm)
            ),
            None,
        ),
    }


def analyze(batch, vault):
    tables = tradeoff.exact.TABLES
    baseline = json.loads(
        verified(tables / "formal_joint_delivery_tradeoff.json", PUBLIC_BASELINE_SHA)
    )
    exact = json.loads(
        verified(tables / "formal_content_button_exact.json", tradeoff.EXACT_SHA)
    )
    frozen_cost = json.loads(
        verified(tables / "six_arm_cost_frontier.json", tradeoff.COST_SHA)
    )
    tasks, artifacts, quality, _ = tradeoff.exact.joined_decisions(batch, vault)
    if (
        tradeoff.exact.decision_digest(artifacts, quality)
        != exact["private_seat_decisions_sha256"]
    ):
        raise ValueError("Expected original per-artifact joint quality")
    times = tradeoff.signed_times(batch, artifacts)
    if (
        tradeoff.cost_panel(tasks, quality, times, frozen_cost)
        != baseline["resource_accounting"]
    ):
        raise ValueError(
            "Runtime accounting is inconsistent with published original seats"
        )
    values = {}
    for (task, arm), row in times.items():
        tokens, missing = tradeoff.cost.usage(row["calls"])
        grade = quality[task, arm, tradeoff.FINAL]["joint"]
        if grade not in {"pass", "fail", "missing"}:
            raise ValueError("Unexpected endpoint decision")
        values[task, arm] = (grade, row["elapsed_ms"], tokens["total_tokens"], missing)

    grid = [cell(tasks, values, t, c) for t in DEADLINES for c in TOKEN_CAPS]
    # Disabling the token cap must reproduce the full previous time-only margins.
    prior = baseline["terminal_by_inclusive_executor_deadline"]
    for row in grid:
        if row["total_tokens"] is not None:
            continue
        expected = prior[-1 if row["seconds"] is None else row["seconds"]]
        if (
            row["confirmed"],
            row["possible"],
            row["l6_minus_l5_missingness_bounds_tasks"],
        ) != (
            expected["confirmed"],
            expected["possible_including_unresolved_quality"],
            expected["l6_minus_l5_missingness_bounds_tasks"],
        ):
            raise ValueError("Original time-only margins did not reproduce")
    return {
        "scope": "Retrospective caps on the original formal executor time and full-seat provider tokens. The exploratory joint proxy combines technical acceptance, reference content and emitted-button evidence. No capped execution or cancellation was performed.",
        "assigned_per_arm": len(tasks),
        "families": baseline["families"],
        "caps_are_inclusive": True,
        "null_cap_means_unrestricted": True,
        "paired_order": ["L5", "L6"],
        "uncertainty_scope": "Deterministic finite-cohort bounds. Possible counts admit any unresolved quality or resource compatible with the checked evidence. No uncertainty interval for new requests is implied.",
        "resource_scope": "Executor time stops before native capture. Tokens sum the original provider usage for the seat, including unsuccessful stages. Missing metering under a finite token cap stays unresolved unless its known subtotal already exceeds the cap.",
        "grid": grid,
        "source_sha256": {
            "joint_tradeoff": PUBLIC_BASELINE_SHA,
            "joint_quality": tradeoff.EXACT_SHA,
            "cost_aggregate": tradeoff.COST_SHA,
            **tradeoff.native.SOURCE,
        },
        "new_model_calls": 0,
        "new_device_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("vault", "batch", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    vault, batch, out = (p.resolve() for p in (args.vault, args.batch, args.out))
    if (
        not batch.is_relative_to(vault)
        or out.parent.parent != vault
        or out.is_relative_to(batch)
    ):
        parser.error("Use custodian inputs and a separate output subdirectory")
    report = analyze(batch, vault)
    save_once(out, report)
    print(
        json.dumps(
            {
                "assigned_per_arm": report["assigned_per_arm"],
                "cells": len(report["grid"]),
            }
        )
    )


if __name__ == "__main__":
    main()
