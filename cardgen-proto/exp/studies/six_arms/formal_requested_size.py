"""Stratify sealed formal outcomes by the size registered before generation."""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median

from . import formal_joint_coverage_sensitivity as coverage
from . import formal_joint_delivery_tradeoff as tradeoff
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .web_geometry_inputs import FORMAL_PLAN, VIEWPORTS, load_inputs


def pair_contrasts(groups, endpoint):
    """Subtract the small-card paired difference from the wide-card difference."""
    small, wide = groups["2x2"], groups["2x4"]
    out = {}
    for pair, s in small[endpoint]["paired"].items():
        w = wide[endpoint]["paired"][pair]
        sl, su = s["missingness_bounds_tasks"]
        wl, wu = w["missingness_bounds_tasks"]
        ns, nw = small["tasks"], wide["tasks"]
        out[pair] = {
            "observed_wide_minus_small_pp": 100
            * (
                w["confirmed_pass_difference"] / nw
                - s["confirmed_pass_difference"] / ns
            ),
            "latent_wide_minus_small_pp_bounds": [
                100 * (wl / nw - su / ns),
                100 * (wu / nw - sl / ns),
            ],
        }
    return out


def analyze(batch, vault):
    exact = tradeoff.exact
    frozen = json.loads(
        verified(exact.TABLES / "formal_content_button_exact.json", tradeoff.EXACT_SHA)
    )
    published_cost = json.loads(
        verified(exact.TABLES / "six_arm_cost_frontier.json", tradeoff.COST_SHA)
    )
    roster, artifacts, joint, _ = exact.joined_decisions(batch, vault)
    if (
        exact.decision_digest(artifacts, joint)
        != frozen["private_seat_decisions_sha256"]
    ):
        raise ValueError("The sealed joint decisions changed")
    times = tradeoff.signed_times(batch, artifacts)
    tradeoff.cost_panel(roster, joint, times, published_cost)

    sizes = {}
    for seat in load_inputs(batch):
        key = seat.task, seat.arm, seat.checkpoint
        if (
            seat.size != sizes.setdefault(seat.task, seat.size)
            or seat.family != roster[seat.task]["family"]
            or seat.artifact_sha256 != artifacts[key]
        ):
            raise ValueError("The registered request size or seat identity changed")
    if sizes.keys() != roster.keys() or set(sizes.values()) != set(VIEWPORTS):
        raise ValueError("The size strata must partition the entire formal roster")

    technical = {
        key: tradeoff.cost.DECISION[row["status"]] for key, row in times.items()
    }
    first = {
        key[:2]: row["joint"] for key, row in joint.items() if key[2] == "raw_first"
    }
    final = {
        key[:2]: row["joint"] for key, row in joint.items() if key[2] == tradeoff.FINAL
    }
    groups = {}
    for size in VIEWPORTS:
        tasks = [t for t in roster if sizes[t] == size]
        resources = {}
        joint_components = {}
        for arm in tradeoff.ARMS:
            rows = [times[t, arm] for t in tasks]
            total = tradeoff.cost.totals(rows)
            accepted = [
                joint[t, arm, tradeoff.FINAL]
                for t in tasks
                if technical[t, arm] == "pass"
            ]
            components = Counter(
                f"{row['content']}/{row['visibility']}" for row in accepted
            )
            joint_components[arm] = dict(sorted(components.items()))
            resources[arm] = {
                "executor_median_ms": round(median(r["elapsed_ms"] for r in rows), 6),
                **{
                    field: total[field]
                    for field in (
                        "request_intents",
                        "known_physical_attempts",
                        "unknown_attempt_intents",
                        "total_tokens",
                        "unknown_usage_calls",
                    )
                },
            }
        groups[size] = {
            "tasks": len(tasks),
            "families": len({roster[t]["family"] for t in tasks}),
            "terminal_technical": coverage.totals(tasks, technical),
            "initial_joint": coverage.totals(tasks, first),
            "terminal_joint": coverage.totals(tasks, final),
            "technical_passes_by_content_status_and_button_visibility": joint_components,
            "resources": resources,
            "paired_executor_median_ms_saved": {
                f"{later}_vs_{earlier}": round(
                    median(
                        times[t, earlier]["elapsed_ms"] - times[t, later]["elapsed_ms"]
                        for t in tasks
                    ),
                    6,
                )
                for earlier, later in (("L4", "L5"), ("L5", "L6"))
            },
        }
    return {
        "scope": "Post-hoc subgroup analysis of the 219 original formal tasks. Size is the frozen request canvas, irrespective of emitted layout or whether a card was produced.",
        "joint_endpoint": frozen["scope"],
        "component_matrix": "Among terminal technical passes, content refers to known reference coverage and numeric sourcing. The second label is emitted native button visibility.",
        "interpretation": "Paired differences are obtained passes over all assigned tasks in each size. Bounds vary the unobserved outcomes, not sampling uncertainty. Times include early exits and known token totals include failed seats.",
        "groups": groups,
        "size_contrast_pp": {
            name: pair_contrasts(groups, name)
            for name in ("terminal_technical", "initial_joint", "terminal_joint")
        },
        "source_sha256": {
            "plan": FORMAL_PLAN,
            "joint": tradeoff.EXACT_SHA,
            "resources": tradeoff.COST_SHA,
            **tradeoff.native.SOURCE,
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("batch", "vault", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    batch, vault, out = (path.resolve() for path in (args.batch, args.vault, args.out))
    if out.parent.parent != vault or out.is_relative_to(batch):
        parser.error("Use a separate output subdirectory in custody")
    save_once(out, analyze(batch, vault))
