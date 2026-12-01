"""Sweep the reference-coverage requirement with the other joint checks fixed."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import formal_joint_delivery_tradeoff as tradeoff
from . import formal_joint_resource_caps as caps
from . import formal_reference_cost as reference
from .formal_content_button_bounds import PINS
from .formal_content_button_exact import PHASES
from .packing_projection.dev8_capacity_bounds import save_once, verified

THRESHOLDS = (60, 70, 80, 90, 100)
REFERENCE_SHA = "8197976c250bf3121030ba48433c023e493b54f57705ad048ce5bc120b323e78"
DUAL_CAP_SHA = "c2ba5169290778ff0f3867a7d8c4a5b6034ce72f8de884a1797d25c4f479563c"
FINAL_CAP = (5, 4000)


def verdict(row, caption, threshold):
    if (
        row["technical"] == "fail"
        or row["fidelity"] == "some_unsourced"
        or caption == "ellipsis"
    ):
        return "fail"
    if row["coverage_state"] != "measured":
        return "missing"
    hits, total = row["covered"], row["references"]
    if not 0 <= hits <= total or total <= 0:
        raise ValueError("Measured reference coverage needs a positive denominator")
    if 100 * hits < threshold * total:
        return "fail"
    if (
        row["technical"] == "pass"
        and row["fidelity"] == "all_sourced"
        and caption in {"clear", "no_button"}
    ):
        return "pass"
    return "missing"


def totals(tasks, states):
    arms = {}
    for arm in tradeoff.ARMS:
        found = Counter(states[t, arm] for t in tasks)
        arms[arm] = {state: found[state] for state in ("pass", "fail", "missing")}
    compare = {}
    for first, second in (("L4", "L5"), ("L5", "L6")):
        a, b = arms[first], arms[second]
        pairs = Counter(f"{states[t, first]}/{states[t, second]}" for t in tasks)
        compare[f"{second}_minus_{first}"] = {
            "pair_states_in_first_second_order": dict(sorted(pairs.items())),
            "confirmed_pass_difference": b["pass"] - a["pass"],
            "missingness_bounds_tasks": [
                b["pass"] - a["pass"] - a["missing"],
                b["pass"] - a["pass"] + b["missing"],
            ],
        }
    return {"arms": arms, "paired": compare}


def reference_matches(batch, vault, roster, frozen_reference):
    registered = reference.registries(batch)
    refs = reference.refs.load_references(batch, vault)
    if refs.keys() != registered.keys() or refs.keys() != roster.keys():
        raise ValueError("Reference and registry must cover the same cohort")
    records = {
        t: reference.case_evidence(ref, registered[t])[1] for t, ref in refs.items()
    }
    if reference.control(records.values()) != frozen_reference["reference_control"]:
        raise ValueError("The original registered-reference control changed")
    matched = [
        t
        for t, row in records.items()
        if row["status"] == "facts_extracted"
        and row["same_value_same_path"] == row["total"]
    ]
    expected = frozen_reference["sensitivity_final"][
        "all_reference_values_in_registered_samples_at_same_paths"
    ]["tasks"]
    if len(matched) != expected:
        raise ValueError("Reference availability subgroup changed")
    return matched


def analyze(batch, vault):
    if not batch.is_relative_to(vault) or vault.is_relative_to(reference.ROOT):
        raise ValueError("Use the formal custody materials outside the working tree")
    exact = tradeoff.exact
    tables = exact.TABLES
    frozen_content, frozen_captions, _ = (
        json.loads(verified(tables / name, sha)) for name, sha in PINS.items()
    )
    frozen_joint = json.loads(
        verified(tables / "formal_content_button_exact.json", tradeoff.EXACT_SHA)
    )
    frozen_reference = json.loads(verified(reference.TABLE, REFERENCE_SHA))
    dual = json.loads(
        verified(tables / "formal_joint_resource_caps.json", DUAL_CAP_SHA)
    )
    rows, roster, artifacts = exact.content.score_checkpoints(batch, vault)
    if exact.content.report(rows, roster) != frozen_content:
        raise ValueError("The original technical and coverage scores changed")
    captions = exact.caption_states(batch, frozen_captions)
    baseline = exact.join(rows, roster, artifacts, captions)
    replayed = {
        (r["task"], r["arm"], r["phase"]): verdict(
            r, captions[r["task"], r["arm"], r["phase"]]["visibility"], 80
        )
        for r in rows
    }
    rebuilt = {key: {**row, "joint": replayed[key]} for key, row in baseline.items()}
    if (
        exact.decision_digest(artifacts, rebuilt)
        != frozen_joint["private_seat_decisions_sha256"]
    ):
        raise ValueError(
            "Threshold 80 did not reproduce signed per-seat joint decisions"
        )

    matched = set(reference_matches(batch, vault, roster, frozen_reference))
    groups = {
        "all_assigned": list(roster),
        "original_sources": [
            t for t, r in roster.items() if r["included_in_217_sensitivity"]
        ],
        "all_reference_values_available_at_same_paths": [
            t for t in roster if t in matched
        ],
        "remaining_reference_cases": [t for t in roster if t not in matched],
    }
    times = tradeoff.signed_times(batch, artifacts)
    resources = {}
    for key, row in times.items():
        known, missing = tradeoff.cost.usage(row["calls"])
        resources[key] = row["elapsed_ms"], known["total_tokens"], missing
    result = {
        group: {
            "tasks": len(tasks),
            "families": len({roster[t]["family"] for t in tasks}),
            "thresholds": {},
        }
        for group, tasks in groups.items()
    }
    for threshold in THRESHOLDS:
        decisions = {phase: {} for phase in PHASES}
        for row in rows:
            task, arm, phase = row["task"], row["arm"], row["phase"]
            decisions[phase][task, arm] = verdict(
                row, captions[task, arm, phase]["visibility"], threshold
            )
        limited = {
            key: caps.state(grade, *resources[key], *FINAL_CAP)
            for key, grade in decisions[tradeoff.FINAL].items()
        }
        for group, tasks in groups.items():
            result[group]["thresholds"][str(threshold)] = {
                **{phase: totals(tasks, states) for phase, states in decisions.items()},
                "final_with_time_and_token_caps": totals(tasks, limited),
            }
    (cap_anchor,) = [
        row
        for row in dual["grid"]
        if (row["seconds"], row["total_tokens"]) == FINAL_CAP
    ]
    at_eighty = result["all_assigned"]["thresholds"]["80"][
        "final_with_time_and_token_caps"
    ]["arms"]
    if any(
        (row["pass"], row["pass"] + row["missing"])
        != (cap_anchor["confirmed"][arm], cap_anchor["possible"][arm])
        for arm, row in at_eighty.items()
    ):
        raise ValueError("Threshold 80 did not reproduce the dual-cap result")
    return {
        "scope": "Retrospective sensitivity on the frozen six-arm report cohort. The joint proxy keeps technical, nonempty sourced numeric fidelity and native emitted-button checks fixed while varying measured reference-value coverage. This is not independent must-show or complete delivery.",
        "cohort_definition": "Reference availability uses only the registered input and chosen original reference at identical paths. No arm output enters subgroup selection.",
        "missingness": "A known technical, coverage, numeric-source or caption failure is decisive. Unmeasurable reference coverage, unresolved captions and empty numeric content remain unresolved unless another component fails. Net differences are finite-cohort bounds, not confidence intervals.",
        "finite_final_caps": {"seconds": FINAL_CAP[0], "total_tokens": FINAL_CAP[1]},
        "coverage_threshold_percent": THRESHOLDS,
        "cohorts": result,
        "source_sha256": {
            "joint_quality": tradeoff.EXACT_SHA,
            "reference_cost": REFERENCE_SHA,
            "joint_resource_caps": DUAL_CAP_SHA,
            **tradeoff.native.SOURCE,
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "vault", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    batch, vault, out = (path.resolve() for path in (args.batch, args.vault, args.out))
    if out.parent.parent != vault or out.is_relative_to(batch):
        parser.error("Use a separate output subdirectory in custody")
    result = analyze(batch, vault)
    save_once(out, result)
    print(
        json.dumps(
            {
                "thresholds": THRESHOLDS,
                "groups": {k: v["tasks"] for k, v in result["cohorts"].items()},
            }
        )
    )


if __name__ == "__main__":
    main()
