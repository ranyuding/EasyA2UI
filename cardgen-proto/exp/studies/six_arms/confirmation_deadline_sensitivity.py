"""Same-case bounds on verified delivery by fixed executor observation times."""

from collections import Counter
from itertools import combinations
from math import isfinite

ARMS = tuple(f"L{i}" for i in range(1, 7))
CUTOFFS_MS = (3000, 4000, 5000, 6000, 7000, 8000, 10000)
STATES = ("pass", "fail", "unknown")


def deadline_state(delivery, elapsed_ms, cutoff_ms):
    if delivery == "fail" or elapsed_ms is not None and elapsed_ms > cutoff_ms:
        return "fail"
    if delivery == "pass" and elapsed_ms is not None:
        return "pass"
    return "unknown"


def paired_bounds(left, right):
    lower = upper = 0
    for a, b in zip(left, right, strict=True):
        lower += (b == "pass") - (a != "fail")
        upper += (b != "fail") - (a == "pass")
    return [lower, upper]


def summarize(roster, observed):
    """Take verified seats keyed by (case, arm), with (delivery state, terminal ms)."""
    cases = tuple(sorted(roster))
    keys = {(case, arm) for case in cases for arm in ARMS}
    if not cases or len(set(cases)) != len(cases) or not observed.keys() <= keys:
        raise ValueError("Missing roster, duplicate assignments, or foreign seat")
    for delivery, elapsed_ms in observed.values():
        if (
            delivery not in STATES
            or elapsed_ms is not None
            and (
                type(elapsed_ms) not in (int, float)
                or not isfinite(elapsed_ms)
                or elapsed_ms < 0
            )
        ):
            raise ValueError("Invalid adjudication or continuous terminal clock")
    seats = {
        arm: [observed.get((case, arm), ("unknown", None)) for case in cases]
        for arm in ARMS
    }
    curve = []
    for cutoff in CUTOFFS_MS:
        columns = {
            arm: [deadline_state(status, wall, cutoff) for status, wall in seats[arm]]
            for arm in ARMS
        }
        counts = {arm: Counter(values) for arm, values in columns.items()}
        curve.append(
            {
                "cutoff_ms": cutoff,
                "arms": {
                    arm: {
                        "pass": counts[arm]["pass"],
                        "fail": counts[arm]["fail"],
                        "unknown": counts[arm]["unknown"],
                        "additional_late_excluded": sum(
                            s != "fail" and t is not None and t > cutoff
                            for s, t in seats[arm]
                        ),
                        "pending_with_continuous_on_time_clock": sum(
                            s == "unknown" and t is not None and t <= cutoff
                            for s, t in seats[arm]
                        ),
                        "pending_without_continuous_clock": sum(
                            s != "fail" and t is None for s, t in seats[arm]
                        ),
                    }
                    for arm in ARMS
                },
                "right_minus_left_counts": {
                    f"{right}-{left}": paired_bounds(columns[left], columns[right])
                    for left, right in combinations(ARMS, 2)
                },
            }
        )
    return {
        "schema": "six-arm-assigned-deadline-sensitivity-v1",
        "assigned_cases": len(cases),
        "scope": "Time ends when the executor completes, including any executed common repair. Delivery quality is independently assessed afterward. No assumed cancellation, device time, or replacement of the uncapped primary endpoint.",
        "bounds": "Sharp binary completion ranges on the assigned cases. Missing delivery or time remains unknown unless the other evidence already excludes success. These are not sampling intervals or a focus decision.",
        "curve": curve,
    }
