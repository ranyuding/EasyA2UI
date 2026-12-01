"""Reprice the sealed same-batch DEV10 prompt pairs using public Flash list prices."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

from ..cache_token_cost import FIELDS, RATES, check_identities
from ..portable_layout_engine import load_engine
from . import dev_native_prompt_report as study
from .resource_costs import PRICE_CARD

PINS = {
    "plan_pin": "76182e18e829199456c19f65e613cb31ed231117edadf30ceca8d43984d645b8",
    "initial_pin": "4994923ae41ef517cfc93069fd41eb3a803bc95b136989ad109b7dd997c95092",
    "suffix_pin": "85d1bb47ea3753537b2c86c6bd8027bfaf95dc78caa14eac5314929260f87b42",
}
TABLE = (
    Path(__file__).resolve().parents[5]
    / "paper/out/tables/dev10_native_prompt_cost.json"
)


def cost(tokens, rates):
    return sum(tokens[k] * rate for k, rate in zip(FIELDS, rates, strict=True))


def metered_tokens(receipt):
    usage = receipt["usage"]
    check_identities(usage)
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached is not None and (type(cached) is not int or cached != usage[FIELDS[0]]):
        raise ValueError("Provider cache alias disagrees with metering")
    started = datetime.fromisoformat(receipt["started_utc"]).astimezone(UTC)
    ended = started + timedelta(milliseconds=receipt["http_ms"])
    if started.date() != ended.date() or started.hour < 10 or ended < started:
        raise ValueError("A receipt may cross the pinned study's off-peak window")
    return {k: usage[k] for k in FIELDS}


def paired_report(pairs):
    l, r = Counter(), Counter()
    rates = RATES["off_peak"]
    diffs = []
    for left, right in pairs:
        l.update(left)
        r.update(right)
        diffs.append(cost(right, rates) - cost(left, rates))
    delta = {key: r[key] - l[key] for key in FIELDS}
    prompt = delta[FIELDS[0]] + delta[FIELDS[1]]
    out = delta[FIELDS[2]]
    return {
        "complete_pairs": len(pairs),
        "control_tokens": dict(l),
        "native_tokens": dict(r),
        "native_minus_control_tokens": delta,
        "control_nanodollars": cost(l, rates),
        "native_nanodollars": cost(r, rates),
        "native_minus_control_nanodollars": sum(diffs),
        "paired_median_delta_nanodollars": median(diffs),
        "paired_higher_equal_lower": [
            sum(d > 0 for d in diffs),
            diffs.count(0),
            sum(d < 0 for d in diffs),
        ],
        "delta_if_common_cache_hit_rate": {
            "all_miss_nanodollars": prompt * rates[1] + out * rates[2],
            "all_hit_nanodollars": prompt * rates[0] + out * rates[2],
        },
    }


def build(archive, baseline, run):
    groups = defaultdict(list)
    known = Counter()

    def observe(target, results):
        received = [
            metered_tokens(row["receipt"]) if row.get("state") == "completed" else None
            for row in results
        ]
        for tokens in received:
            if tokens is not None:
                known.update(tokens)
        if all(tokens is not None for tokens in received):
            for group in (
                "all",
                target["kind"],
                target["arm"],
                "_then_".join(target["order"]),
            ):
                groups[group].append(received)

    report = study.report(
        load_engine(native_alignment=True),
        archive,
        baseline,
        run,
        observe_pair=observe,
        **PINS,
    )
    observed = report["totals"]
    if (
        observed["official_responses"] != 35
        or observed["terminal_receipts"] != 36
        or len(groups["all"]) != 17
    ):
        raise ValueError("Observed coverage differs from the sealed DEV10 run")
    return {
        "scope": "Exposed DEV10 matched native-prompt diagnostics. Recorded model usage priced at the checked public off-peak rate. All metered calls were outside peak windows. The 401 has no meter. This is a tariff estimate, not a provider invoice.",
        "cache_sensitivity": "Equal-cache endpoints use the same hypothetical cache hit fraction for both prompts while retaining observed total input and output. The endpoints span every common hit fraction from zero to one. This isolates the billing effect of observed cache allocation without changing model decisions.",
        "price_card": PRICE_CARD,
        "source_sha256": PINS,
        "all_observed_count": observed["terminal_receipts"],
        "all_metered_count": observed["official_responses"],
        "all_recorded_tokens": dict(known),
        "all_recorded_usage_nanodollars": cost(known, RATES["off_peak"]),
        "matched": {key: paired_report(pairs) for key, pairs in sorted(groups.items())},
        "replay_model_requests": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "baseline", "run"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = build(
        *(
            getattr(args, name).resolve(strict=True)
            for name in ("archive", "baseline", "run")
        )
    )
    if args.check:
        if result != json.loads(TABLE.read_bytes()):
            raise SystemExit(
                "Published DEV10 cost estimates differ from sealed receipts"
            )
        print("Verified DEV10 cost estimates against sealed official receipts.")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
