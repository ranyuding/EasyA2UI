"""Prospective paired comparisons on an already verified confirmation plan."""

import math
import random
from collections import Counter, defaultdict
from itertools import combinations
from statistics import mean

from ..confirmation_deadline_sensitivity import summarize as deadline_sensitivity
from ..formal_stage_timing import distribution
from .paired import flag
from .runner import ARMS

PRIMARY = ("L4", "L5")
BOOTSTRAP_REPLICATES = 10_000
BOOTSTRAP_SEED = 20261201
FAMILYWISE_ALPHA = 0.05
PAIRS = tuple(combinations(ARMS, 2))
SUPPLEMENTARY_INTERVALS = 2 * len(PAIRS)
EARLY_TERMINALS = {"stage_rejected", "contract_rejected", "contract_unknown"}
UNAVAILABLE_TIMINGS = {"transport_unconfirmed", "execution_interrupted", "unexecuted"}


def _terminal_ms(row):
    """Compute observed terminal time only for a continuous execution."""
    if (
        row.get("timing_status") != "continuous"
        or row.get("status") in UNAVAILABLE_TIMINGS
    ):
        return None
    generation = row.get("generation_ms")
    exit_ms = row.get("common_exit_ms")
    for value in (generation, exit_ms):
        if value is not None and (
            type(value) not in (float, int) or not math.isfinite(value) or value < 0
        ):
            raise ValueError("Elapsed time must be finite and nonnegative")
    if generation is None:
        return None
    if exit_ms is not None:
        return generation + exit_ms
    if (
        row.get("failed_stage")
        and row.get("status") in EARLY_TERMINALS
        and "exit" not in row
    ):
        return generation
    return None


def _index(plan, outcomes):
    roster = plan["roster"]
    if plan.get("schema") != "six-arm-confirmation-private-plan-v1" or (
        plan.get("purpose") not in ("confirmation", "rehearsal")
    ):
        raise ValueError("A confirmation or rehearsal plan is required")
    if not roster or any(
        not isinstance(assigned.get("group"), str) or not assigned["group"].strip()
        for assigned in roster.values()
    ):
        raise ValueError("Every assigned case must belong to a registered group")
    observed = {}
    for case, row in outcomes:
        arm = row["arm"]
        key = (case, arm)
        if case not in roster or arm not in ARMS or key in observed:
            raise ValueError("Duplicate or unregistered comparison seat")
        if row["source_sha256"] != roster[case]["source_sha256"]:
            raise ValueError("Comparison seat source differs from its assignment")
        observed[key] = flag(row.get("final_delivery")), _terminal_ms(row)
    return roster, observed


def _draws(groups, *, complete_timing):
    if len(groups) < 2:
        return None
    rng = random.Random(BOOTSTRAP_SEED)
    scores = list(groups.values())
    lower, upper, timing = [], [], []
    for _ in range(BOOTSTRAP_REPLICATES):
        denominator = lo = hi = 0
        duration = 0.0
        for n, group_lo, group_hi, group_ms in rng.choices(scores, k=len(scores)):
            denominator += n
            lo += group_lo
            hi += group_hi
            duration += group_ms
        lower.append(100 * lo / denominator)
        upper.append(100 * hi / denominator)
        if complete_timing:
            timing.append(duration / denominator)
    return sorted(lower), sorted(upper), sorted(timing)


def _outer_interval(lower, upper, alpha):
    if not lower:
        return None
    low = math.floor((len(lower) - 1) * alpha / 2)
    high = math.ceil((len(upper) - 1) * (1 - alpha / 2))
    return [lower[low], upper[high]]


def _constant_group_ratio(groups, column):
    example = next(iter(groups.values()))
    target = example[column] / example[0]
    return all(
        math.isclose(group[column] / group[0], target, rel_tol=1e-12, abs_tol=1e-12)
        for group in groups.values()
    )


def _precision(empirical, known_reason):
    if known_reason is not None:
        return known_reason
    if empirical[0] == empirical[1]:
        return "coincident_empirical_percentiles"
    return "estimated"


def _pair(roster, observed, left, right):
    groups = defaultdict(lambda: [0, 0, 0, 0.0])
    timing = []
    joint = Counter()
    unknown = "unknown", None
    for case in sorted(roster):
        left_delivery, left_ms = observed.get((case, left), unknown)
        right_delivery, right_ms = observed.get((case, right), unknown)
        joint[left_delivery, right_delivery] += 1
        group = groups[roster[case]["group"]]
        group[0] += 1
        group[1] += (right_delivery == "pass") - (left_delivery != "fail")
        group[2] += (right_delivery != "fail") - (left_delivery == "pass")
        if left_ms is not None and right_ms is not None:
            delta_ms = right_ms - left_ms
            group[3] += delta_ms
            timing.append(delta_ms)
    complete_timing = len(timing) == len(roster)
    estimates = _draws(groups, complete_timing=complete_timing)
    alpha = FAMILYWISE_ALPHA / SUPPLEMENTARY_INTERVALS
    lower_pp = 100 * sum(g[1] for g in groups.values()) / len(roster)
    upper_pp = 100 * sum(g[2] for g in groups.values()) / len(roster)
    quality_bounds = [lower_pp, upper_pp]
    terminal_mean = mean(timing) if timing else None
    quality_reason = timing_reason = None
    if len(groups) < 2:
        quality_reason = timing_reason = "single_observed_group"
    else:
        if _constant_group_ratio(groups, 1) or _constant_group_ratio(groups, 2):
            quality_reason = (
                "constant_observed_group_effect"
                if lower_pp == upper_pp
                else "constant_observed_group_bound"
            )
        if complete_timing and _constant_group_ratio(groups, 3):
            timing_reason = "constant_observed_group_effect"
    if not complete_timing:
        timing_reason = "incomplete_observed_pair_clocks"

    if estimates is None:
        quality_empirical = quality_bounds
        timing_empirical = [terminal_mean, terminal_mean] if complete_timing else None
    else:
        lower, upper, times = estimates
        quality_empirical = _outer_interval(lower, upper, alpha)
        timing_empirical = _outer_interval(times, times, alpha)
    quality_precision = _precision(quality_empirical, quality_reason)
    timing_precision = _precision(timing_empirical, timing_reason)
    delivery = {
        "paired_observed": sum(n for pair, n in joint.items() if "unknown" not in pair),
        "joint_status": {
            f"{x}/{y}": joint[x, y]
            for x in ("pass", "fail", "unknown")
            for y in ("pass", "fail", "unknown")
        },
        "full_assigned_bounds_pp": quality_bounds,
        "empirical_outer_percentiles_pp": quality_empirical,
        "simultaneous_outer_interval_pp": (
            quality_empirical if quality_precision == "estimated" else None
        ),
        "precision_status": quality_precision,
    }
    terminal = {
        "paired_observed": len(timing),
        "observed_pair_mean_delta_ms": terminal_mean,
        "observed_pair_delta_ms": distribution(
            [*timing, *([None] * (len(roster) - len(timing)))], signed=True
        ),
        "empirical_percentiles_ms": timing_empirical,
        "simultaneous_interval_ms": (
            timing_empirical if timing_precision == "estimated" else None
        ),
        "precision_status": timing_precision,
    }
    primary = None
    if (left, right) == PRIMARY:
        primary_empirical = (
            _outer_interval(lower, upper, FAMILYWISE_ALPHA)
            if estimates is not None
            else quality_bounds
        )
        primary_precision = _precision(primary_empirical, quality_reason)
        primary = {
            "endpoint": "final_delivery",
            "paired_observed": delivery["paired_observed"],
            "full_assigned_bounds_pp": quality_bounds,
            "cluster_bootstrap_outer_empirical_percentiles_pp": primary_empirical,
            "cluster_bootstrap_outer_ci95_pp": (
                primary_empirical if primary_precision == "estimated" else None
            ),
            "precision_status": primary_precision,
        }
    return delivery, terminal, primary


def _dominance(delivery, terminal, assigned, left, right):
    quality = delivery["simultaneous_outer_interval_pp"]
    time = terminal["simultaneous_interval_ms"]
    if (
        not quality
        or not time
        or delivery["paired_observed"] != assigned
        or terminal["paired_observed"] != assigned
    ):
        return None
    if quality[0] >= 0 >= time[1] and (quality[0] > 0 or time[1] < 0):
        return {"preferred": right, "dominated": left}
    if quality[1] <= 0 <= time[0] and (quality[1] < 0 or time[0] > 0):
        return {"preferred": left, "dominated": right}
    return None


def analyze(plan, outcomes):
    """Compare complete delivery and terminal wall clocks by assigned case.

    The caller must verify the plan release and adjudication evidence first.
    Only registered confirmation input may yield a focus decision. Rehearsal
    permits metric verification without the decision.
    """
    roster, observed = _index(plan, outcomes)
    is_confirmation = plan["purpose"] == "confirmation"
    comparisons = {}
    primary = None
    support = []
    for left, right in PAIRS:
        name = f"{right}-{left}"
        delivery, terminal, primary_details = _pair(roster, observed, left, right)
        if primary_details is not None:
            primary = {"contrast": name, **primary_details}
        comparisons[name] = {
            "final_delivery": delivery,
            "terminal_time": terminal,
        }
        if is_confirmation:
            decision = _dominance(delivery, terminal, len(roster), left, right)
            if decision is not None:
                support.append(decision)

    candidates = None
    unique = None
    state = (
        "confirmation_no_supported_dominance" if is_confirmation else "rehearsal_only"
    )
    if support:
        dominated = {decision["dominated"] for decision in support}
        candidates = [arm for arm in ARMS if arm not in dominated]
        state = "confirmation_partial_order"
        if len(candidates) == 1:
            state = "confirmation_unique_focus"
            unique = candidates[0]
    return {
        "schema": "six-arm-confirmation-comparisons-v1",
        "purpose": plan["purpose"],
        "assigned_cases": len(roster),
        "assigned_groups": len({item["group"] for item in roster.values()}),
        "primary": primary,
        "comparisons": comparisons,
        "secondary_executor_deadlines": deadline_sensitivity(roster, observed),
        "focus": {
            "state": state,
            "supported_dominance": support,
            "not_ruled_out": candidates,
            "unique_focus": unique,
        },
        "method": {
            "difference": "later arm minus earlier arm",
            "delivery_unit": "percentage points across all assigned cases",
            "terminal_unit": "paired mean generation plus executed exit time in milliseconds",
            "terminal_scope": "continuous execution only, excluding device rendering and review",
            "bootstrap_unit": "whole registered groups, weighted by sampled case count",
            "bootstrap_interval": (
                "Nominal percentile group bootstrap. With unadjudicated delivery, "
                "take the outer endpoints of the lower and upper bound distributions. "
                "Degenerate empirical percentiles provide no inferential confidence."
            ),
            "bootstrap_seed": BOOTSTRAP_SEED,
            "bootstrap_replicates": BOOTSTRAP_REPLICATES,
            "supplementary_familywise_alpha": FAMILYWISE_ALPHA,
            "supplementary_bonferroni_intervals": SUPPLEMENTARY_INTERVALS,
        },
    }
