"""Descriptive elapsed time by delivery outcome, separate from the primary contrast."""

from collections import defaultdict
from itertools import combinations

from ..formal_stage_timing import distribution
from .formal_compare import EARLY_TERMINALS, _terminal_ms
from .paired import flag
from .runner import ARMS, STAGES


def summarize(roster, outcomes):
    rows = {(case, row["arm"]): row for case, row in outcomes}
    arms, successful = {}, {}
    for arm in ARMS:
        delivery = {status: [] for status in ("pass", "fail", "unknown")}
        early = defaultdict(list)
        for case in roster:
            row = rows.get((case, arm), {})
            verdict = flag(row.get("final_delivery"))
            ms = _terminal_ms(row)
            delivery[verdict].append(ms)
            if verdict == "pass":
                successful[case, arm] = ms
            if row.get("status") in EARLY_TERMINALS:
                stage = row.get("failed_stage")
                early[stage if stage in ("one_shot", *STAGES) else "unknown"].append(ms)
        arms[arm] = {
            "assigned": len(roster),
            "terminal_by_final_delivery": {
                status: distribution(values) for status, values in delivery.items()
            },
            "early_terminal_by_stage": {
                stage: distribution(values) for stage, values in sorted(early.items())
            },
        }

    matched = {}
    for left, right in combinations(ARMS, 2):
        differences = []
        for case in roster:
            if (case, left) in successful and (case, right) in successful:
                a, b = successful[case, left], successful[case, right]
                differences.append(b - a if a is not None and b is not None else None)
        matched[f"{right}-{left}"] = distribution(differences, signed=True)
    return {
        "scope": "Descriptive conditional elapsed time; passing cases may differ by arm.",
        "by_arm": arms,
        "paired_both_delivered_right_minus_left_ms": matched,
    }
