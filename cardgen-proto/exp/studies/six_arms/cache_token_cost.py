"""Reconcile formal six-arm token receipts and price the measured usage at supplied rates."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import cost_frontier
from six_arms.fixed_content_repeats import FORMAL_PLAN
from six_arms.technical_yield import ARMS, read_lines

TABLES = Path(__file__).resolve().parents[4] / "paper/out/tables"
PARENT = TABLES / "six_arm_cost_frontier.json"
OUTPUT = TABLES / "six_arm_cache_token_cost.json"
QUOTE = TABLES / "six_arm_tariff_estimate.json"
CACHE = ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
METER = (*CACHE, *cost_frontier.TOKEN_FIELDS)
COUNTS = (
    "assigned",
    "request_intents",
    "metered_requests",
    "unknown_usage_calls",
    *METER,
)
FROZEN_SEATS = "8a14e60a953e8b7e445df7985c7512ceefff94f0fcc404cc62bf6a6c51f83e72"
RECEIPT_SET = "6ac38ee22332d8cfc854a4712248103c0eb577317dfffff54db92ef79817f94b"
FIELDS = (*CACHE, "completion_tokens")
WINDOW_FIELDS = ("metered_requests", "unknown_usage_calls", *FIELDS)
FLASH = "deepseek-flash"
WINDOWS = ("peak", "off_peak", "cross_boundary")
# One nanodollar per token equals USD 0.001 per million tokens.
RATES = {"peak": (6, 300, 1200), "off_peak": (3, 150, 600)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parent_digest(parent):
    raw = json.dumps(parent, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def check_identities(row):
    require(
        all(type(row[k]) is int and row[k] >= 0 for k in METER), "Invalid token count"
    )
    require(
        sum(row[k] for k in CACHE) == row["prompt_tokens"],
        "Cache and prompt totals differ",
    )
    require(
        row["prompt_tokens"] + row["completion_tokens"] == row["total_tokens"],
        "Token totals differ",
    )


def measured(calls):
    standard, missing = cost_frontier.usage(calls)
    counts = Counter(standard)
    counts.update(
        request_intents=len(calls),
        metered_requests=len(calls) - missing,
        unknown_usage_calls=missing,
    )
    for call in calls:
        t = call["tokens"]
        if t["total_tokens"] is None:
            require(
                all(t[k] is None for k in CACHE),
                "Partial cache metering on an unmetered request",
            )
        else:
            check_identities(t)
            counts.update({k: t[k] for k in CACHE})
    return counts


def verify_receipts(batch, ledger, *, observe=None):
    """Every local intent must join once to the original sealed provider receipt, including transport failures."""
    seen = set()
    provider_ids = set()
    for path in (batch / "live").glob("*/L*/calls/*/call.json"):
        seal = json.loads(path.with_name("seal.json").read_bytes())
        body = path.read_bytes()
        require(
            hashlib.sha256(body).hexdigest() == seal["receipt_sha256"],
            "Receipt hash mismatch",
        )
        # The frozen technical ledger stores SHA-256 digests of both request IDs.
        local = hashlib.sha256(seal["local_request_id"].encode()).hexdigest()
        require(
            local in ledger and local not in seen,
            "Unmatched or duplicated local intent",
        )
        seen.add(local)
        arm, call = ledger[local]
        receipt = json.loads(body)
        require(
            (
                arm,
                call["phase"],
                call["state"],
                call["attempts"],
                call["http_status"],
                call["provider"],
            )
            == (
                path.parents[2].name,
                receipt["stage"],
                seal["state"],
                receipt["physical_attempts"],
                receipt["http_status"],
                hashlib.sha256(receipt["request_id"].encode()).hexdigest()
                if receipt["request_id"]
                else None,
            ),
            "Provider/ledger linkage mismatch",
        )
        if receipt["request_id"] is not None:
            require(
                receipt["request_id"] not in provider_ids,
                "Repeated provider request ID",
            )
            provider_ids.add(receipt["request_id"])
        usage = receipt["usage"] or {}
        require(
            all(usage.get(k) == call["tokens"][k] for k in METER),
            "Receipt/ledger metering differs",
        )
        if usage:
            require(
                receipt["request_id"] is not None and receipt["http_status"] == 200,
                "Unidentified metered response",
            )
            require(
                usage["prompt_tokens_details"]["cached_tokens"] == usage[CACHE[0]],
                "Alias for cache hits differs",
            )
        if observe is not None:
            observe(arm, call, receipt, seal["receipt_sha256"])
    require(seen == set(ledger), "Missing original receipt")
    return len(provider_ids)


def recount(batch, parent, *, observe=None):
    require(
        parent["source_sha256"]["seats"] == FROZEN_SEATS, "Wrong source six-arm table"
    )
    rows = read_lines(batch / cost_frontier.TECH_LEDGER, FROZEN_SEATS)
    tasks = {arm: set() for arm in ARMS}
    counters = {arm: Counter() for arm in ARMS}
    ledger = {}
    for row in rows:
        a, t = row["arm"], row["task_id"]
        require(a in tasks and t not in tasks[a], "Duplicated seat or invalid arm")
        tasks[a].add(t)
        counters[a].update(measured(row["calls"]))
        counters[a]["assigned"] += 1
        for call in row["calls"]:
            require(call["local"] not in ledger, "Repeated local intent")
            ledger[call["local"]] = (a, call)
    require(
        all(len(ts) == 219 and ts == tasks[ARMS[0]] for ts in tasks.values()),
        "Incomplete formal grid",
    )
    unique_provider_ids = verify_receipts(batch, ledger, observe=observe)
    by_arm = {a: {k: c[k] for k in COUNTS} for a, c in counters.items()}
    result = {
        "scope": "Original formal 219 tasks x six arms; every request intent, including failed seats. Separate supplementary runs are outside this ledger.",
        "metering": "Each metered receipt satisfies cache-hit + cache-miss = input and input + output = total. The provider's cached_tokens field is a second representation of cache-hit input and is counted once. All receipt bytes and local request joins were checked; unmetered calls retain unknown usage.",
        "pricing": "No invoice or historical rates are asserted. A supplied-rate simulation prices only known cache-hit input, cache-miss input and output, per million tokens.",
        "source_sha256": {
            "formal_seats": FROZEN_SEATS,
            "cost_frontier_canonical_json": parent_digest(parent),
        },
        "arms": by_arm,
        "all": {k: sum(a[k] for a in by_arm.values()) for k in COUNTS},
        "unique_provider_request_ids": unique_provider_ids,
    }
    verify_public(result, parent)
    return result


def verify_public(report, parent):
    require(
        report["source_sha256"]
        == {
            "formal_seats": parent["source_sha256"]["seats"],
            "cost_frontier_canonical_json": parent_digest(parent),
        },
        "Wrong parent table",
    )
    require(set(report["arms"]) == set(ARMS), "Incomplete six-arm table")
    for arm, row in report["arms"].items():
        check_identities(row)
        original = parent["all_assigned"][arm]
        require(
            all(
                row[k] == original[k]
                for k in (
                    "assigned",
                    "request_intents",
                    "unknown_usage_calls",
                    *cost_frontier.TOKEN_FIELDS,
                )
            ),
            "Existing cost table totals differ",
        )
        require(
            row["request_intents"]
            == row["metered_requests"] + row["unknown_usage_calls"],
            "Unbalanced coverage",
        )
    totals = report["all"]
    require(
        all(totals[k] == sum(a[k] for a in report["arms"].values()) for k in COUNTS),
        "Invalid combined totals",
    )
    check_identities(totals)
    require(
        totals["metered_requests"] == report["unique_provider_request_ids"],
        "Request-ID coverage differs",
    )


def estimate(report, rates, unit):
    require(
        unit.strip()
        and all(r.is_finite() and r >= 0 for r in rates)
        and len(rates) == 3,
        "Supply a unit and three finite nonnegative rates",
    )
    fields = (*CACHE, "completion_tokens")

    def cost(row):
        amount = sum(row[k] * r for k, r in zip(fields, rates, strict=True)) / Decimal(
            1_000_000
        )
        return {
            "known_usage_estimate": format(amount, "f"),
            "unpriced_request_intents": row["unknown_usage_calls"],
        }

    return {
        "basis": "User-specified simulation for reported usage only; actual billing unavailable.",
        "currency_or_unit": unit,
        "rates_per_million": {f: str(r) for f, r in zip(fields, rates, strict=True)},
        "all": cost(report["all"]),
        "arms": {a: cost(r) for a, r in report["arms"].items()},
    }


def request_window(started_utc, http_ms):
    """Classify the closed UTC timing interval on the verified workday only."""
    start = datetime.fromisoformat(started_utc)
    require(
        start.utcoffset() == timedelta(0) and start.date().isoformat() == "2026-11-27",
        "Timestamp outside the verified UTC workday",
    )
    require(type(http_ms) in (int, float), "Invalid HTTP duration")
    micros = Decimal(str(http_ms)) * 1000
    require(
        micros.is_finite() and micros >= 0 and micros == int(micros),
        "Invalid or imprecise HTTP duration",
    )
    end = start + timedelta(microseconds=int(micros))
    require(end.date() == start.date(), "Duration extends beyond the verified workday")
    edges = [
        start.replace(hour=h, minute=0, second=0, microsecond=0) for h in (1, 4, 6, 10)
    ]
    if any(start < edge <= end for edge in edges):
        return "cross_boundary", end
    return ("peak" if 1 <= start.hour < 4 or 6 <= start.hour < 10 else "off_peak"), end


def tariff_facts(metering):
    return {
        "scope": "Fixed public Flash list-price estimate for measured original formal token usage, in USD. Private invoiced charges and usage for missing provider responses are unknown.",
        "price_source": "https://api-docs.deepseek.com/quick_start/pricing/",
        "calendar_source": "https://www.beijing.gov.cn/cs/gncs/zcwj/202603/t20260327_4568275.html",
        "rate_card_checked_on": "2026-11-30",
        "utc_rule": "2026-11-27 is a Friday outside the Chinese public holidays. Peak UTC intervals are [01:00,04:00) and [06:00,10:00). A metered request whose closed started_utc to started_utc + http_ms interval touches both price bands is quoted at both whole-request rates as bounds.",
        "rates_nanodollars_per_token": {
            w: dict(zip(FIELDS, r, strict=True)) for w, r in RATES.items()
        },
        "usd_per_nanodollar": "0.000000001",
        "frozen_model": FLASH,
        "source_sha256": {
            "formal_plan": FORMAL_PLAN,
            "formal_seats": FROZEN_SEATS,
            "sealed_receipt_digests_canonical_json": RECEIPT_SET,
            "cache_metering_canonical_json": parent_digest(metering),
        },
    }


def price_windows(windows):
    costs = Counter()
    for window, row in windows.items():
        amounts = [
            sum(row[f] * r for f, r in zip(FIELDS, rate, strict=True))
            for band, rate in RATES.items()
            if band == window or window == "cross_boundary"
        ]
        costs.update(lower_nanodollars=min(amounts), upper_nanodollars=max(amounts))
    return dict(costs)


def tally_window(counts, tokens):
    if tokens is None:
        counts["unknown_usage_calls"] += 1
        return
    require(
        set(tokens) == set(FIELDS)
        and all(type(x) is int and x >= 0 for x in tokens.values()),
        "Invalid detail tokens",
    )
    counts.update(tokens)
    counts["metered_requests"] += 1


def make_quote(metering, windows, crossings, span):
    fields = WINDOW_FIELDS
    require(
        set(windows) == set(ARMS)
        and all(set(wins) == set(WINDOWS) for wins in windows.values()),
        "Incomplete arm or time-window table",
    )
    all_windows = {
        w: {k: sum(windows[a][w][k] for a in ARMS) for k in fields} for w in WINDOWS
    }
    for arm in ARMS:
        for w in WINDOWS:
            row = windows[arm][w]
            require(
                set(row) == set(fields)
                and all(type(n) is int and n >= 0 for n in row.values()),
                "Invalid window metering",
            )
            require(
                row["metered_requests"] or not any(row[k] for k in FIELDS),
                "Tokens without metering",
            )
        require(
            all(
                sum(windows[arm][w][k] for w in WINDOWS) == metering["arms"][arm][k]
                for k in fields
            ),
            "Window totals differ from published arm metering",
        )
    details = {a: Counter() for a in ARMS}
    for row in crossings:
        w, end = request_window(row["started_utc"], row["http_ms"])
        require(
            w == "cross_boundary" and end.isoformat() == row["latest_utc"],
            "Invalid boundary detail",
        )
        tally_window(details[row["arm"]], row["usage"])
    for a in ARMS:
        require(
            all(details[a][k] == windows[a]["cross_boundary"][k] for k in fields),
            "Boundary details differ from aggregate",
        )
    start, end = map(datetime.fromisoformat, span)
    require(
        start <= end
        and all(
            x.date().isoformat() == "2026-11-27" and x.utcoffset() == timedelta(0)
            for x in (start, end)
        ),
        "Invalid batch UTC clock range",
    )
    require(
        all(
            start
            <= datetime.fromisoformat(x["started_utc"])
            <= datetime.fromisoformat(x["latest_utc"])
            <= end
            for x in crossings
        ),
        "Boundary receipt outside batch",
    )
    return {
        **tariff_facts(metering),
        "batch_utc_span": span,
        "model_coverage": {
            "requested_frozen_model": metering["all"]["request_intents"],
            "returned_frozen_model": metering["all"]["metered_requests"],
            "missing_provider_model": metering["all"]["unknown_usage_calls"],
        },
        "arm_windows": windows,
        "all_windows": all_windows,
        "boundary_receipts": crossings,
        "known_usage_estimates": {
            "arms": {a: price_windows(windows[a]) for a in ARMS},
            "all": price_windows(all_windows),
        },
    }


def replay_quote(batch, parent, metering):
    plan = (batch / "live/plan.json").read_bytes()
    require(
        hashlib.sha256(plan).hexdigest() == FORMAL_PLAN
        and json.loads(plan)["parameters"]["model"] == FLASH,
        "Wrong formal model plan",
    )
    windows = {
        a: {w: Counter(dict.fromkeys(WINDOW_FIELDS, 0)) for w in WINDOWS} for a in ARMS
    }
    hashes, starts, ends, crossings = [], [], [], []

    def collect(arm, call, receipt, seal_sha):
        usage = receipt["usage"]
        require(
            receipt["requested_model"] == FLASH
            and receipt["returned_model"] == (FLASH if usage else None),
            "Unexpected provider or requested model",
        )
        require(
            receipt["http_ms"] == call["http_ms"],
            "Receipt duration differs from frozen ledger",
        )
        start = receipt["started_utc"]
        w, end = request_window(start, receipt["http_ms"])
        starts.append(datetime.fromisoformat(start))
        ends.append(end)
        hashes.append(seal_sha)
        tokens = {k: usage[k] for k in FIELDS} if usage else None
        tally_window(windows[arm][w], tokens)
        if w == "cross_boundary":
            crossings.append(
                {
                    "arm": arm,
                    "started_utc": start,
                    "latest_utc": end.isoformat(),
                    "http_ms": receipt["http_ms"],
                    "usage": tokens,
                }
            )

    require(
        recount(batch, parent, observe=collect) == metering,
        "Replayed metering differs from published data",
    )
    require(parent_digest(sorted(hashes)) == RECEIPT_SET, "Changed formal receipt set")
    return make_quote(
        metering,
        windows,
        sorted(crossings, key=lambda r: (r["started_utc"], r["arm"])),
        [min(starts).isoformat(), max(ends).isoformat()],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser(
        "check", help="Check the public aggregate against the original published totals"
    )
    sub.add_parser("tariff-check", help="Reprice the published window totals offline")
    tariff = sub.add_parser(
        "tariff-replay",
        help="Rebuild the fixed public tariff quote from original receipt bytes",
    )
    tariff.add_argument("formal_batch", type=Path)
    tariff.add_argument("--new-output", type=Path)
    rebuild = sub.add_parser(
        "replay", help="Verify the sealed seats and original service receipts"
    )
    rebuild.add_argument("formal_batch", type=Path)
    rebuild.add_argument(
        "--new-output",
        type=Path,
        help="Write a new file; default compares to the public table",
    )
    sim = sub.add_parser(
        "estimate",
        help="Price metered requests with explicit hypothetical rates per million tokens",
    )
    sim.add_argument(
        "--rates",
        type=Decimal,
        nargs=3,
        required=True,
        metavar=("CACHE_HIT", "CACHE_MISS", "OUTPUT"),
    )
    sim.add_argument("--unit", required=True, help="Currency or other scenario unit")
    args = parser.parse_args()
    parent = json.loads(PARENT.read_bytes())
    if args.mode.startswith("tariff-"):
        metering = json.loads(OUTPUT.read_bytes())
        verify_public(metering, parent)
        if args.mode == "tariff-replay":
            result = replay_quote(args.formal_batch, parent, metering)
            if args.new_output:
                with args.new_output.open("x", encoding="utf-8", newline="\n") as f:
                    f.write(
                        json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2)
                        + "\n"
                    )
                return
        else:
            saved = json.loads(QUOTE.read_bytes())
            result = make_quote(
                metering,
                saved["arm_windows"],
                saved["boundary_receipts"],
                saved["batch_utc_span"],
            )
        require(
            result == json.loads(QUOTE.read_bytes()),
            "Published fixed-tariff estimate differs",
        )
        print("Formal fixed-tariff estimate reconciled.")
        return
    if args.mode == "replay":
        result = recount(args.formal_batch, parent)
        if args.new_output:
            with args.new_output.open("x", encoding="utf-8", newline="\n") as f:
                f.write(
                    json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
                    + "\n"
                )
            return
        require(
            result == json.loads(OUTPUT.read_bytes()),
            "Cache usage differs from published aggregate",
        )
    else:
        result = json.loads(OUTPUT.read_bytes())
        verify_public(result, parent)
        if args.mode == "estimate":
            print(
                json.dumps(
                    estimate(result, args.rates, args.unit),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
    print("Formal cache usage reconciled.")


if __name__ == "__main__":
    main()
