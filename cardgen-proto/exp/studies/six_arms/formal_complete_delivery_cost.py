"""Bound original unit cost by complete delivery and the separate four-check proxy."""

import argparse
import json
from fractions import Fraction
from itertools import pairwise

from .confirmation_deadline_sensitivity import CUTOFFS_MS
from .delivery_cost_sensitivity import ARMS, TABLES
from .packing_projection.dev8_capacity_bounds import verified

SOURCE_SHA = {
    "six_arm_cost_frontier": "b4cfbca1d68a6b1a35d4612a5944527bc923c808de3f23c5fedddc6b6e8de902",
    "six_arm_tariff_estimate": "4198d6e95e0953ce22d957510bd08b1a4915c84e442554c370e84190278b1190",
    "formal_date_readout": "19eeafecb016e5e696d2df293fe05b0ed2ddd14f446b59c7f4aeb3bff6fe5add",
    "confirmation_deadline_sensitivity": "d78844e6930230b2c5295bcc892956015386e560c08d5c8e8e0f3492a7f272a9",
    "formal_content_button_exact": "dd9d5ceb487a81cd779ccf2e03e28476b209a3af88383872b943ff2912c51cf3",
}
TABLE = TABLES / "formal_complete_delivery_cost.json"
END = "after_common_repair"
METRICS = (
    "provider_tokens",
    "executor_seconds",
    "physical_attempts",
    "model_tariff_nanodollars",
)


def strict_threshold(candidate_upper, competitor_lower, competitor_deliveries_max):
    """Smallest positive yield that strictly undercuts a competitor with positive yield."""
    if (
        candidate_upper is None
        or competitor_lower <= 0
        or competitor_deliveries_max <= 0
    ):
        return None
    ratio = (
        Fraction(str(candidate_upper))
        * competitor_deliveries_max
        / Fraction(str(competitor_lower))
    )
    return int(ratio // 1) + 1


def cost_per_delivery(cost_pair, deliveries):
    lower, upper = cost_pair
    confirmed, possible = deliveries
    if possible == 0:
        return None
    return [
        lower / possible,
        upper / confirmed if upper is not None and confirmed else None,
    ]


def resources(cost, tariff, deadlines):
    seats = cost["source_sha256"]["seats"]
    if (
        seats != tariff["source_sha256"]["formal_seats"]
        or seats != deadlines["timing_seats_sha256"]
    ):
        raise ValueError(
            "Pricing, resource usage and deadlines refer to different original seats"
        )
    by_arm = {}
    for arm in ARMS:
        row = cost["all_assigned"][arm]
        windows = tariff["arm_windows"][arm].values()
        result = tariff["known_usage_estimates"]["arms"][arm]
        metered = sum(part["metered_requests"] for part in windows)
        missing = sum(part["unknown_usage_calls"] for part in windows)
        prompt = sum(
            part["prompt_cache_hit_tokens"] + part["prompt_cache_miss_tokens"]
            for part in windows
        )
        completion = sum(part["completion_tokens"] for part in windows)
        if (
            row["assigned"] != 219
            or (row["prompt_tokens"], row["completion_tokens"]) != (prompt, completion)
            or row["total_tokens"] != prompt + completion
            or row["unknown_usage_calls"] != missing
            or row["request_intents"] != metered + missing
            or result["lower_nanodollars"] > result["upper_nanodollars"]
        ):
            raise ValueError("Inconsistent original pricing or metering denominator")
        by_arm[arm] = {
            "provider_tokens": [
                row["total_tokens"],
                row["total_tokens"] if not missing else None,
            ],
            "executor_seconds": [row["executor_seconds"]] * 2,
            "physical_attempts": [
                row["known_physical_attempts"],
                row["known_physical_attempts"]
                if not row["unknown_attempt_intents"]
                else None,
            ],
            "model_tariff_nanodollars": [
                result["lower_nanodollars"],
                result["upper_nanodollars"] if not missing else None,
            ],
        }
    return by_arm


def yields(rows, unknown_key="unknown"):
    if rows.keys() != set(ARMS):
        raise ValueError("Expected the original six arms")
    out = {}
    for arm in ARMS:
        keep = [rows[arm][key] for key in ("pass", "fail", unknown_key)]
        if any(type(n) is not int or n < 0 for n in keep) or sum(keep) != 219:
            raise ValueError("Expected the original 219 assignments per arm")
        out[arm] = [keep[0], keep[0] + keep[2]]
    return out


def compare(resources_by_arm, deliveries):
    unit = {
        arm: {
            name: cost_per_delivery(resources_by_arm[arm][name], deliveries[arm])
            for name in METRICS
        }
        for arm in ARMS
    }
    thresholds = {}
    for name in METRICS:
        others = [arm for arm in ARMS[:-1] if deliveries[arm][1] > 0]
        candidate = resources_by_arm["L6"][name][1]
        needed = {
            arm: strict_threshold(
                candidate, resources_by_arm[arm][name][0], deliveries[arm][1]
            )
            for arm in others
        }
        all_others = (
            max(needed.values())
            if needed and all(v is not None for v in needed.values())
            else None
        )
        thresholds[name] = {
            "versus_other_arms_with_possible_delivery": needed,
            "versus_all_others_with_possible_delivery": all_others,
            "all_others_threshold_within_L6_possible_range": all_others is not None
            and all_others <= deliveries["L6"][1],
            "all_others_threshold_already_confirmed": all_others is not None
            and all_others <= deliveries["L6"][0],
        }
    return {
        "confirmed_and_possible_deliveries": deliveries,
        "cost_per_delivery_bounds": unit,
        "L6_strictly_lower_cost_thresholds": thresholds,
    }


def build():
    source = {key: json_load(key, sha) for key, sha in SOURCE_SHA.items()}
    deadline = source["confirmation_deadline_sensitivity"]
    if (
        deadline["original_date_and_prior_direct_evidence_sha256"]
        != SOURCE_SHA["formal_date_readout"]
        or deadline["cohorts"]["219"]["assigned_cases"] != 219
    ):
        raise ValueError("Deadline evidence is outside the original endpoint cohort")
    meters = resources(
        source["six_arm_cost_frontier"], source["six_arm_tariff_estimate"], deadline
    )
    direct = yields(
        source["formal_date_readout"]["cohorts"][f"219/{END}"]["delivery"]["arms"]
    )
    cutoff_rows = deadline["cohorts"]["219"]["curve"]
    if tuple(row["cutoff_ms"] for row in cutoff_rows) != CUTOFFS_MS:
        raise ValueError("Unexpected registered deadline windows")
    capped = {str(row["cutoff_ms"]): yields(row["arms"]) for row in cutoff_rows}
    for arm in ARMS:
        limits = [bound[arm] for bound in list(capped.values()) + [direct]]
        if any(lo1 > lo2 or hi1 > hi2 for (lo1, hi1), (lo2, hi2) in pairwise(limits)):
            raise ValueError("A stricter cutoff increased possible complete delivery")
    proxy = source["formal_content_button_exact"]["cohorts"]["all_assigned"][
        "checkpoints"
    ][END]["arms"]
    return {
        "scope": "Retrospective original 219 assignments per arm, using all observed resource spending, including failed and late seats. Deadline filtering affects only which deliveries may count in the denominator, with no timed cancellation or end-user latency assumption. Zero deliveries leave cost per delivery undefined. A null cost upper indicates unbounded under these data. Historical model tariff estimates exclude unmetered usage, device costs and personnel, and are not actual invoices.",
        "source_sha256": SOURCE_SHA,
        "original_total_resources_lower_upper": meters,
        "complete_delivery_no_deadline": compare(meters, direct),
        "complete_delivery_by_executor_deadline_ms": {
            cutoff: compare(meters, bounds) for cutoff, bounds in capped.items()
        },
        "separate_four_item_proxy": compare(
            meters,
            yields({arm: row["states"] for arm, row in proxy.items()}, "missing"),
        ),
    }


def json_load(key, sha):
    return json.loads(verified(TABLES / (key + ".json"), sha))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    report = build()
    if args.emit_aggregate:
        print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    elif report != json.loads(TABLE.read_bytes()):
        raise SystemExit(
            "Published complete delivery cost bounds differ from frozen inputs"
        )
    else:
        print(
            "Verified complete-delivery cost thresholds and separate proxy cost bounds."
        )
