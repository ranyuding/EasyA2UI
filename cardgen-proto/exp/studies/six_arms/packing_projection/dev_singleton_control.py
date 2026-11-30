"""Replay choose-first with a direct choice only when the eligible menu has length one."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from six_arms.dev10_skeleton_policy import requested
from six_arms.fixed_content_repeats import check
from six_arms.packing_projection.dev_transfer import paircheck
from six_arms.packing_projection.dev_transfer_evidence import DOWNSTREAM, read
from six_arms.paired_delivery_bounds import verified

PILOT_ROWS = "5ceaafcddd1f18db21f754853c78fa1c715720773d4b6497c7dfc6b6707ad4d0"
TRANSFER_ROWS = "4df33b0459dd49758cbcb459597c5e64bed0a586ab367f84caed6fd57b696a07"
TABLE = (
    Path(__file__).resolve().parents[5] / "paper/out/tables/dev_singleton_control.json"
)


def verify_reply(
    folder, options, choice, *, message_hash, receipt_hash=None, raw_hash=None
):
    seal = read(folder / "seal.json")
    check(
        seal["state"] == "completed" and seal["messages_sha256"] == message_hash,
        "Wrong request",
    )
    if receipt_hash is not None:
        check(seal["receipt_sha256"] == receipt_hash, "Wrong receipt")
    if raw_hash is not None:
        check(seal["raw_sha256"] == raw_hash, "Wrong response")
    messages = json.loads(verified(folder / "messages.json", message_hash))
    offered = json.loads(messages[-1]["content"])["choices"]
    check([o["id"] for o in offered] == options, "Selector saw different options")
    receipt = json.loads(verified(folder / "call.json", seal["receipt_sha256"]))
    check(
        receipt["physical_attempts"] == 1 and receipt["http_status"] == 200,
        "Missing selector response",
    )
    # In these two frozen cohorts all completed raw selector replies were plain JSON.
    answer = json.loads(verified(folder / "response.txt", seal["raw_sha256"]))
    check(
        answer == {"id": choice} and choice in options,
        "Invalid or ungrounded recorded selection",
    )


def passing_cards(eligible, trials):
    check(
        set(eligible) == set(trials) and len(eligible) == len(trials),
        "Missing candidate trials",
    )
    cards = {}
    for name in eligible:
        results = trials[name]
        check(
            bool(results) and not any(t["passed"] for t in results[:-1]),
            "Invalid stop at first pass",
        )
        if results[-1]["passed"]:
            card = results[-1]["native_sha256"]
            check(
                isinstance(card, str) and len(card) == 64,
                "Missing successful candidate artifact",
            )
            cards[name] = card
    return cards


def pilot_cases(original, paired):
    rows = json.loads(verified(paired / "rows.private.json", PILOT_ROWS))
    for r in rows:
        eligible = [t["id"] for t in r["catalogue"]]
        cards = passing_cards(eligible, {t["id"]: t["trials"] for t in r["catalogue"]})
        for arm, prefix, offered in (
            ("L5b", "outputs", eligible),
            ("L5c", "commercial_only/outputs", list(cards)),
        ):
            s = r[arm]
            check(
                s["offered"] == offered
                and s["calls_needed"] == requested(arm, len(offered)),
                "Pilot routing differs",
            )
            if s["calls_needed"]:
                verify_reply(
                    original / prefix / r["task"] / arm / "calls/pick",
                    offered,
                    s["choice"],
                    message_hash=s["message_sha256"],
                    receipt_hash=s["reused_call_sha256"],
                )
            else:
                check(s["choice"] == next(iter(offered), None), "Bad automatic choice")
            card = cards.get(s["choice"])
            check(
                s["passed"] == (card is not None) and s["native_sha256"] == card,
                "Pilot output differs",
            )
            if card:
                verified(paired / "native" / (card + ".jsonl"), card)
        yield eligible, cards, r["L5b"]["choice"], r["L5c"]["choice"]


def transfer_cases(paired):
    ids = json.loads(verified(paired / "registration.json", DOWNSTREAM))["ids"]
    records = [(paired / task / "result.json").read_bytes() for task in ids]
    check(
        sha256(b"".join(sha256(r).digest() for r in records)).hexdigest()
        == TRANSFER_ROWS,
        "Transfer records differ",
    )
    for task, record in zip(ids, records, strict=True):
        r = json.loads(record)
        b, c = r["L5b"], r["L5c"]
        paircheck(b, c)
        eligible = b["eligible"]
        cards = passing_cards(eligible, c["checks"])
        for arm, s, offered in (("L5b", b, eligible), ("L5c", c, list(cards))):
            check(
                s["offered"] == offered
                and bool(s["call"]) == requested(arm, len(offered)),
                "Transfer routing differs",
            )
            if s["call"]:
                req = s["call"]["request_sha"]
                verify_reply(
                    paired / "requests" / req / "calls/pick",
                    offered,
                    s["selection"],
                    message_hash=req,
                    raw_hash=s["call"]["response_sha"],
                )
            else:
                check(
                    s["selection"] == next(iter(offered), None), "Bad automatic choice"
                )
            card = cards.get(s["selection"])
            check(
                s["pass"] == (card is not None) and s["artifact_sha"] == card,
                "Transfer output differs",
            )
            if card:
                verified(paired / task / (arm + ".jsonl"), card)
        yield eligible, cards, b["selection"], c["selection"]


def summarize(cases):
    totals = Counter()
    routes = Counter()
    for eligible, cards, historical_b, historical_c in cases:
        m, f = len(eligible), len(cards)
        control = eligible[0] if m == 1 else historical_b
        totals["eligible_singletons"] += m == 1
        totals["original_singleton_chose_offered_id"] += (
            m == 1 and historical_b == control
        )
        totals["assigned"] += 1
        totals["L5b_calls"] += m > 0
        totals["singleton_control_calls"] += m > 1
        totals["L5c_calls"] += f > 1
        totals["multiple_eligible_to_no_feasible"] += m > 1 and f == 0
        totals["multiple_eligible_to_one_feasible"] += m > 1 and f == 1
        totals["multiple_feasible_require_choice"] += f > 1
        totals["identical_control_vs_L5b_choices"] += control == historical_b
        b, alt, c = cards.get(historical_b), cards.get(control), cards.get(historical_c)
        totals["L5b_pass"] += b is not None
        totals["singleton_control_pass"] += alt is not None
        totals["L5c_pass"] += c is not None
        totals["control_matches_L5b_successful_bytes"] += b is not None and alt == b
        totals["both_control_and_L5c_pass"] += alt is not None and c is not None
        totals["both_pass_with_identical_bytes"] += alt is not None and alt == c
        totals["L5c_only_pass"] += alt is None and c is not None
        totals["control_only_pass"] += alt is not None and c is None
        routes[m, f] += 1
    return {
        **totals,
        "cases_by_menu": [
            {"eligible": m, "feasible": f, "cases": n}
            for (m, f), n in sorted(routes.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot-original", type=Path, required=True)
    parser.add_argument("--pilot-paired", type=Path, required=True)
    parser.add_argument("--transfer-paired", type=Path, required=True)
    parser.add_argument(
        "--check", action="store_true", help="Compare with the committed aggregate."
    )
    args = parser.parse_args()
    result = {
        "scope": "Post-hoc development control on the same commercial per-skeleton trials. Bypass the selector on exactly one eligible name; otherwise preserve the original L5b decision, content, fitting and adjudication. Counts are logical selector requests, excluding planning. No counterfactual wall time measured.",
        "pilot_rows_sha256": PILOT_ROWS,
        "transfer_registered_order_rows_sha256": TRANSFER_ROWS,
        "pilot10": summarize(pilot_cases(args.pilot_original, args.pilot_paired)),
        "transfer8": summarize(transfer_cases(args.transfer_paired)),
    }
    if args.check:
        check(result == read(TABLE), "Public result differs")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
