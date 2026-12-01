"""Replay verified original reviews and the same-seat direct failure evidence on separate tracks."""

import argparse
import json
from pathlib import Path

from . import formal_date_readout as date
from . import reviewed_delivery
from .composite_cost_stats import ARMS, PHASES
from .formal_additional_entry_evidence import summarize
from .formal_delivery_deadline_replay import DATE_SHA
from .packing_projection.dev8_capacity_bounds import verified
from .preregistered import replay


def join_cohort(tasks, phase, grid, primary, direct):
    """A contradictory full pass holds the supplemental result for this cohort and checkpoint."""
    combined, counts, conflicts = (
        {},
        {"additional_failures": 0, "already_failed": 0},
        [],
    )
    for task in tasks:
        for arm in ARMS:
            key = task, arm, phase
            original, reviewed = grid[key], primary[key]
            if any(
                reviewed[field] != original[field]
                for field in ("input_sha256", "artifact_sha256")
            ):
                raise ValueError(
                    "Reviewed result and direct evidence identify different inputs or artifacts"
                )
            main = reviewed["primary"]["status"]
            observed = direct[key]
            if main not in {"pass", "fail", "unknown"} or observed not in {
                "fail",
                "unknown",
            }:
                raise ValueError("Unexpected reviewed or direct evidence status")
            if observed == "unknown":
                combined[key] = main
                continue
            if main == "pass":
                capture = original["provenance"]["capture"]
                conflicts.append(
                    {
                        "task_id": task,
                        "arm": arm,
                        "checkpoint": phase,
                        "input_sha256": reviewed["input_sha256"],
                        "artifact_sha256": reviewed["artifact_sha256"],
                        "screenshot_sha256": capture["screenshot_sha256"]
                        if capture
                        else None,
                        "preregistered_reviewed_decision": reviewed["primary"],
                        "direct_evidence_sha256": DATE_SHA,
                    }
                )
                continue
            counts["already_failed" if main == "fail" else "additional_failures"] += 1
            combined[key] = "fail"
    return {
        **counts,
        "conflicting_complete_passes": len(conflicts),
        "status": "held_for_adjudication" if conflicts else "reconciled",
        "delivery": None if conflicts else summarize(combined, tasks, phase),
    }, conflicts


def evaluate(root, votes, *, reviewers, adjudications=(), applicability=()):
    """Use the original custodian-verified votes. Return anonymous results and a private audit."""
    decisions = {}
    primary, audit = reviewed_delivery.evaluate(
        root,
        votes,
        reviewers=reviewers,
        adjudications=adjudications,
        applicability=applicability,
        on_decisions=decisions.update,
    )
    sealed_direct = json.loads(verified(date.TABLE, DATE_SHA))
    additional, conflicts = {}, {}

    def accumulate(label, tasks, phase, grid, statuses):
        additional[label], disputed = join_cohort(
            tasks, phase, grid, decisions, statuses
        )
        for record in disputed:
            key = record["task_id"], record["arm"], record["checkpoint"]
            conflicts[key] = record

    if (
        date.build(root, on_cohort=accumulate) != sealed_direct
        or additional.keys() != sealed_direct["cohorts"].keys()
    ):
        raise ValueError("The original sealed direct evidence no longer reproduces")
    result = {
        "preregistered_reviewed": primary,
        "supplemental_direct_evidence_sha256": DATE_SHA,
        "supplemental_delivery": additional,
    }
    return result, {
        "review_audit": audit,
        "conflicts": [conflicts[key] for key in sorted(conflicts)],
    }


def verify_baseline(root):
    """Smoke-check both tracks with no human votes, without creating any scoring records."""
    report, audit = evaluate(root, (), reviewers={})
    baseline = json.loads(replay.TABLE.read_bytes())
    reviewed = report["preregistered_reviewed"]
    original = {
        key: reviewed[key] for key in ("cohorts", "code_sha256", "observations")
    }
    if (
        original != {key: baseline[key] for key in original}
        or reviewed["base_observations_sha256"] != baseline["observations_sha256"]
        or any(audit.values())
    ):
        raise ValueError(
            "The no-vote primary replay differs from the preregistered result"
        )
    expected = json.loads(verified(date.TABLE, DATE_SHA))["cohorts"]
    phases = report["supplemental_delivery"]
    for cohort in baseline["cohorts"]:
        for phase in PHASES:
            label = f"{cohort}/{phase}"
            current = phases[label]
            archived = expected[label]["delivery"]
            original_failures = sum(
                arm["fail"]
                for arm in baseline["cohorts"][cohort]["phases"][phase]["arms"].values()
            )
            if (
                current["status"] != "reconciled"
                or current["delivery"] != archived
                or current["already_failed"] != original_failures
                or current["additional_failures"]
                != archived["total"]["fail"] - original_failures
            ):
                raise ValueError(
                    "The no-vote supplemental replay differs from the direct evidence"
                )
    return {
        phase: {
            "additional_failures": phases[f"219/{phase}"]["additional_failures"],
            "preregistered_failures": phases[f"219/{phase}"]["already_failed"],
            "supplemental_counts": phases[f"219/{phase}"]["delivery"]["total"],
        }
        for phase in PHASES
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-baseline", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify_baseline(args.check_baseline.resolve()), sort_keys=True))
