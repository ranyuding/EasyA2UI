"""Join common-repair decisions to reference-content scores on sealed formal seats."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import formal_arm_content_yield as content
from . import formal_repair_b5 as b5
from .failure_modes import CONTAINER_CODES, TEXT_CODES
from .fixed_content_repeats import check, digest
from .formal_repair_receipts import load_repair_rows

TABLE = content.ROOT / "paper/out/tables/formal_repair_content_transitions.json"
SCORE_GRID = "297cea7e4c588eda7946eab97f08d386df8019531b70ca14df0c0588e09f0e38"
REPAIR_GRID = "5a567ee2804cc97bb958d43a8db0d305870a0bb8b31ec21da1500a58ea330f07"
SCORE_FIELDS = (
    "coverage",
    "coverage_state",
    "covered",
    "references",
    "fidelity",
    "supported",
    "numeric_total",
)
CONTENT_CLASSES = {
    "below_coverage_only": "fail",
    "unsourced_number_only": "fail",
    "both_detected_failures": "fail",
    "both_pass": "pass",
    "unresolved_no_detected_failure": "missing",
}
ISSUE_CLASSES = ("text_only", "container_only", "text_and_container")
FIRST, FINAL = content.PHASES


def content_class(row):
    outcome = content.rq2.joint("pass", row["coverage"], row["fidelity"])
    if outcome == "pass":
        return "both_pass"
    if outcome == "missing":
        return "unresolved_no_detected_failure"
    if row["coverage"] == "below_80":
        return (
            "both_detected_failures"
            if row["fidelity"] == "some_unsourced"
            else "below_coverage_only"
        )
    return "unsourced_number_only"


def repair_issue_class(issues):
    codes = {issue["code"] for issue in issues}
    check(codes and codes <= TEXT_CODES | CONTAINER_CODES, "Unmapped geometry code")
    if not codes & CONTAINER_CODES:
        return "text_only"
    if not codes & TEXT_CODES:
        return "container_only"
    return "text_and_container"


def aggregate(receipts, score_rows, artifacts):
    grouped = Counter()
    grid = {(r["task"], r["arm"], r["phase"]): r for r in score_rows}
    check(
        len(grid) == len(score_rows) and grid.keys() == artifacts.keys(),
        "Invalid score grid",
    )
    seen = set()
    for receipt in receipts:
        task, arm = receipt["task"], receipt["arm"]
        check((task, arm) not in seen, "Duplicate repair receipt")
        seen.add((task, arm))
        for phase, sha_field in ((FIRST, "first_sha256"), (FINAL, "final_sha256")):
            key = (task, arm, phase)
            check(
                key in artifacts and artifacts[key] == receipt[sha_field],
                "Mismatched artifact",
            )
            check(grid[key]["family"] == receipt["family"], "Mismatched family")
        first, final = grid[task, arm, FIRST], grid[task, arm, FINAL]
        classification = content_class(final)
        tech = content.technical(receipt)
        check(
            (first["technical"], final["technical"]) == (tech[FIRST], tech[FINAL]),
            "Inconsistent technical transition",
        )
        if receipt["committed"]:
            check(
                (first["technical"], first["joint"], final["technical"], final["joint"])
                == ("fail", "fail", "pass", CONTENT_CLASSES[classification])
                and all(first[field] == final[field] for field in SCORE_FIELDS),
                "Unexpected outcome or content change on a committed repair",
            )
            issue_class = repair_issue_class(receipt["before"])
            grouped[arm, "technical_rescues", classification, issue_class] += 1
        if receipt["execution_status"] == "geometry_unresolved":
            check(
                final["technical"] == final["joint"] == "fail",
                "Unresolved exit marked as pass",
            )
            issue_class = repair_issue_class(receipt["after"])
            grouped[
                arm, "terminal_reference_geometry_failure", classification, issue_class
            ] += 1
    check(
        {(t, a, p) for t, a in seen for p in content.PHASES} == grid.keys(),
        "Missing receipt",
    )
    return grouped


def distribution(counts, panel, arms):
    by_issue = {
        issue: {
            outcome: sum(counts[a, panel, outcome, issue] for a in arms)
            for outcome in CONTENT_CLASSES
        }
        for issue in ISSUE_CLASSES
    }
    totals = {
        outcome: sum(row[outcome] for row in by_issue.values())
        for outcome in CONTENT_CLASSES
    }
    return {
        "seats": sum(totals.values()),
        "post_repair_content_outcomes": totals,
        "by_geometry_issue_class": by_issue,
    }


def build(batch, vault):
    scores, roster, artifacts = content.score_checkpoints(batch, vault)
    receipts = load_repair_rows(batch)
    score_grid = sorted(scores, key=lambda r: (r["task"], r["arm"], r["phase"]))
    repair_grid = sorted(
        (r["task"], r["arm"], r["first_sha256"], r["final_sha256"], b5.indicators([r]))
        for r in receipts
    )
    check(
        digest(content.encode(score_grid)) == SCORE_GRID
        and json.loads(content.TABLE.read_bytes())["private_score_rows_sha256"]
        == SCORE_GRID,
        "Published score-row receipt differs",
    )
    repair_anchor = json.loads(b5.TABLE.read_bytes())
    check(
        digest(content.encode(repair_grid)) == REPAIR_GRID
        and repair_anchor["formal_per_seat_metrics_sha256"] == REPAIR_GRID,
        "Published repair-row receipt differs",
    )
    check(len(receipts) == len(roster) * len(content.ARMS), "Invalid assignment size")
    counts = aggregate(receipts, scores, artifacts)
    panels = ("technical_rescues", "terminal_reference_geometry_failure")
    total = {p: distribution(counts, p, content.ARMS) for p in panels}
    by_arm = {
        a: {p: distribution(counts, p, (a,)) for p in panels} for a in content.ARMS
    }
    for arm, row in by_arm.items():
        anchor = repair_anchor["formal_common_geometry_repair"]["by_arm"][arm]
        check(
            row["technical_rescues"]["seats"] == anchor["committed"]
            and row["terminal_reference_geometry_failure"]["seats"]
            == anchor["exit_status"].get("unresolved", 0),
            "Published repair totals differ",
        )
    return {
        "scope": "Post-hoc join on the same 219 tasks and all six arms, before and after the frozen common geometry repair. A technical rescue is a committed repair changing an initial technical failure into a terminal pass. A terminal reference geometry failure has an emitted card but ended as geometry_unresolved.",
        "interpretation": "Content is A4a reference-value coverage of at least 80% and nonempty A5 with all numeric tokens sourced. For technical rescues only, both_pass counts a three-part pass. A single detected failure remains decisive when the other check is unresolved. No independent review, device evidence or complete-delivery verdict is inferred.",
        "assigned_tasks": len(roster),
        "total": total,
        "by_arm": by_arm,
        "source_sha256": {"score_grid": SCORE_GRID, "repair_grid": REPAIR_GRID},
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument(
        "--out", type=Path, help="Save a new anonymous table in custody"
    )
    args = parser.parse_args()
    batch, vault = args.batch.resolve(), args.vault.resolve()
    out = args.out.resolve() if args.out else None
    if out is not None and (
        not out.parent.is_relative_to(vault) or out.is_relative_to(batch)
    ):
        parser.error("Use a separate custody output directory")
    report = build(batch, vault)
    raw = content.encode(report)
    if out is None:
        check(raw == TABLE.read_bytes(), "Published anonymous table differs")
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as stream:
            stream.write(raw)
    print(json.dumps({"summary_sha256": digest(raw), "total": report["total"]}))


if __name__ == "__main__":
    main()
