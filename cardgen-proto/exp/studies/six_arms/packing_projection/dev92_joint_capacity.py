"""Reconcile development failures with capacity certificates and actual witnesses."""

import argparse
import importlib
import json
import sys
from collections import Counter
from pathlib import Path

from ..dev92_visual_pairs import checked, load_pairs
from ..dev92_width_replay import PINS
from ..dev_width_search import value_width
from . import dev8_capacity_bounds as bounds
from .dev8_capacity_ownership import owner_fronts

BASE = "layout_4arm_dev92_20261201"
WIDTH = "dev92_alternate_width_20261201"
DIAGNOSTIC = "posthoc_v2_capacity_diagnostic/diagnostic.private.json"
PINS_LOCAL = {
    f"{BASE}/{DIAGNOSTIC}": "2868d052d7434da11bb78b640bcd7b4793bdd5383de899b6f321d3b0e7fe1aed",
    f"{WIDTH}/pixel_audit/qualified_additions.private.json": "86f87d98e84a0279447dfac3a7643fb80e326c8cc8fcce883531f7fac0a5ce7a",
}


def stage_for(base):
    for name, digest in PINS.items():
        bounds.verified(base / name, digest)
    sys.path.insert(0, str(base / "runner"))
    original = importlib.import_module("replay_program_v2").run
    _, registration = original.registration()
    if registration != original.read(base / "runner/registration.private.json"):
        raise ValueError("The frozen development run or its dependencies changed")
    stage = original.pilot.stage
    bounds.verified(stage.SNAPSHOT / "measure.py", bounds.MEASURE)
    bounds.verified(stage.REGULAR, bounds.REGULAR)
    bounds.verified(stage.BOLD, bounds.BOLD)
    return stage


def leaves_for(stage, content, *, protect_values=False):
    w, h = stage._canvas(content["size"])
    inner = w - 2 * bounds.PAD
    entries, actions = stage._index(content)
    leaves = []
    for ref in entries:
        node = {"kind": "button" if ref in actions else "text", "ref": ref}
        minimum = value_width(stage, node, entries) if protect_values else 0
        options = bounds.leaf_boxes(
            stage, node, entries, inner, h, minimum_width=minimum
        )
        leaves.append({"ref": ref, "frontier_units": options})
    if not leaves or leaves[0]["ref"] != "title":
        raise ValueError("This audit requires the projected title as the first leaf")
    return leaves


def unrestricted(leaves, w, h):
    frontiers = [leaf["frontier_units"] for leaf in leaves]
    area = bounds.area_height(frontiers, (w - 2 * bounds.PAD) * bounds.Q)
    if area is None:
        return "no_legal_leaf_box", None
    if area + 2 * bounds.PAD > h:
        return "total_area_lower_bound_exceeds_viewport", area + 2 * bounds.PAD
    result = bounds.capacity(frontiers, w, h)
    if result["free_excluded"]:
        return "excluded_arbitrary_slicing", None
    if result["title_own_row_excluded"]:
        return "excluded_title_full_row_only", result["free_min_if_fits_vp"]
    return "optimistically_feasible_with_full_title_row", result[
        "title_own_row_min_if_fits_vp"
    ]


def owner_minimum(stage, content, leaves, *, protect_values):
    w, h = stage._canvas(content["size"])
    if protect_values:
        leaves = leaves_for(stage, content, protect_values=True)
    # An elevated search ceiling reports the exact minimum around the real limit.
    # No witness here comes from an expanded canvas in the actual replay.
    _, front = owner_fronts(content, leaves, (w - 2 * bounds.PAD) * bounds.Q, 2 * h)
    return min((r[1] + 2 * bounds.PAD for r in front), default=None)


def inspect(vault):
    base = vault / BASE
    stage = stage_for(base)
    successes, _ = load_pairs(vault)
    roster = checked(
        base / "runner/output/completed.private.json",
        PINS["runner/output/completed.private.json"],
    )["cases"]
    diagnostic, additions = (
        checked(vault / name, digest) for name, digest in PINS_LOCAL.items()
    )
    failures = {
        row["task"]: row["kind"] for row in diagnostic["jointly_failed_capacity"]
    }
    ready = {case["task_id"] for case in roster if case["plan"]["layout_ready"]}
    if set(failures) != ready - {case["task_id"] for case in successes}:
        raise ValueError(
            "The certificates no longer cover the exact common failure cohort"
        )
    kinds, outcomes, unknowns = Counter(), Counter(), Counter()
    rows, near, upstream = [], [], []
    for case in roster:
        task = case["task_id"]
        if task in ready and task not in failures:
            continue
        row = {"task": task, "size": case["size"]}
        rows.append(row)
        reason = case["plan"].get("reason")
        if task not in ready:
            unknowns[reason] += 1
            row["frozen_upstream_reason"] = reason
        digest = case["content_sha256"]
        if not digest:
            continue
        folder = base / "runner/output/cases" / task / "shared"
        content = checked(folder / "content.json", digest)
        bounds.verified(folder / "selected_source.json", case["selected_source_sha256"])
        w, h = stage._canvas(case["size"])
        leaves = leaves_for(stage, content)
        kind, height = unrestricted(leaves, w, h)
        row.update(relaxation=kind, height_vp=height, content_sha256=digest)
        if task not in ready:
            upstream.append(
                {
                    k: row[k]
                    for k in (
                        "size",
                        "frozen_upstream_reason",
                        "relaxation",
                        "height_vp",
                    )
                }
            )
            continue
        if kind != failures[task]:
            raise ValueError("The earlier capacity classification did not reproduce")
        kinds[kind] += 1
        if kind != "optimistically_feasible_with_full_title_row":
            if task in additions:
                raise ValueError(
                    "A verified witness contradicts a capacity certificate"
                )
            outcomes[kind] += 1
            continue
        ordinary = owner_minimum(stage, content, leaves, protect_values=False)
        protected = owner_minimum(stage, content, leaves, protect_values=True)
        if ordinary is None or protected is None or protected < ordinary:
            raise ValueError(
                "The recorded near-fit cases must have two measurable bounds"
            )
        if task in additions:
            artifact = additions[task]
            bounds.verified(
                vault / WIDTH / "new_candidates" / f"{artifact}.jsonl", artifact
            )
            row["browser_width_witness_sha256"] = artifact
        status = (
            "excluded_with_distinct_owners"
            if ordinary > h
            else "fits_only_when_complete_values_may_wrap"
            if protected > h
            else "within_protected_capacity"
        )
        outcomes[status] += 1
        metrics = {
            "size": case["size"],
            "optimistic_vp": height,
            "grouped_vp": ordinary,
            "grouped_with_protected_values_vp": protected,
            "browser_width_witness": task in additions,
            "disposition": status,
        }
        row.update(metrics)
        near.append(metrics)
    if (
        len(roster),
        len(successes),
        len(failures),
        sum(unknowns.values()),
        len(upstream),
    ) != (92, 45, 34, 13, 8):
        raise ValueError("The development cohort changed")
    public = {
        "scope": "Development-only retrospective audit under fixed selected content, reference typography, original canvas, 10vp inset, 4vp gap and slicing Row/Column trees. Preserves the original four-arm results.",
        "original_common_outcome": {
            "pass": len(successes),
            "fail": len(failures),
            "upstream_unknown": sum(unknowns.values()),
        },
        "recomputed_common_failure_categories": dict(kinds),
        "dispositions_after_owner_and_value_constraints": dict(outcomes),
        "formerly_unresolved_capacity_cases": sorted(
            near,
            key=lambda r: (
                r["size"],
                r["grouped_vp"],
                r["grouped_with_protected_values_vp"],
            ),
        ),
        "upstream_stops": dict(unknowns),
        "upstream_projected_content_check": sorted(
            upstream, key=lambda r: (r["frozen_upstream_reason"], r["height_vp"] or 0)
        ),
        "interpretation": "Grouped constraints require each entity and its actions in one subtree and a full-width independent title. Protected values require enough available width for the measured date, numeric value or unit span; this is a necessary width, and even a fitting bound does not prove an unbroken rendered string. An upstream projection is not a complete answer. Browser witnesses concern selected text, while native legibility and complete request delivery remain separate.",
        "model_calls": 0,
        "device_runs": 0,
        "evidence_sha256": {
            **PINS_LOCAL,
            "completion": PINS["runner/output/completed.private.json"],
            "regular_font": bounds.REGULAR,
            "bold_font": bounds.BOLD,
            "measurement": bounds.MEASURE,
        },
    }
    return rows, public


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.out.resolve().parent != args.vault.resolve():
        parser.error("Output must be directly under the private vault")
    records, report = inspect(args.vault.resolve())
    bounds.save_once(args.out / "diagnostics.private.json", records)
    bounds.save_once(args.out / "summary.public.json", report)
    print(json.dumps(report))
