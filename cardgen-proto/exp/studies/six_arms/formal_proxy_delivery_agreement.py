"""Cross-check the exploratory four-item pass against archived delivery failures."""

import argparse
import json
from collections import Counter
from itertools import product
from pathlib import Path

from . import formal_joint_delivery_tradeoff as reference
from .composite_cost_stats import ARMS, PHASES
from .formal_content_button_exact import TABLES, decision_digest
from .formal_delivery_deadline_replay import DATE_SHA, date, verified
from .paired_delivery_bounds import interval

TABLE = TABLES / "formal_proxy_delivery_agreement.json"
PROXY = TABLES / "formal_content_button_exact.json"
CAPTIONS = TABLES / "six_arm_button_visibility.json"
CAPTIONS_SHA = reference.exact.margins.PINS[CAPTIONS.name]
COMPARISONS = (("L5", "L4"), ("L5", "L6"))
PROXY_STATES = ("pass", "fail", "missing")
DELIVERY_STATES = ("pass", "fail", "unknown")
COHORTS = {"219": "all_assigned", "217": "original_sources"}
SCOPE = (
    "Retrospective check on the original assigned cases. A retained four-item "
    "proxy pass is a confirmed proxy pass with no documented complete-delivery "
    "failure in the separate direct evidence. Direct evidence is incomplete, "
    "so a retained proxy pass supplies no independent complete-delivery judgment."
)


def assess(proxy, delivery):
    if proxy not in PROXY_STATES or delivery not in DELIVERY_STATES:
        raise ValueError("Unknown proxy or delivery state")
    if "fail" in (proxy, delivery):
        return "fail"
    return "pass" if proxy == "pass" else "unknown"


def pair_bounds(counts):
    low = high = 0
    for key, n in counts.items():
        if type(n) is not int or n < 1:
            raise ValueError("Invalid paired frequency")
        lo, hi = interval(*key.split("/"))
        low += n * lo
        high += n * hi
    return [low, high]


def summarize(tasks, phase, joint, direct):
    by_arm, retained = {}, {}
    for arm in ARMS:
        cross = Counter()
        for task in tasks:
            key = task, arm, phase
            proxy, delivery = joint[key]["joint"], direct[key]
            cross[f"{proxy}/{delivery}"] += 1
            retained[task, arm] = assess(proxy, delivery)
        by_arm[arm] = dict(sorted(cross.items()))
    pairs = {}
    for left, right in COMPARISONS:
        counts = Counter(
            f"{retained[task, left]}/{retained[task, right]}" for task in tasks
        )
        pairs[f"{left}-{right}"] = dict(sorted(counts.items()))
    return {"cross": by_arm, "retained_pairs": pairs}


def fold_cross(counts, proxy, direct):
    if set(counts) - {f"{a}/{b}" for a, b in product(PROXY_STATES, DELIVERY_STATES)}:
        raise ValueError("Unknown cross-tabulation cell")
    observed_proxy, observed_direct, retained = Counter(), Counter(), Counter()
    for key, n in counts.items():
        if type(n) is not int or n < 1:
            raise ValueError("Invalid cross-tabulation frequency")
        a, b = key.split("/")
        observed_proxy[a] += n
        observed_direct[b] += n
        retained[assess(a, b)] += n
    if observed_proxy != Counter(proxy) or observed_direct != Counter(direct):
        raise ValueError("Cross-tabulation no longer matches the two source margins")
    return retained


def verify_public(result, proxy, direct, captions):
    expected = {f"{n}/{phase}" for n, phase in product(COHORTS, PHASES)}
    if (
        result["scope"] != SCOPE
        or result["four_item_sha256"] != reference.EXACT_SHA
        or result["direct_delivery_sha256"] != DATE_SHA
        or result["technical_receipts_sha256"] != CAPTIONS_SHA
        or set(result["cohorts"]) != expected
    ):
        raise ValueError("Unexpected comparison scope or source")
    stats = {}
    for key, row in result["cohorts"].items():
        n, phase = key.split("/")
        a = proxy["cohorts"][COHORTS[n]]["checkpoints"][phase]["arms"]
        b = direct["cohorts"][key]["delivery"]["arms"]
        if set(row["cross"]) != set(ARMS):
            raise ValueError("Incomplete comparison arms")
        retained = {
            arm: fold_cross(row["cross"][arm], a[arm]["states"], b[arm]) for arm in ARMS
        }
        if set(row["retained_pairs"]) != {f"{a}-{b}" for a, b in COMPARISONS}:
            raise ValueError("Incomplete paired comparisons")
        comparisons = {}
        for left, right in COMPARISONS:
            label = f"{left}-{right}"
            pairs = row["retained_pairs"][label]
            bounds = pair_bounds(pairs)
            for index, arm in enumerate((left, right)):
                counts = Counter()
                for state, count in pairs.items():
                    counts[state.split("/")[index]] += count
                if counts != retained[arm]:
                    raise ValueError("Paired comparison disagrees with arm margins")
            comparisons[label] = {
                "obtained_difference": retained[left]["pass"] - retained[right]["pass"],
                "missingness_bounds": bounds,
            }
        stats[key] = {
            "proxy_pass_with_confirmed_delivery_failure": {
                arm: row["cross"][arm].get("pass/fail", 0) for arm in ARMS
            },
            "proxy_pass_not_disproved": {arm: retained[arm]["pass"] for arm in ARMS},
            "retained_proxy_pairs": comparisons,
        }
    terminal = f"219/{reference.FINAL}"
    direct_margins = direct["cohorts"][terminal]["delivery"]["arms"]
    technical_margins = captions["by_checkpoint"][reference.FINAL]
    technical = result["terminal_technical_cross"]
    if set(technical) != set(ARMS):
        raise ValueError("Incomplete technical cross-tabulation")
    contradictions = {}
    for arm, counts in technical.items():
        known = direct_margins[arm]
        margin = technical_margins[arm]
        passed, missing = margin["technical"], margin["technical_evidence_missing"]
        fold_cross(
            counts,
            {"pass": passed, "missing": missing, "fail": 219 - passed - missing},
            known,
        )
        contradictions[arm] = counts.get("pass/fail", 0)
        if contradictions[arm] < stats[terminal][
            "proxy_pass_with_confirmed_delivery_failure"
        ][arm] or counts.get("pass/unknown", 0) < result["cohorts"][terminal]["cross"][
            arm
        ].get("pass/unknown", 0):
            raise ValueError("Four-item proxy passes contradict technical evidence")
    stats[terminal]["technical_pass_with_confirmed_delivery_failure"] = contradictions
    return stats


def replay(batch, vault, proxy, direct, captions):
    roster, artifacts, joint, checked_captions = reference.exact.joined_decisions(
        batch, vault
    )
    if decision_digest(artifacts, joint) != proxy["private_seat_decisions_sha256"]:
        raise ValueError("Four-item decisions differ from the sealed aggregate")
    if checked_captions != captions:
        raise ValueError(
            "Technical states disagree with the registered caption evidence"
        )
    technical = reference.exact.caption_states(batch, captions)
    cohorts = {}
    terminal_technical = {}

    def record(key, tasks, phase, grid, states):
        for task in tasks:
            for arm in ARMS:
                seat = task, arm, phase
                if (
                    task not in roster
                    or artifacts[seat] != grid[seat]["artifact_sha256"]
                ):
                    raise ValueError(
                        "Delivery evidence and proxy name different artifacts"
                    )
        cohorts[key] = summarize(tasks, phase, joint, states)
        if key == f"219/{reference.FINAL}":
            for arm in ARMS:
                counts = Counter()
                for task in tasks:
                    seat = task, arm, phase
                    counts[f"{technical[seat]['technical']}/{states[seat]}"] += 1
                terminal_technical[arm] = dict(sorted(counts.items()))

    if date.build(batch, on_cohort=record) != direct:
        raise ValueError("Direct evidence differs from the sealed aggregate")
    return {
        "scope": SCOPE,
        "four_item_sha256": reference.EXACT_SHA,
        "direct_delivery_sha256": DATE_SHA,
        "technical_receipts_sha256": CAPTIONS_SHA,
        "terminal_technical_cross": terminal_technical,
        "cohorts": cohorts,
    }


def published_sources():
    return tuple(
        json.loads(verified(path, digest))
        for path, digest in (
            (PROXY, reference.EXACT_SHA),
            (date.TABLE, DATE_SHA),
            (CAPTIONS, CAPTIONS_SHA),
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path)
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    if bool(args.batch) != bool(args.vault) or (args.emit_aggregate and not args.batch):
        parser.error("Provide both custody paths for a replay")
    proxy, direct, captions = published_sources()
    if args.batch:
        result = replay(
            args.batch.resolve(), args.vault.resolve(), proxy, direct, captions
        )
    else:
        result = json.loads(TABLE.read_bytes())
    stats = verify_public(result, proxy, direct, captions)
    if args.emit_aggregate:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        if result != json.loads(TABLE.read_bytes()):
            raise SystemExit("Published comparison disagrees with the sealed records")
        print(json.dumps(stats[f"219/{reference.FINAL}"], sort_keys=True))


if __name__ == "__main__":
    main()
