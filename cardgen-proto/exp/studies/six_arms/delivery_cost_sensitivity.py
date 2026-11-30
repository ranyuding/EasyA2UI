"""Cost per complete delivery identifiable from published final-seat counts."""

import argparse
import hashlib
import json
from fractions import Fraction
from pathlib import Path

TABLES = Path(__file__).resolve().parents[4] / "paper/out/tables"
ARMS = tuple(f"L{i}" for i in range(1, 7))


def conditional_costs(resources, decisions):
    if set(resources) != set(decisions) or set(decisions) != set(ARMS):
        raise ValueError("Cost and endpoint counts must cover the same six arms")
    out = {}
    for arm in ARMS:
        totals, counts = resources[arm], decisions[arm]
        if (
            set(counts) != {"pass", "fail", "unknown"}
            or any(type(n) is not int or n < 0 for n in counts.values())
            or sum(counts.values()) != totals["assigned"]
        ):
            raise ValueError("Mismatched delivery denominator")
        upper = counts["pass"] + counts["unknown"]
        out[arm] = {
            "possible_deliveries": [counts["pass"], upper],
            "known_tokens": totals["total_tokens"],
            "unmetered_calls": totals["unknown_usage_calls"],
            "executor_seconds": totals["executor_seconds"],
            "minimum_tokens_if_any_delivery": totals["total_tokens"] / upper
            if upper
            else None,
            "minimum_seconds_if_any_delivery": totals["executor_seconds"] / upper
            if upper
            else None,
        }
    return out


def break_even(l5, l6):
    """If L6 reaches this count, even the maximum possible L5 yield cannot beat its cost."""
    result = {}
    for field in ("known_tokens", "executor_seconds"):
        # L5 spending may be underestimated. The L6 numerator must be complete.
        if field == "known_tokens" and l6["unmetered_calls"]:
            continue
        a, b = (Fraction(str(row[field])) for row in (l5, l6))
        if (
            min(a, b) <= 0
            or min(l5["possible_deliveries"][1], l6["possible_deliveries"][1]) == 0
        ):
            continue
        # Strict inequality: an exact integer at the crossing is a tie.
        needed = int(b * l5["possible_deliveries"][1] // a) + 1
        result[field] = {
            "L5_to_L6_delivery_ratio_must_exceed_for_L5_to_cost_less": float(a / b),
            "L6_deliveries_sufficient_for_strictly_lower_cost": needed,
            "within_remaining_L6_upper_bound": needed <= l6["possible_deliveries"][1],
        }
    return result


def analyze(tables):
    def read(name):
        return json.loads((tables / name).read_bytes())

    costs = read("six_arm_cost_frontier.json")
    entries = read("formal_additional_entry_evidence.json")
    prior = (tables / "formal_delivery_evidence_union.json").read_bytes()
    if hashlib.sha256(prior).hexdigest() != entries["prior_aggregate_sha256"]:
        raise ValueError("Additional entry decisions refer to another cohort")
    resources = costs["all_assigned"]
    if not all(r["assigned"] == 219 for r in resources.values()):
        raise ValueError("Expected the full formal cost ledger")
    row = entries["cohorts"]["219/after_common_repair"]["direct"]
    arms = conditional_costs(resources, row["arms"])
    return {
        "scope": "219 assigned attempts per arm, after repair. Post-hoc direct entry and explicit-value evidence. Positive-delivery costs only. All executor time and all reported usage, including failed attempts, are counted. Missing token usage has unknown cost.",
        "arms": arms,
        "conditional_L5_L6": break_even(arms["L5"], arms["L6"]),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--tables", type=Path, default=TABLES)
    print(json.dumps(analyze(cli.parse_args().tables), indent=2, allow_nan=False))
