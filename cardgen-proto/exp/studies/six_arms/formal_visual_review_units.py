"""Audit exact visual-review reuse across six arms and two checkpoints."""

import argparse
import json
from collections import Counter
from functools import cache
from pathlib import Path

from . import formal_same_card_countdown_bounds as latest
from . import formal_step_readability_delivery as step_readability
from . import formal_subday_countdown as countdown
from . import paired_delivery_bounds as bounds
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import save_once

ARMS = countdown.entries.ARMS
POINTS = bounds.POINTS
SCOPE_ARMS = {
    "all_six": ARMS,
    "planned_l5_l4": ("L4", "L5"),
    "secondary_l5_l6": ("L5", "L6"),
    "both_pairs": ("L4", "L5", "L6"),
}
PHASES = {"raw_first": "first_native", "after_common_repair": "final_native"}
STEP_TABLE = latest.TABLE.with_name("formal_step_readability_delivery.json")
STEP_TABLE_SHA = "0acec3876c67945aadadcf0635a12ef1f35ee323a385e29c9c25d3ac84c47e85"


def visual_identity(seat, proof_for, verify_file):
    task, arm, phase = seat["task_id"], seat["arm"], seat["checkpoint"]
    prov = seat["provenance"]
    cap = prov["capture"]
    if cap is None:
        return None
    artifact = seat["artifact_sha256"]
    receipt = proof_for(cap["proof_ref"], cap["proof_sha256"])
    check(
        seat["execution"]["status"] == "native_captured"
        and (
            receipt["task"],
            receipt["arm"],
            receipt["input_sha256"],
            receipt["input_return_sha256"],
        )
        == (task, arm, artifact, artifact)
        and receipt["status"] == "captured"
        and PHASES[phase] in receipt["phases"]
        and receipt["run_id"] == cap["capture_run_id"]
        and receipt["terminal"]["state"] == cap["host_state"]
        and receipt["screenshot_sha256"] == cap["screenshot_sha256"]
        and cap["artifact_sha256"] == artifact,
        "Native receipt does not identify this task, artifact or checkpoint",
    )
    verify_file(prov["artifact_ref"], artifact)
    verify_file(cap["screenshot_ref"], cap["screenshot_sha256"])
    verify_file(
        Path(cap["proof_ref"]).with_name("received-input.jsonl").as_posix(), artifact
    )
    return (
        task,
        seat["input_sha256"],
        prov["raw_request_sha256"],
        prov["packaged_request_sha256"],
        prov["registry_sha256"],
        artifact,
        cap["screenshot_sha256"],
    )


def summarize(positions, identities, states):
    def count(keys):
        captured = {key: identities[key] for key in keys if identities[key] is not None}
        within_arm = {(key[1], identity) for key, identity in captured.items()}
        shared = set(captured.values())
        return {
            "positions": len(keys),
            "captured_positions": len(captured),
            "positions_without_capture": len(keys) - len(captured),
            "unique_case_arm_artifact_and_image": len(within_arm),
            "unique_case_artifact_and_image": len(shared),
            "cross_checkpoint_reuse_positions": len(captured) - len(within_arm),
            "additional_cross_arm_reuse_positions": len(within_arm) - len(shared),
        }

    return {
        "all_visual_quality": count(positions),
        "only_unresolved_complete_delivery": count(
            [k for k in positions if states[k] == "unknown"]
        ),
        "delivery_states": dict(sorted(Counter(states[k] for k in positions).items())),
    }


def build(batch):
    _, verified_delivery = latest.sources()
    last = json.loads(bounds.verified(STEP_TABLE, STEP_TABLE_SHA))["cohorts"]
    matched, _ = countdown.screen(batch)
    check(len(matched) == 1, "Unrecognized explicit countdown population")
    ((task, witness),) = matched.items()
    frame_index = countdown.frames.load_frame_index(batch)
    roster = {
        r["task_id"]: r
        for r in countdown.entries.lines(batch / "analysis/roster.jsonl", bounds.ROSTER)
    }

    @cache
    def verify_file(path, sha):
        location = (batch / path).resolve()
        check(location.is_relative_to(batch), "Capture file escaped custody")
        bounds.verified(location, sha)

    @cache
    def proof_for(path, sha):
        location = (batch / path).resolve()
        check(location.is_relative_to(batch), "Capture proof escaped custody")
        return json.loads(bounds.verified(location, sha))

    original_grid, step_omissions = None, None
    states = {}
    for name, tasks, phase, grid, _, scenarios in countdown.previous.checked_cohorts(
        batch
    ):
        if original_grid is None:
            original_grid = grid
            step_omissions = {
                seat
                for seat, outcome in step_readability.audit(batch, grid).items()
                if outcome == "confirmed_no_alternative"
            }
        expected = verified_delivery[name]["direct_with_first_frame_omission"]
        current = (
            latest.checked_transition(
                batch, grid, scenarios["direct"], phase, task, witness, frame_index
            )
            if task in tasks
            else scenarios["direct"]
        )
        check(
            countdown.previous.summarize(current, tasks, phase) == expected,
            "Complete-delivery evidence through countdown checks did not reproduce",
        )
        updated = dict(current)
        for key in step_omissions:
            if key[0] in tasks and key[2] == phase:
                check(
                    updated[key] == "unknown",
                    "Step omission overlaps resolved evidence",
                )
                updated[key] = "fail"
        check(
            countdown.previous.summarize(updated, tasks, phase)
            == last[name]["delivery"],
            "Complete-delivery evidence through step checks did not reproduce",
        )
        if len(tasks) == len(roster):
            keys = {(t, arm, phase) for t in tasks for arm in ARMS}
            check(not (keys & states.keys()), "Duplicate checkpoint rows")
            states.update({k: updated[k] for k in keys})

    check(
        original_grid is not None and original_grid.keys() == states.keys(),
        "Incomplete original and final evidence grids",
    )
    inputs, identities = {}, {}
    for key, row in original_grid.items():
        prov = row["provenance"]
        bundle = (
            row["input_sha256"],
            prov["raw_request_sha256"],
            prov["packaged_request_sha256"],
            prov["registry_sha256"],
        )
        check(
            roster[key[0]]["raw_request_sha256"] == bundle[1]
            and inputs.setdefault(key[0], bundle) == bundle,
            "Input differs within an assigned task",
        )
        identities[key] = visual_identity(row, proof_for, verify_file)

    report = {}
    private_groups = {}
    for scope, arms in SCOPE_ARMS.items():
        selected = [k for k in states if k[1] in arms]
        report[scope] = {
            phase: summarize(
                [k for k in selected if k[2] == phase],
                identities,
                states,
            )
            for phase in POINTS
        }
        report[scope]["both_checkpoints"] = summarize(selected, identities, states)
    for key, identity in identities.items():
        if identity is not None:
            unit = digest(canonical(identity))
            capture = original_grid[key]["provenance"]["capture"]
            private_groups.setdefault(unit, []).append(
                {
                    "task": key[0],
                    "arm": key[1],
                    "checkpoint": key[2],
                    "delivery_state": states[key],
                    "artifact_sha256": identity[-2],
                    "image_sha256": identity[-1],
                    "capture_ref": capture["screenshot_ref"],
                }
            )

    return {
        "scope": "Potential per-reviewer deduplication of absolute visual judgments across original captured seats. Reuse requires identical assigned request and input, registry, A2UI bytes and PNG bytes, each linked to its original native receipt. Paired preference judgments and comparisons in different page contexts are outside the scope.",
        "interpretation": "Unknown-only work uses 385 known failures per checkpoint, including the verified step omissions. This inventory does not apply earlier reviews, transfer action or business verdicts, or authorize score reuse. An unsigned reuse policy has no effect on recorded scores.",
        "source_sha256": {
            "roster": bounds.ROSTER,
            "observations": bounds.GRIDS["original"][1],
            "countdown_direct_evidence": latest.COUNTDOWN_SHA,
            "step_readability_direct_evidence": STEP_TABLE_SHA,
        },
        "assigned_tasks": len(roster),
        "scopes": report,
        "private_review_map_sha256": digest(canonical(private_groups)),
        "new_human_reviews": 0,
        "new_model_calls": 0,
        "new_device_runs": 0,
    }, private_groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "vault", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    batch, vault, out = (p.resolve() for p in (args.batch, args.vault, args.out))
    if out.parent != vault or not batch.is_relative_to(vault) or out == batch:
        parser.error(
            "Use formal custody inputs and a separate custody output directory"
        )
    report, units = build(batch)
    save_once(out / "visual_units.private.json", units)
    save_once(out / "summary.public.json", report)
    print(json.dumps(report["scopes"]["all_six"]["both_checkpoints"]))


if __name__ == "__main__":
    main()
