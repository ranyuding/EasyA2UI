"""Rebuild the public two-format comparison from sealed T08 seats, offline."""

import argparse
import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from math import isfinite
from pathlib import Path
from statistics import median

from fixed_layout.paired_analysis import analyze

from . import t08_formal_runner as runner
from .cache_token_cost import FIELDS, RATES, WINDOWS, check_identities, price_windows
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import save_once
from .paired_delivery_bounds import ROSTER
from .t08_paired_format import ARMS, TOKEN_FIELDS
from .technical_yield import DECISION, read_lines

LIVE = "official_http"
METRICS = ("http_ms", "live_execution_ms", *TOKEN_FIELDS)
PRICE_DAY = date(2026, 12, 1)


def clock_value(value):
    return (
        value
        if type(value) in (int, float) and isfinite(value) and value >= 0
        else None
    )


def tariff_window(started_utc, http_ms):
    # The calendar and price card were verified for the UTC date of this run.
    if not isinstance(started_utc, str) or clock_value(http_ms) is None:
        return None
    try:
        start = datetime.fromisoformat(started_utc)
    except ValueError:
        return None
    micros = Decimal(str(http_ms)) * 1000
    if (
        start.utcoffset() != timedelta(0)
        or start.date() != PRICE_DAY
        or micros != int(micros)
    ):
        return None
    try:
        end = start + timedelta(microseconds=int(micros))
    except OverflowError:
        return None
    if end.date() != PRICE_DAY:
        return None
    edges = [datetime(2026, 12, 1, hour, tzinfo=UTC) for hour in (1, 4, 6, 10)]
    if any(start < edge <= end for edge in edges):
        return "cross_boundary"
    return "peak" if 1 <= start.hour < 4 or 6 <= start.hour < 10 else "off_peak"


def observation(row):
    if row is None:
        return {
            "decision": "missing",
            "reason": "unexecuted",
            "metrics": {},
            "window": None,
        }
    if not row["provider_completed"]:
        return {
            "decision": "missing",
            "reason": "provider_receipt_unavailable",
            "metrics": {},
            "window": None,
        }
    receipt = row["ledger"]["receipt"]
    usage = receipt.get("usage")
    metrics = {
        "http_ms": clock_value(receipt.get("http_ms")),
        "live_execution_ms": clock_value(row.get("live_execution_ms")),
    }
    if isinstance(usage, dict) and all(
        type(usage.get(key)) is int for key in TOKEN_FIELDS
    ):
        check_identities(usage)
        metrics.update({key: usage[key] for key in TOKEN_FIELDS})
    if row["arm"] == "controlled_text" and row["format"]["format_decoded"] is False:
        status = "controlled_format_rejected"
        decision = "fail"
    else:
        status = row["evaluation"]["status"]
        decision = DECISION.get(status, "missing")
    return {
        "decision": decision,
        "reason": status,
        "metrics": metrics,
        "window": tariff_window(receipt.get("started_utc"), metrics["http_ms"]),
    }


def paired_metrics(observations):
    results = {}
    for key in METRICS:
        values = [
            (a["metrics"].get(key), b["metrics"].get(key)) for a, b in observations
        ]
        paired = [(a, b) for a, b in values if a is not None and b is not None]
        deltas = [b - a for a, b in paired]
        results[key] = {
            "paired": len(deltas),
            "median_controlled_minus_direct": round(median(deltas), 4)
            if deltas
            else None,
            "controlled_lower": sum(delta < 0 for delta in deltas),
            "equal": sum(delta == 0 for delta in deltas),
            "controlled_higher": sum(delta > 0 for delta in deltas),
        }
    return results


def list_price(observations):
    windows = {name: Counter() for name in WINDOWS}
    unmetered, unknown_window = 0, 0
    for row in observations:
        metrics, window = row["metrics"], row["window"]
        if "total_tokens" not in metrics:
            unmetered += 1
            continue
        if window is None:
            unknown_window += 1
            continue
        windows[window].update({key: metrics[key] for key in FIELDS})
        windows[window]["priced_requests"] += 1
    priced = sum(row["priced_requests"] for row in windows.values())
    return {
        "priced_requests": priced,
        "unmetered_or_unexecuted": unmetered,
        "metered_without_classified_clock": unknown_window,
        "windows": {name: dict(row) for name, row in windows.items()},
        "estimate_priced_requests_only": price_windows(windows) if priced else None,
    }


def cohort(pairs, found, families):
    observations, decisions = [], []
    for task in pairs:
        a, b = (found[task, arm] for arm in ARMS)
        observations.append((a, b))
        decisions.append(
            {
                "task_id": task,
                "A": a["decision"],
                "B": b["decision"],
                "missing_reason": "/".join(
                    x["reason"] for x in (a, b) if x["decision"] == "missing"
                ),
            }
        )
    stats = analyze(
        [{"task_id": task, "family_id": families[task]} for task in pairs], decisions
    )
    stats["only_direct_pass"] = stats.pop("only_A_model_pass")
    stats["only_controlled_text_pass"] = stats.pop("only_B_program_pass")
    stats["all_assigned_difference_bounds_controlled_minus_direct"] = stats.pop(
        "all_assigned_difference_bounds_B_minus_A"
    )
    del (
        stats["pre_admission_counts"],
        stats["descriptive_difference_on_pre_admitted_pairs"],
    )
    arm_counts = {}
    for arm, current in zip(ARMS, zip(*observations, strict=True), strict=True):
        counts = Counter(row["decision"] for row in current)
        arm_counts[arm] = {
            "counts": {key: counts[key] for key in ("pass", "fail", "missing")},
            "accepted_count_range": [
                counts["pass"],
                counts["pass"] + counts["missing"],
            ],
            "technical_status_counts": dict(
                sorted(Counter(row["reason"] for row in current).items())
            ),
            "list_price": list_price(current),
        }
    return {
        "families": len({families[task] for task in pairs}),
        "technical": stats,
        "arms": arm_counts,
        "paired_measured_differences": paired_metrics(observations),
    }


def summarize(pairs, rows, families):
    registered = {pair["task"]: pair for pair in pairs}
    check(
        len(registered) == len(pairs)
        and registered.keys() == families.keys()
        and all(families.values()),
        "Missing or unmatched frozen task families",
    )
    rows_by_seat = {(row["task"], row["arm"]): row for row in rows}
    seats = {(task, arm) for task in registered for arm in ARMS}
    check(
        len(rows_by_seat) == len(rows) and rows_by_seat.keys() <= seats,
        "Duplicate or unregistered T08 seat",
    )
    found = {key: observation(rows_by_seat.get(key)) for key in seats}
    strata = {}
    for pair in pairs:
        size, order = pair["size"], pair["arms"][0]
        for key in (size, f"{order}_first", f"{size}/{order}_first"):
            strata.setdefault(key, []).append(pair["task"])
    return {
        "scope": "Registered response-format rerun on the previously used formal cohort. Technical output only.",
        "decision_order": list(ARMS),
        "metric_difference": "Controlled text minus direct among seats with verified measurements for that metric in both arms.",
        "latency_scope": "Provider HTTP time and live executor time are distinct clocks. Neither includes native rendering.",
        "tariff": {
            "model": "deepseek-flash",
            "list_price_source": "https://api-docs.deepseek.com/quick_start/pricing/",
            "holiday_source": "https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm",
            "verified_utc_date": PRICE_DAY.isoformat(),
            "estimated_nanodollars_per_token": {
                w: dict(zip(FIELDS, rates, strict=True)) for w, rates in RATES.items()
            },
            "scope": "List-priced measured usage only. Boundary requests contribute both whole-request price limits. Actual billing is unavailable.",
        },
        "all_assigned": cohort(list(registered), found, families),
        "strata": {
            name: cohort(ids, found, families) for name, ids in sorted(strata.items())
        },
    }


def read_completed_run(run, prep, manifest, tasks, binding):
    check(
        run.resolve() == run and (run / "summary.public.json").is_file(),
        "Expected the sealed terminal T08 run in custody",
    )
    with prep.transport.seat_lock(run):
        execution = json.loads((run / "execution.private.json").read_bytes())
        check(execution == {**binding, "origin": LIVE}, "Unexpected execution binding")
        summary_bytes = (run / "summary.public.json").read_bytes()
        summary = json.loads(summary_bytes)
        rows, folders, gap = [], set(), False
        local_ids, provider_ids = set(), set()
        for pair in manifest["pairs"]:
            task, size = pair["task"], pair["size"]
            for arm in pair["arms"]:
                folder = run / "seats" / task / arm
                folders.add(folder)
                check(folder.resolve() == folder, "Archive seat escaped custody")
                if not folder.exists():
                    gap = True
                    continue
                check(not gap, "Found seat after an execution gap or provider stop")
                identity = {
                    **binding,
                    "task": task,
                    "size": size,
                    "arm": arm,
                    "origin": LIVE,
                }
                row = runner.read_seat(
                    prep, folder, identity, tasks[task][2][arm], LIVE
                )
                check(
                    row["evaluation"]["source_canonical_sha256"]
                    == manifest["cases"][task]["source_canonical_sha256"],
                    "Seat changed frozen input",
                )
                ledger = row["ledger"]
                local, remote = (
                    ledger["local_request_id"],
                    ledger["receipt"].get("request_id"),
                )
                check(
                    local not in local_ids
                    and (not remote or remote not in provider_ids),
                    "Duplicated transport identity",
                )
                local_ids.add(local)
                if remote:
                    provider_ids.add(remote)
                rows.append(row)
                gap = not row["provider_completed"]
        check(set((run / "seats").glob("*/*")) <= folders, "Unregistered archived seat")
        check(
            summary == {**binding, **runner.summarize(manifest["pairs"], rows, LIVE)},
            "Sealed terminal summary disagrees with reverified seats",
        )
    return rows, digest(summary_bytes), summary


def replay(vault, batch, schedule_sha):
    prep, manifest, tasks, binding = runner.load(vault, batch, schedule_sha)
    roster = read_lines(batch / "analysis/roster.jsonl", ROSTER)
    families = {r["task_id"]: r["family"] for r in roster}
    check(len(families) == len(roster), "Duplicate frozen family roster task")
    rows, summary_sha, terminal = read_completed_run(
        vault / runner.OUTPUT, prep, manifest, tasks, binding
    )
    return {
        **summarize(manifest["pairs"], rows, families),
        "execution_state": terminal["status"],
        "provider_intents": terminal["provider_intents"],
        "known_physical_attempts": terminal["known_physical_attempts"],
        "provider_stop": terminal["provider_stop"],
        "source_sha256": {
            "schedule": schedule_sha,
            "execution": digest(canonical(binding)),
            "family_roster": ROSTER,
            "terminal_summary": summary_sha,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--schedule-sha", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = replay(args.vault.resolve(), args.batch.resolve(), args.schedule_sha)
    if args.out:
        save_once(args.out, result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
