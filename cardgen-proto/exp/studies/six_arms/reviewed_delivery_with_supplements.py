"""Replay verified original reviews and the same-seat direct failure evidence on separate tracks."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from dataset.audit_common import unique_object

from . import formal_date_readout as date
from . import reviewed_delivery
from .composite_cost_stats import ARMS, PHASES
from .fixed_content_repeats import canonical, digest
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


def evaluate(
    root, votes, *, reviewers, adjudications=(), applicability=(), technical_ledger=None
):
    """Use the original custodian-verified votes. Return anonymous results and a private audit."""
    decisions = {}
    primary, audit = reviewed_delivery.evaluate(
        root,
        votes,
        reviewers=reviewers,
        adjudications=adjudications,
        applicability=applicability,
        technical_ledger=technical_ledger,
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


def prior_ballots(audit_path, trusted_sha):
    """Recover original votes from a separately pinned custodian human-only snapshot."""
    audit = json.loads(
        verified(audit_path, trusted_sha), object_pairs_hook=unique_object
    )
    votes, reviewers, decisions, applicability = [], {}, [], []
    if not isinstance(audit, list):
        raise TypeError("Expected the original custodian's private review audit")
    for row in audit:
        original_sha = row["evidence_sha256"]
        original = {
            key: value for key, value in row.items() if key != "evidence_sha256"
        }
        subject = {key: row[key] for key in (*reviewed_delivery.SUBJECT, "item")}
        if digest(canonical(original)) != original_sha or any(
            any(vote.get(key) != value for key, value in subject.items())
            for vote in row["originals"]
        ):
            raise ValueError("Original review audit row or ballot subject differs")
        for vote in row["originals"]:
            role, reviewer = vote["role"], vote["reviewer"]
            if reviewers.setdefault(role, reviewer) != reviewer:
                raise ValueError(
                    "Custodian audit contains conflicting reviewer registrations"
                )
            votes.append(vote)
        for output, kind in (
            (decisions, "adjudication"),
            (applicability, "applicability"),
        ):
            if row[kind] is not None:
                if any(row[kind].get(key) != value for key, value in subject.items()):
                    raise ValueError(
                        "Original supporting record differs from its subject"
                    )
                output.append(row[kind])
    return votes, reviewers, decisions, applicability


def publish_snapshot(target, value):
    raw = canonical(value) + b"\n"
    with TemporaryDirectory(dir=target.parent) as temporary:
        staged = Path(temporary) / "snapshot.json"
        staged.write_bytes(raw)
        try:
            os.link(staged, target)
        except FileExistsError:
            if (
                target.resolve() != target
                or not target.is_file()
                or target.read_bytes() != raw
            ):
                raise ValueError(
                    "Existing technical scoring snapshot differs"
                ) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-baseline", type=Path)
    mode.add_argument("--formal-root", type=Path)
    parser.add_argument("--technical-ledger", type=Path)
    parser.add_argument("--technical-sha")
    parser.add_argument("--ballot-audit", type=Path)
    parser.add_argument("--ballot-audit-sha")
    parser.add_argument("--private-out", type=Path)
    args = parser.parse_args()
    if args.check_baseline:
        if any(
            (
                args.technical_ledger,
                args.technical_sha,
                args.ballot_audit,
                args.ballot_audit_sha,
                args.private_out,
            )
        ):
            parser.error("A baseline check does not take supplementary evidence")
        print(
            json.dumps(verify_baseline(args.check_baseline.resolve()), sort_keys=True)
        )
        return
    if (
        args.technical_ledger is None
        or not reviewed_delivery.digest(args.technical_sha)
        or args.private_out is None
        or (args.ballot_audit is None) != (args.ballot_audit_sha is None)
        or (
            args.ballot_audit is not None
            and not reviewed_delivery.digest(args.ballot_audit_sha)
        )
    ):
        parser.error(
            "Supply the private technical ledger, trusted digest and new output file, with an optional pinned review audit"
        )
    batch = args.formal_root.resolve(strict=True)
    target = args.private_out.absolute()
    if (
        target.resolve() != target
        or not target.is_relative_to(batch.parent)
        or target.is_relative_to(batch)
        or target.is_relative_to(Path(__file__).resolve().parents[4])
    ):
        parser.error("Output must be at a separate private custody location")
    votes, reviewers, adjudications, applicability = (
        prior_ballots(args.ballot_audit, args.ballot_audit_sha)
        if args.ballot_audit is not None
        else ([], {}, [], [])
    )
    report, audit = evaluate(
        batch,
        votes,
        reviewers=reviewers,
        adjudications=adjudications,
        applicability=applicability,
        technical_ledger=(args.technical_ledger, args.technical_sha),
    )
    publish_snapshot(
        target,
        {
            "ballot_audit_sha256": args.ballot_audit_sha,
            "report": report,
            "private_audit": audit,
        },
    )
    print(
        json.dumps(
            report["preregistered_reviewed"]["technical_items_added"], sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
