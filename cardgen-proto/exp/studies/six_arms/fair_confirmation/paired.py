"""Aggregate assigned seats, preserving explicit missing evidence and paired bounds."""

from collections import Counter
from itertools import pairwise

from ..formal_stage_timing import distribution
from ..public_layout_distributions import group_interval
from .runner import ARMS

CHECKPOINTS = ("first_technical", "final_technical", "first_delivery", "final_delivery")


def flag(value):
    if value is True:
        return "pass"
    if value is False:
        return "fail"
    if value is None:
        return "unknown"
    raise ValueError("An endpoint must be true, false, or unverified")


def compare(rows, roster, endpoint, left, right, *, estimate_interval):
    """Estimate right minus left; unknown cases remain in the full denominator."""
    pairs = Counter()
    groups = {}
    lower = upper = 0
    timing = []
    for case, assignment in roster.items():
        a = rows.get((case, left), {})
        b = rows.get((case, right), {})
        x, y = a.get(endpoint), b.get(endpoint)
        pairs[(flag(x), flag(y))] += 1
        lower += int(y is True) - int(x is not False)
        upper += int(y is not False) - int(x is True)
        if x is not None and y is not None:
            group = groups.setdefault(assignment["group"], [0, 0])
            group[0] += 1
            group[1] += int(y) - int(x)
        lm, rm = a.get("generation_ms"), b.get("generation_ms")
        timing.append(rm - lm if lm is not None and rm is not None else None)
    pattern_counts = Counter(tuple(group) for group in groups.values())
    patterns = [(size, net, count) for (size, net), count in pattern_counts.items()]
    complete = sum(size for size, _ in groups.values())
    return {
        "right_minus_left": [lower, upper],
        "right_minus_left_pp": [
            round(100 * edge / len(roster), 3) for edge in (lower, upper)
        ],
        "assigned": len(roster),
        "fully_determined": complete,
        "joint_status": {
            f"{x}/{y}": pairs[(x, y)]
            for x in ("pass", "fail", "unknown")
            for y in ("pass", "fail", "unknown")
        },
        "fully_determined_group_count": len(groups),
        "fully_determined_group_ci_pp": group_interval(patterns)
        if estimate_interval and len(groups) > 1
        else None,
        "generation_ms_right_minus_left": distribution(timing, signed=True),
    }


def summarize(roster, outcomes, *, estimate_interval=True):
    """Consume private assignments and per-seat receipts, returning only aggregates."""
    if not roster:
        raise ValueError("A paired roster is required")
    rows = {}
    provider_receipts = set()
    for case, row in outcomes:
        arm = row["arm"]
        key = (case, arm)
        if case not in roster or arm not in ARMS or key in rows:
            raise ValueError("Unregistered or duplicate seat")
        if row["source_sha256"] != roster[case]["source_sha256"]:
            raise ValueError("Seat source differs from the paired assignment")
        for stage in row["stages"]:
            if "provider_receipt" in stage:
                receipt = (stage["model"], stage["provider_receipt"])
                if receipt in provider_receipts:
                    raise ValueError("A provider receipt was counted twice")
                provider_receipts.add(receipt)
        rows[key] = row
    results = {}
    for arm in ARMS:
        assigned = [rows.get((case, arm), {}) for case in roster]
        ledger = [stage for row in assigned for stage in row.get("stages", [])]
        results[arm] = {
            "assigned": len(assigned),
            "status": dict(
                Counter(row.get("status", "unexecuted") for row in assigned)
            ),
            "generation_ms": distribution(row.get("generation_ms") for row in assigned),
            "common_exit_ms": distribution(
                row.get("common_exit_ms") for row in assigned
            ),
            "technical_and_delivery": {
                end: dict(Counter(flag(row.get(end)) for row in assigned))
                for end in CHECKPOINTS
            },
            "model_intents": sum(stage["model_intents"] for stage in ledger),
            "provider_receipts": sum("provider_receipt" in stage for stage in ledger),
            "accounted_input_tokens": sum(
                stage.get("input_tokens", 0) for stage in ledger
            ),
            "accounted_output_tokens": sum(
                stage.get("output_tokens", 0) for stage in ledger
            ),
        }
    return {
        "assigned_cases": len(roster),
        "assigned_groups": len({item["group"] for item in roster.values()}),
        "arms": results,
        "adjacent": {
            f"{left}/{right}": {
                end: compare(
                    rows, roster, end, left, right, estimate_interval=estimate_interval
                )
                for end in CHECKPOINTS
            }
            for left, right in pairwise(ARMS)
        },
    }
