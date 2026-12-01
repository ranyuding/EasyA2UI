"""Locate T08's paired technical differences using the sealed common repair logs."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import t08_formal_runner as runner
from . import t08_paired_outcomes as outcome
from . import t08_remaining_pairs as series
from .failure_modes import CONTAINER_CODES, TEXT_CODES
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import save_once

MEASURED = {"initial_pass", "round_1_pass", "round_2_pass", "geometry_unresolved"}
PASSED = MEASURED - {"geometry_unresolved"}
UNKNOWN = {"unexecuted", "provider_receipt_unavailable", "geometry_unsupported"}
PAIR_CATEGORIES = ("both_pass", "direct_only", "controlled_only", "neither_pass")
PAIR_GROUP = dict(
    zip(
        ((True, True), (True, False), (False, True), (False, False)),
        PAIR_CATEGORIES,
        strict=True,
    )
)


def geometry_class(issues):
    codes = {issue["code"] for issue in issues}
    check(codes <= TEXT_CODES | CONTAINER_CODES, "Unknown reference geometry code")
    if not codes:
        return "clean"
    if codes <= TEXT_CODES:
        return "text_only"
    if codes <= CONTAINER_CODES:
        return "container_only"
    return "text_and_container"


def geometry_only_box_guard(attempt):
    return (
        bool(attempt["actions"] and attempt["moved_previously_valid_boxes"])
        and not attempt["candidate_violations"]
        and attempt["protected_semantics_equal"] is True
    )


def inspect(row):
    if row is None:
        return {"end": "unexecuted"}
    if not row["provider_completed"]:
        return {"end": "provider_receipt_unavailable"}

    execution = row["evaluation"]
    exit_log = execution["exit"]
    match exit_log["status"]:
        case "not_reached":
            check(
                row["format"]["format_decoded"] is False,
                "Exited before common checks without a format rejection",
            )
            return {"end": "format_rejected"}
        case "skipped_source_check":
            check(
                bool(execution["first_native"]["checks"]["errors"]),
                "Artifact gate has no recorded errors",
            )
            return {"end": "independent_artifact_gate"}
        case "unsupported":
            check(
                execution["status"] == "geometry_unknown" and not exit_log["rounds"],
                "Unmeasurable geometry attempted repair",
            )
            return {"end": "geometry_unsupported"}

    before = geometry_class(exit_log["before"])
    after = geometry_class(exit_log["after"])
    rounds = exit_log["rounds"]
    first = execution["first_native"]["sha256"]
    final = execution["final_native"]["sha256"]
    check(
        [r["round"] for r in rounds] == list(range(1, len(rounds) + 1)),
        "Repair round order changed",
    )
    accepted = [r["round"] for r in rounds if r["accepted"]]
    match exit_log["status"]:
        case "no_change":
            check(
                before == after == "clean" and not rounds and first == final,
                "Initial pass differs from original",
            )
            end = "initial_pass"
        case "repaired":
            number = exit_log["accepted_round"]
            check(
                accepted == [number]
                and number == len(rounds)
                and number in (1, 2)
                and before != "clean"
                and after == "clean",
                "Inconsistent accepted repair",
            )
            end = f"round_{number}_pass"
        case "unresolved":
            check(
                not accepted
                and len(rounds) == exit_log["maximum_rounds"] == 2
                and exit_log["after"] == exit_log["before"]
                and first == final,
                "Unresolved output did not retain its original",
            )
            end = "geometry_unresolved"
        case _:
            raise ValueError("Unexpected frozen repair status")
    check(
        (execution["status"] == "accepted") == (end in PASSED),
        "Endpoint verdict differs from common repair log",
    )
    return {
        "end": end,
        "first_sha256": first,
        "initial_geometry": before,
        "attempts": len(rounds),
        "has_clean_candidate_blocked_by_box_guard": any(
            map(geometry_only_box_guard, rounds)
        ),
    }


def outcome_group(direct, controlled):
    if direct in UNKNOWN or controlled in UNKNOWN:
        return "unknown_side"
    return PAIR_GROUP[direct in PASSED, controlled in PASSED]


def diagnose(pairs, rows):
    tasks = {pair["task"] for pair in pairs}
    indexed = {(row["task"], row["arm"]): row for row in rows}
    check(
        len(indexed) == len(rows)
        and len(tasks) == len(pairs)
        and indexed.keys() <= {(task, arm) for task in tasks for arm in outcome.ARMS},
        "Unexpected or duplicate T08 seat",
    )
    seats = {arm: Counter() for arm in outcome.ARMS}
    initial = {arm: Counter() for arm in outcome.ARMS}
    attempted = Counter()
    box_guard = Counter()
    combinations, measurable, known = Counter(), Counter(), Counter()
    matching_first = 0
    for pair in pairs:
        task = pair["task"]
        left, right = (inspect(indexed.get((task, arm))) for arm in outcome.ARMS)
        for arm, row in zip(outcome.ARMS, (left, right), strict=True):
            seats[arm][row["end"]] += 1
            if row["end"] in MEASURED:
                initial[arm][row["initial_geometry"]] += 1
                attempted[arm] += row["attempts"]
            if row["end"] == "geometry_unresolved":
                box_guard[arm] += row["has_clean_candidate_blocked_by_box_guard"]
        a, b = left["end"], right["end"]
        group = outcome_group(a, b)
        known[group] += 1
        combinations[a, b] += 1
        if a in MEASURED and b in MEASURED:
            measurable[group] += 1
            matching_first += left["first_sha256"] == right["first_sha256"]

    return {
        "scope": "Same-input terminal and common reference-geometry repair replay on the existing T08 roster. This diagnostic does not infer visual or business quality or hold generated layouts fixed.",
        "assigned_pairs": len(pairs),
        "new_model_requests": 0,
        "new_device_runs": 0,
        "arms": {
            arm: {
                "terminal_class": dict(seats[arm]),
                "initial_geometry_on_measurable_seats": dict(initial[arm]),
                "common_repair_attempts": attempted[arm],
                "unresolved_with_geometrically_clean_candidate_blocked_by_retained_boxes": box_guard[
                    arm
                ],
            }
            for arm in outcome.ARMS
        },
        "paired_terminal_classes": [
            {"direct": a, "controlled_text": b, "pairs": n}
            for (a, b), n in sorted(combinations.items())
        ],
        "technical_pair_counts": {
            name: known[name] for name in (*PAIR_CATEGORIES, "unknown_side")
        },
        "both_reference_geometry_measurable": {
            "pairs": sum(measurable.values()),
            "byte_identical_first_artifact_pairs": matching_first,
            **{name: measurable[name] for name in PAIR_CATEGORIES},
        },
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
        "Wrong T08 series registration",
    )
    recovered, summaries = series.windows(
        prep, manifest, tasks, frozen, output, rest, None
    )
    rows = previous_rows + recovered
    combined = (output / "paired_observations.public.json").read_bytes()
    published = json.loads(combined)
    check(
        series.report(batch, manifest, rows, prior + summaries, series_sha)
        == published,
        "Terminal T08 evidence no longer reproduces",
    )
    result = diagnose(manifest["pairs"], rows)
    totals = published["all_assigned"]["technical"]
    check(
        list(result["technical_pair_counts"].values())
        == [
            totals[k]
            for k in (
                "both_pass",
                "only_direct_pass",
                "only_controlled_text_pass",
                "both_fail",
                "pairs_with_missing",
            )
        ],
        "Repair pair counts disagree with the frozen result",
    )
    return {**result, "combined_summary_sha256": digest(combined)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("vault", "batch", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("schedule-sha", "series-sha"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    vault = args.vault.resolve()
    check(
        args.out.resolve().parent == vault / series.OUTPUT,
        "Store the result in custody",
    )
    result = replay(vault, args.batch.resolve(), args.schedule_sha, args.series_sha)
    save_once(args.out.resolve(), result)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
