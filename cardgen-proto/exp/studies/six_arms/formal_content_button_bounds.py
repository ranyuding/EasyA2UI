"""Combine the published content and button evidence without opening case rows."""

import argparse
import json
from pathlib import Path

from .packing_projection.dev8_capacity_bounds import save_once, verified

PINS = {
    "formal_arm_content_yield.json": "a17c377d8dceff1b588a8a0e493138ddd02bce15b229d05b5298f0a08d4d4beb",
    "six_arm_button_visibility.json": "2d2e90c2855bc5ca91e3df036c4a60dcfaffd79e40d350ffc3eb3ee660cba0d4",
    "six_arm_evidence_20261128.json": "156512424f5ecafc9695c28dcc3f9d267bb02d2705c62b61bdfbe8e5214657c4",
}


def intersection(a, b, technical):
    if not 0 <= min(a, b) <= max(a, b) <= technical:
        raise ValueError("Both confirmed sets must be subsets of technical passes")
    return [max(0, a + b - technical), min(a, b)]


def bounds(tables):
    content, button, formal = (
        json.loads(verified(tables / n, h)) for n, h in PINS.items()
    )
    technical = formal["formal_six_arm_technical_and_time"]
    common = {
        r["arm"]: r
        for row in technical["rows"]
        for r in (dict(zip(technical["columns"], row, strict=True)),)
    }
    content = content["cohorts"]["all_assigned"]["phases"]
    if (len(common), button["requests"], set(content)) != (
        6,
        219,
        set(button["by_checkpoint"]),
    ):
        raise ValueError("The public cohorts do not identify the same checkpoints")
    checkpoints = {}
    for phase, source in content.items():
        arms = {}
        for arm, counts in source["arms"].items():
            tech_key = "first_direct_accept" if phase == "raw_first" else "final_accept"
            a = counts["joint"]
            b = button["by_checkpoint"][phase][arm]
            n, t = counts["tasks"], counts["technical"].get("pass", 0)
            if (n, t) != (b["seats"], b["technical"]) or (n, t) != (
                common[arm]["assigned"],
                common[arm][tech_key],
            ):
                raise ValueError("The two checks disagree on the technical universe")
            visible_buttons = b["technical_clear"] + b["technical_no_button"]
            if (
                visible_buttons != b["lower"]
                or visible_buttons
                + b["technical_ellipsis"]
                + b["technical_unknown"]
                + b["technical_no_artifact"]
                != t
                or sum(a.values()) != n
                or counts["content_among_technical_passes"]["at_least_80"].get(
                    "all_sourced", 0
                )
                != a.get("pass", 0)
            ):
                raise ValueError("Published marginal counts cannot be reconciled")
            observed = intersection(a.get("pass", 0), visible_buttons, t)
            arms[arm] = {
                "technical_pass": t,
                "confirmed_technical_and_content": a.get("pass", 0),
                "confirmed_technical_and_button": visible_buttons,
                "confirmed_technical_and_button_with_no_emitted_button": b[
                    "technical_no_button"
                ],
                "joint_confirmed_marginal_bounds": observed,
                "joint_allowing_unassessed_outer_bounds": [
                    observed[0],
                    min(a.get("pass", 0) + a.get("missing", 0), b["upper"]),
                ],
            }
        if set(arms) != set(common):
            raise ValueError("Expected all six layout arms")
        contrasts = {}
        for right in ("L4", "L6"):
            contrasts[f"L5_minus_{right}"] = {}
            for metric in (
                "joint_confirmed_marginal_bounds",
                "joint_allowing_unassessed_outer_bounds",
            ):
                left_lo, left_hi = arms["L5"][metric]
                right_lo, right_hi = arms[right][metric]
                contrasts[f"L5_minus_{right}"][metric] = [
                    left_lo - right_hi,
                    left_hi - right_lo,
                ]
        checkpoints[phase] = {"arms": arms, "contrasts_in_tasks": contrasts}
    return {
        "scope": "Exploratory combination of published six-arm aggregates. A content-confirmed card has common technical acceptance, at least 80% reference-value coverage and at least one numeric token with all tokens sourced. The other check requires technical acceptance and no observed renderer-added ellipsis on any emitted native button, with an empty button set satisfying this check. Cohort 219 at each checkpoint.",
        "method": "Within the technical-pass universe T, with confirmed marginal sets of sizes A and B, the intersection ranges from max(0,A+B−T) to min(A,B). These are identification bounds from the published marginals, not confidence intervals. The outer bounds allow additional successes among unresolved evidence and are conservative. No case-level intersections are imputed.",
        "scope_limits": "The post-hoc conjunction does not assess independently required semantics, native body text, actual action destinations or overall delivery. Confirmed cases and unresolved cases are counted separately.",
        "checkpoints": checkpoints,
        "new_model_calls": 0,
        "new_device_runs": 0,
        "source_sha256": PINS,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    save_once(args.out, bounds(args.tables))
