"""Join the frozen formal post-hoc scores by checkpoint and exact artifact hash."""

import argparse
import json
from collections import Counter
from itertools import product
from pathlib import Path

from . import button_pixel_census as buttons
from . import formal_arm_content_yield as content
from . import formal_content_button_bounds as margins
from .composite_cost_stats import ARMS, PHASES
from .formal_reference_cost import ROOT, encode
from .packing_projection.dev8_capacity_bounds import save_once, verified

TABLES = ROOT / "paper/out/tables"
CENSUS = "formal_button_pixel_census_20261128"
INPUTS = {
    "seats": f"{CENSUS}/inventory/admin/seats.private.jsonl",
    "buttons": f"{CENSUS}/inventory/admin/buttons.private.jsonl",
    "first_read": f"{CENSUS}/first_read.private.jsonl",
    "second_read": f"{CENSUS}/second_read/verdicts.private.jsonl",
    "technical": "objective_quality_20261128/joined_checkpoints.private.json",
    "executions": "tech_metrics/continuation_final/seats.private.jsonl",
}


def caption_states(batch, frozen):
    sources = frozen["source_sha256"]
    if set(sources) != set(INPUTS):
        raise ValueError("The button input registration changed")
    ledgers = {}
    for key, path in INPUTS.items():
        raw = verified(batch / path, sources[key])
        ledgers[key] = (
            json.loads(raw)
            if key == "technical"
            else [json.loads(line) for line in raw.splitlines() if line.strip()]
        )
    states = {}

    def record(key, artifact, technical, state):
        states[key] = {
            "artifact": artifact,
            "technical": technical,
            "visibility": state,
        }

    computed = buttons.summarize(
        ledgers["seats"],
        ledgers["buttons"],
        ledgers["first_read"],
        ledgers["second_read"],
        ledgers["technical"],
        ledgers["executions"],
        on_seat=record,
    )
    if {**computed, "source_sha256": sources} != frozen:
        raise ValueError("The sealed button census no longer matches its publication")
    return states


def join(rows, roster, artifact_hashes, captions):
    expected = set(product(roster, ARMS, PHASES))
    if artifact_hashes.keys() != expected or captions.keys() != expected:
        raise ValueError("Content and caption decisions must cover the full seat grid")
    result = {}
    for row in rows:
        key = row["task"], row["arm"], row["phase"]
        caption = captions[key]
        if (
            key in result
            or caption["artifact"] != artifact_hashes[key]
            or caption["technical"] != row["technical"]
        ):
            raise ValueError(
                "The content and caption evidence differ in seat, artifact or technical state"
            )
        before, visibility = row["joint"], caption["visibility"]
        status = "missing"
        if before == "fail" or visibility == "ellipsis":
            status = "fail"
        elif before == "pass" and visibility in {"clear", "no_button"}:
            status = "pass"
        result[key] = {"joint": status, "content": before, "visibility": visibility}
    if result.keys() != expected:
        raise ValueError("Incomplete combined decisions")
    return result


def arm_summary(rows):
    results = Counter(r["joint"] for r in rows)
    opportunity = Counter(r["visibility"] for r in rows if r["content"] == "pass")
    return {
        "states": {state: results[state] for state in ("pass", "fail", "missing")},
        "visibilities_among_content_confirmed": dict(sorted(opportunity.items())),
    }


def joined_decisions(batch, vault):
    batch, vault = batch.resolve(), vault.resolve()
    if not batch.is_relative_to(vault) or vault.is_relative_to(ROOT):
        raise ValueError("Formal inputs must remain in the sealed custody directory")
    frozen_content, frozen_captions, _ = (
        json.loads(verified(TABLES / file, seal)) for file, seal in margins.PINS.items()
    )
    rows, roster, artifacts = content.score_checkpoints(batch, vault)
    if content.report(rows, roster) != frozen_content:
        raise ValueError("The sealed content scores no longer match their publication")
    captions = caption_states(batch, frozen_captions)
    joint = join(rows, roster, artifacts, captions)
    return roster, artifacts, joint, frozen_captions


def decision_digest(artifacts, joint):
    return content.digest(
        encode(
            [
                {
                    "task": t,
                    "arm": arm,
                    "phase": phase,
                    "artifact_sha256": artifacts[t, arm, phase],
                    **joint[t, arm, phase],
                }
                for t, arm, phase in sorted(joint)
            ]
        )
    )


def exact(batch, vault):
    roster, artifacts, joint, frozen_captions = joined_decisions(batch, vault)
    old_bounds = margins.bounds(TABLES)["checkpoints"]
    cohorts = {}
    for label, tasks in (
        ("all_assigned", list(roster)),
        (
            "original_sources",
            [t for t in roster if roster[t]["included_in_217_sensitivity"]],
        ),
    ):
        checkpoints = {}
        for phase in PHASES:
            pairs = [
                {
                    "task": t,
                    "family": roster[t]["family"],
                    **{a: joint[t, a, phase] for a in ARMS},
                }
                for t in tasks
            ]
            summaries = {a: arm_summary([p[a] for p in pairs]) for a in ARMS}
            comparisons = {
                f"L5_minus_{earlier}": content.compare(
                    pairs, earlier=earlier, later="L5"
                )
                for earlier in ("L4", "L6")
            }
            if label == "all_assigned":
                for arm, row in summaries.items():
                    lower, upper = old_bounds[phase]["arms"][arm][
                        "joint_confirmed_marginal_bounds"
                    ]
                    if not lower <= row["states"]["pass"] <= upper:
                        raise ValueError(
                            "Exact intersection contradicts its public marginal bounds"
                        )
            checkpoints[phase] = {"arms": summaries, "paired": comparisons}
        cohorts[label] = {
            "tasks": len(tasks),
            "families": len({roster[t]["family"] for t in tasks}),
            "checkpoints": checkpoints,
        }
    return {
        "scope": "Exploratory conjunction of common technical acceptance, at least 80% reference-value coverage, nonempty fully sourced numeric tokens and no confirmed renderer-added ellipsis on emitted native buttons. No-button artifacts meet the added button condition. Both components are keyed to the same archived artifact.",
        "inference": "All-assigned paired obtained-rate difference and percentile interval from 10,000 registered-family resamples. The separate finite-cohort bounds allow every unresolved outcome. No joint-equivalence threshold was predeclared. The original complete-delivery endpoint remains separate.",
        "native_button_evidence": frozen_captions["caption_evidence"],
        "caption_vote_files_byte_identical": frozen_captions["source_sha256"][
            "first_read"
        ]
        == frozen_captions["source_sha256"]["second_read"],
        "checked_seats": len(joint),
        "cohorts": cohorts,
        "private_seat_decisions_sha256": decision_digest(artifacts, joint),
        "source_sha256": margins.PINS,
        "new_model_calls": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.out.resolve().is_relative_to(args.vault.resolve()):
        parser.error("Verify the anonymous result in custody before publishing it")
    save_once(args.out, exact(args.batch, args.vault))
