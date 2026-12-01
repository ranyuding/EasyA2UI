"""List-price scenarios from sealed official receipts and independent delivery counts."""

import argparse
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from ..cache_token_cost import FIELDS, RATES
from ..content_choice.transport import MODEL
from . import formal_endpoint, formal_execute, runner
from .formal_cli import _manifest

PRICE_CARD = {
    "model": MODEL,
    "verified_on": "2026-12-01",
    "source": "https://api-docs.deepseek.com/quick_start/pricing/",
    "unit": "USD nanodollars per token",
    "rates": {
        band: dict(zip(FIELDS, rate, strict=True)) for band, rate in RATES.items()
    },
}


def count(value):
    return type(value) is int and value >= 0


def token_range(usage):
    """Return possible cache-hit counts and known prompt/output counts, or a reason."""
    if usage is None:
        return "missing_usage", None
    if not isinstance(usage, dict):
        return "inconsistent_usage", None
    prompt, output, total = (
        usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")
    )
    if any(not count(value) for value in (prompt, output, total) if value is not None):
        return "inconsistent_usage", None
    if None in (prompt, output, total):
        return "missing_usage", None
    if prompt + output != total:
        return "inconsistent_usage", None
    details = usage.get("prompt_tokens_details")
    if details is not None and not isinstance(details, dict):
        return "inconsistent_usage", None
    alias = (details or {}).get("cached_tokens")
    hit, miss = (usage.get(k) for k in FIELDS[:2])
    if any(
        not count(value) or value > prompt
        for value in (hit, miss, alias)
        if value is not None
    ):
        return "inconsistent_usage", None
    known_hits = {
        x
        for x in (hit, alias, prompt - miss if miss is not None else None)
        if x is not None
    }
    if len(known_hits) > 1:
        return "inconsistent_usage", None
    if known_hits:
        h = known_hits.pop()
        return "priced_exact_split", (h, h, prompt, output)
    return "priced_unknown_split", (0, prompt, prompt, output)


def inspect_records(records, origin):
    counts = Counter()
    amounts = {band: [0, 0] for band in RATES}
    unpriced = 0
    for row in records:
        counts["request_intents"] += 1
        receipt = row["receipt"]
        attempts = receipt.get("physical_attempts")
        if attempts is None:
            counts["unknown_physical_intents"] += 1
        elif count(attempts) and attempts <= 1:
            counts["confirmed_physical_attempts"] += attempts
        else:
            raise ValueError(
                "Physical attempts contradict the registered single-attempt policy"
            )
        code = receipt.get("http_status")
        if type(code) is int and 100 <= code <= 599:
            counts["http_responses"] += 1
        if origin != "official_http":
            continue
        if attempts == 0 and code is None and receipt.get("usage") is None:
            counts["confirmed_no_send"] += 1
            continue
        if not (
            row["origin"] == origin
            and attempts == 1
            and code == 200
            and receipt.get("request_id")
            and receipt.get("requested_model") == receipt.get("returned_model") == MODEL
        ):
            counts["unpriced_provider_evidence"] += 1
            unpriced += 1
            continue
        metering, measured = token_range(receipt.get("usage"))
        counts[metering] += 1
        if measured is None:
            unpriced += 1
            continue
        hit_lo, hit_hi, prompt, output = measured
        counts.update(
            prompt_tokens=prompt, completion_tokens=output, total_tokens=prompt + output
        )
        for band, (hit_rate, miss_rate, out_rate) in RATES.items():
            possible = [
                hit * hit_rate + (prompt - hit) * miss_rate + output * out_rate
                for hit in (hit_lo, hit_hi)
            ]
            amounts[band][0] += min(possible)
            amounts[band][1] += max(possible)
    counts["unpriced_intents"] = unpriced
    return counts, amounts


def unit_cost(amount, confirmed, possible):
    lower, upper = amount
    return [
        lower / possible if possible else None,
        upper / confirmed if upper is not None and confirmed else None,
    ]


def summarize(roster, records, origin, *, delivery=None):
    if origin not in {"official_http", "synthetic"}:
        raise ValueError("Unknown confirmation transport origin")
    if not roster or records.keys() != {
        (case, arm) for case in roster for arm in runner.ARMS
    }:
        raise ValueError("A priced report requires every sealed assigned seat")
    for key in ("local_request_id", "request_id"):
        values = [
            value
            for rows in records.values()
            for item in rows
            if (
                value := (item if key == "local_request_id" else item["receipt"]).get(
                    key
                )
            )
            is not None
        ]
        if len(values) != len(set(values)):
            raise ValueError("Repeated transport identity across assigned seats")
    by_arm, price = {}, {}
    for arm in runner.ARMS:
        counts = Counter()
        amounts = {band: [0, 0] for band in RATES}
        for case in roster:
            use, seat_amounts = inspect_records(records[case, arm], origin)
            counts.update(use)
            for band, (lower, upper) in seat_amounts.items():
                amounts[band][0] += lower
                amounts[band][1] += upper
        row = {
            "assigned_cases": len(roster),
            **dict.fromkeys(
                (
                    "request_intents",
                    "confirmed_physical_attempts",
                    "unknown_physical_intents",
                    "http_responses",
                    "unpriced_intents",
                ),
                0,
            ),
            **counts,
        }
        price[arm] = {
            band: [lower, None if counts["unpriced_intents"] else upper]
            for band, (lower, upper) in amounts.items()
        }
        if origin == "official_http":
            row["uniform_tariff_nanodollars"] = price[arm]
            if delivery is not None:
                confirmed, possible = delivery[arm]["final"]
                if not 0 <= confirmed <= possible <= len(roster):
                    raise ValueError(
                        "Delivery counts differ from the assigned denominator"
                    )
                row["delivery_count_bounds"] = [confirmed, possible]
                row["nanodollars_per_complete_delivery_if_any"] = {
                    band: unit_cost(interval, confirmed, possible)
                    for band, interval in price[arm].items()
                }
        by_arm[arm] = row

    comparisons = {}
    if origin == "official_http":
        for left, right in combinations(runner.ARMS, 2):
            comparisons[f"{right}-{left}"] = {}
            for band in RATES:
                lo_l, hi_l = price[left][band]
                lo_r, hi_r = price[right][band]
                comparisons[f"{right}-{left}"][band] = [
                    None if hi_l is None else lo_r - hi_l,
                    None if hi_r is None else hi_r - lo_l,
                ]
    return {
        "schema": "six-arm-confirmation-uniform-tariff-sensitivity-v1",
        "origin": origin,
        "scope": "All assigned seats of the same verified run, including failed generation. Uniform peak and off-peak list-price scenarios, excluding unrelated services and device expense. Absence of a finite upper bound preserves unpriced attempts. The scenarios do not reproduce invoiced charges or replace the primary endpoint.",
        "price_card": PRICE_CARD if origin == "official_http" else None,
        "by_arm": by_arm,
        "assigned_net_cost_right_minus_left_nanodollars": comparisons,
    }


def replay(
    run,
    plan_sha256,
    run_sha256,
    *,
    evidence_root=None,
    requirements=None,
    reviews=None,
    additional_reviews=(),
    captures=None,
):
    execution, rows = formal_execute.read_completed(
        run, plan_sha256, run_sha256=run_sha256
    )
    complete = formal_execute._read(run / "complete.json")
    plan = execution["plan"]
    if {"confirmation": "official_http", "rehearsal": "synthetic"}.get(
        plan["purpose"]
    ) != execution["transport_origin"]:
        raise ValueError("Unexpected transport origin for the sealed run")
    if runner.digest(complete) != run_sha256:
        raise ValueError("Completed run changed during cost replay")
    records = {}
    for (case, arm), observed, seal in zip(
        plan["queue"], rows, complete["seat_seals"], strict=True
    ):
        result, digest, ledger = formal_execute._recorded_seat(
            run / "seats" / case / arm, formal_execute._identity(execution, case, arm)
        )
        if observed != (case, result) or seal != digest:
            raise ValueError("Metering differs from the sealed execution")
        records[case, arm] = ledger["records"]
    scored = None
    if evidence_root is not None:
        scored = formal_endpoint.load_registered_adjudication(
            run,
            plan_sha256=plan_sha256,
            run_sha256=run_sha256,
            evidence_root=evidence_root,
            requirements=requirements,
            reviews=reviews,
            additional_reviews=additional_reviews,
            captures=captures,
            estimate_interval=False,
        )
    report = summarize(
        plan["roster"],
        records,
        execution["transport_origin"],
        delivery=scored["delivery_count_bounds"] if scored is not None else None,
    )
    return {
        **report,
        "plan_sha256": plan_sha256,
        "run_sha256": run_sha256,
        "adjudication_sha256": runner.digest(scored) if scored is not None else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--plan-sha", required=True)
    parser.add_argument("--run-sha", required=True)
    parser.add_argument("--evidence-root", type=Path)
    for name in ("requirements", "reviews", "captures"):
        parser.add_argument("--" + name, type=Path)
        parser.add_argument("--" + name + "-sha")
    parser.add_argument(
        "--review-ledger",
        nargs=2,
        action="append",
        default=[],
        metavar=("PATH", "SHA256"),
    )
    args = parser.parse_args()
    ledgers = {
        name: _manifest(args, name) for name in ("requirements", "reviews", "captures")
    }
    if args.evidence_root is None and (any(ledgers.values()) or args.review_ledger):
        parser.error("Review evidence requires an independent evidence root")
    result = replay(
        args.run.resolve(strict=True),
        args.plan_sha,
        args.run_sha,
        evidence_root=args.evidence_root,
        additional_reviews=args.review_ledger,
        **ledgers,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
