"""Count unresolved visual-review units using the sealed original images and date evidence."""

import argparse
import json
from functools import cache
from pathlib import Path

from . import formal_date_readout as date
from . import formal_visual_review_units as visual
from .fixed_content_repeats import canonical, check, digest
from .formal_delivery_deadline_replay import DATE_SHA
from .packing_projection.dev8_capacity_bounds import verified

TABLE = date.TABLE.with_name("formal_current_review_workload.json")
ORIGINAL_UNITS = TABLE.with_name("formal_visual_review_units.json")
ORIGINAL_UNITS_SHA = "458f16d0a77f20a4126ef135df51ece92c33dd10096796510a246fc28c00ecf7"
MAP_SHA = "10df71efdf1d217021922a8e8565bcf0d37800018e59a0db48d0da50c7d6644a"
COUNTS_SHA = "be6a90d789af5cf3164320621e868a560a3f07c90af8b2d3be69ec35a153e852"
PHASES = (*visual.POINTS, "both_checkpoints")
METRICS = {
    "positions",
    "captured_positions",
    "positions_without_capture",
    "unique_case_arm_artifact_and_image",
    "unique_case_artifact_and_image",
    "cross_checkpoint_reuse_positions",
    "additional_cross_arm_reuse_positions",
}


def envelope(scopes):
    return {
        "schema": "formal-date-evidence-visual-workload-v1",
        "denominator": "Original 219 assigned tasks, six arms, two checkpoints. Only seats still unknown after the sealed direct evidence through current-date readout enter this workload.",
        "interpretation": "Per reviewer, potential absolute visual judgments. Reuse requires the same request, input, registry, A2UI and PNG, and the reviewer's permission. This count neither grants permission nor transfers preferences, human scores, action outcomes or business judgments. Missing captures cannot be visually rated.",
        "source_sha256": {
            "direct_evidence": DATE_SHA,
            "original_visual_inventory": ORIGINAL_UNITS_SHA,
            "canonical_private_unit_map": MAP_SHA,
        },
        "scopes": scopes,
        "new_human_reviews": 0,
        "new_model_calls": 0,
        "new_device_runs": 0,
    }


def verify_public(data):
    """Verify anonymous counts, denominators and deduplication relationships with public inputs."""
    direct = json.loads(verified(date.TABLE, DATE_SHA))["cohorts"]
    previous = json.loads(verified(ORIGINAL_UNITS, ORIGINAL_UNITS_SHA))
    check(
        previous["private_review_map_sha256"] == MAP_SHA,
        "Published unit map registration differs",
    )
    scopes = data["scopes"]
    check(
        data == envelope(scopes) and scopes.keys() == visual.SCOPE_ARMS.keys(),
        "Unexpected public schema",
    )
    for name, arms in visual.SCOPE_ARMS.items():
        periods = scopes[name]
        check(periods.keys() == set(PHASES), "Missing review scope checkpoint")
        for period, counts in periods.items():
            active = visual.POINTS if period == "both_checkpoints" else (period,)
            expected = sum(
                direct[f"219/{ph}"]["delivery"]["arms"][arm]["unknown"]
                for ph in active
                for arm in arms
            )
            check(
                counts.keys() == METRICS
                and all(type(n) is int and n >= 0 for n in counts.values()),
                "Invalid workload count",
            )
            check(
                counts["positions"]
                == expected
                == counts["captured_positions"] + counts["positions_without_capture"],
                "Unresolved seats differ from date evidence",
            )
            within = counts["unique_case_arm_artifact_and_image"]
            shared = counts["unique_case_artifact_and_image"]
            check(
                within + counts["cross_checkpoint_reuse_positions"]
                == counts["captured_positions"]
                and shared + counts["additional_cross_arm_reuse_positions"] == within,
                "Reuse counts do not reconcile",
            )
            prior = previous["scopes"][name][period][
                "only_unresolved_complete_delivery"
            ]
            check(
                all(counts[k] <= prior[k] for k in METRICS),
                "Subset exceeded its original review inventory",
            )
            if period != "both_checkpoints":
                check(
                    counts["cross_checkpoint_reuse_positions"] == 0,
                    "Cross-checkpoint reuse in one checkpoint",
                )
        for field in ("positions", "captured_positions", "positions_without_capture"):
            check(
                periods["both_checkpoints"][field]
                == sum(periods[p][field] for p in visual.POINTS),
                "Checkpoint denominators do not add up",
            )
        for field in (
            "unique_case_arm_artifact_and_image",
            "unique_case_artifact_and_image",
        ):
            singles = [periods[p][field] for p in visual.POINTS]
            check(
                max(singles) <= periods["both_checkpoints"][field] <= sum(singles),
                "Invalid union size",
            )

    check(
        digest(canonical(scopes)) == COUNTS_SHA,
        "Counts differ from the sealed paired replay",
    )


def build(batch, units_path, *, on_positions=None):
    """Revalidate original capture receipts and count the remaining unresolved positions."""
    batch, units_path = Path(batch).resolve(), Path(units_path)
    groups = json.loads(units_path.read_bytes())
    check(digest(canonical(groups)) == MAP_SHA, "Sealed private unit map differs")
    mapped = {}
    for unit, records in groups.items():
        for row in records:
            key = row["task"], row["arm"], row["checkpoint"]
            check(key not in mapped, "Repeated original position")
            mapped[key] = unit, row

    @cache
    def file(path, sha):
        resolved = (batch / path).resolve()
        check(resolved.is_relative_to(batch), "Capture path leaves custody")
        verified(resolved, sha)

    @cache
    def proof(path, sha):
        resolved = (batch / path).resolve()
        check(resolved.is_relative_to(batch), "Receipt path leaves custody")
        return json.loads(verified(resolved, sha))

    identities, states = {}, {}

    def collect(name, tasks, phase, grid, updated):
        if name != f"219/{phase}":
            return
        check(
            len(tasks) == 219 and phase in visual.POINTS, "Original assignment differs"
        )
        for task in tasks:
            for arm in visual.ARMS:
                key = task, arm, phase
                check(key not in identities, "Duplicate cohort position")
                row = grid[key]
                identity = visual.visual_identity(row, proof, file)
                identities[key] = identity
                states[key] = updated[key]
                if identity is None:
                    check(key not in mapped, "Uncaptured seat in unit map")
                else:
                    unit, saved = mapped[key]
                    check(
                        digest(canonical(identity)) == unit
                        and (
                            saved["artifact_sha256"],
                            saved["image_sha256"],
                            saved["capture_ref"],
                        )
                        == (
                            identity[-2],
                            identity[-1],
                            row["provenance"]["capture"]["screenshot_ref"],
                        ),
                        "Original receipt differs from its sealed review unit",
                    )

    reproduced = date.build(batch, on_cohort=collect)
    check(
        reproduced == json.loads(verified(date.TABLE, DATE_SHA)),
        "Direct evidence failed to reproduce",
    )
    check(
        len(identities) == 219 * len(visual.ARMS) * len(visual.POINTS)
        and {k for k, identity in identities.items() if identity is not None}
        == mapped.keys(),
        "Incomplete original capture grid",
    )
    scopes = {}
    for name, arms in visual.SCOPE_ARMS.items():
        scopes[name] = {}
        for phase in PHASES:
            keys = [
                k
                for k in identities
                if k[1] in arms and (phase == "both_checkpoints" or k[2] == phase)
            ]
            scopes[name][phase] = visual.summarize(keys, identities, states)[
                "only_unresolved_complete_delivery"
            ]
    data = envelope(scopes)
    verify_public(data)
    if on_positions is not None:
        on_positions(identities, states)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path)
    parser.add_argument("--units", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    if bool(args.batch) != bool(args.units):
        parser.error("--batch and --units must be supplied together")
    if args.batch:
        data = build(args.batch, args.units)
    else:
        data = json.loads(TABLE.read_bytes())
        verify_public(data)
    if args.emit_aggregate:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        check(data == json.loads(TABLE.read_bytes()), "Published workload differs")
        print("Verified unresolved visual workload for all four scopes.")


if __name__ == "__main__":
    main()
