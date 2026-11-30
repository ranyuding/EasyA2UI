"""Update the matched-card sensitivity and visual workload using locked delivery evidence."""

import argparse
import json
from collections import Counter
from pathlib import Path

from six_arms import formal_additional_entry_evidence as evidence
from six_arms import paired_delivery_bounds as bounds

TABLE = evidence.TABLE.with_name("formal_same_card_bounds.json")
ENTRY_SHA = "399891c2549c240f48f8caecd78e29b744285087e74ad746a5a8a6a701762744"


def summarize(bins):
    """Each anonymous bin describes paired statuses and joint capture/identity on one request."""
    out = Counter()
    lower = upper = tied_low = tied_high = 0
    seen = set()
    for row in bins:
        a, b = row["states"]
        ca, cb = row["captures"]
        same, n = row["matching_card"], row["tasks"]
        key = a, b, ca, cb, same
        if (
            a not in evidence.prior.STATES
            or b not in evidence.prior.STATES
            or any(type(x) is not bool for x in (ca, cb, same))
            or (same and not (ca and cb))
            or type(n) is not int
            or n < 1
            or key in seen
        ):
            raise ValueError("Invalid or duplicate paired evidence bin")
        seen.add(key)
        lo, hi = bounds.interval(a, b)
        tlo, thi = bounds.interval(a, b, same)
        lower += n * lo
        upper += n * hi
        tied_low += n * tlo
        tied_high += n * thi
        out["tasks"] += n
        out["matching_cards"] += n * same
        out["net_unresolved_tasks"] += n * (lo != hi)
        out["net_unresolved_tasks_if_equal"] += n * (tlo != thi)
        if tlo != thi:
            out["variable_net_only_left_can_pass"] += n * (a == "unknown" and b == "fail")
            out["variable_net_only_right_can_pass"] += n * (a == "fail" and b == "unknown")
            out["variable_net_both_unknown"] += n * (a == b == "unknown")
        out["capture_positions"] += n * (int(ca) + int(cb))
        out["all_captured_visual_units"] += n * (int(ca) + int(cb) - int(same))
        ua, ub = ca and a == "unknown", cb and b == "unknown"
        out["requests_with_captured_unknown"] += n * (ua or ub)
        out["unknown_captured_positions"] += n * (int(ua) + int(ub))
        out["unknown_delivery_visual_units"] += n * (
            int(ua) + int(ub) - int(same and ua and ub)
        )
        missing = int(not ca and a == "unknown") + int(not cb and b == "unknown")
        out["unknown_positions_without_capture"] += n * missing
        out["captured_unknown_positions_on_variable_net_tasks"] += (
            n * (tlo != thi) * (int(ua) + int(ub))
        )
        out["uncaptured_unknown_positions_on_variable_net_tasks"] += (
            n * (tlo != thi) * missing
        )
    return {
        **out,
        "unrestricted_net_bounds": [lower, upper],
        "net_bounds_if_equal": [tied_low, tied_high],
    }


def pair_rows(root, grid, tasks, phase, other):
    result = {}
    for task in tasks:
        left, right = (grid[task, arm, phase] for arm in ("L5", other))
        captures = []
        for row in (left, right):
            cap = row["provenance"]["capture"]
            if cap:
                bounds.verified(root / cap["screenshot_ref"], cap["screenshot_sha256"])
            captures.append(bool(cap))
        result[task] = (*captures, bounds.identical_card(root, left, right))
    return result


def histogram(pairs, states, phase, other):
    counts = Counter(
        (states[t, "L5", phase], states[t, other, phase], *flags)
        for t, flags in pairs.items()
    )
    return [
        {"states": [a, b], "captures": [ca, cb], "matching_card": eq, "tasks": n}
        for (a, b, ca, cb, eq), n in sorted(counts.items())
    ]


def build(root):
    previous = json.loads(bounds.verified(evidence.TABLE, ENTRY_SHA))["cohorts"]
    cohorts = {}
    for key, tasks, phase, grid, earlier, scenarios in evidence.checked_cohorts(root):
        if earlier != previous[key]:
            raise ValueError("Previous additional-entry aggregate did not reproduce")
        current = cohorts[key] = {}
        for other in ("L4", "L6"):
            pair = "L5-" + other
            flags = pair_rows(root, grid, tasks, phase, other)
            current[pair] = {}
            for name, states in scenarios.items():
                bins = histogram(flags, states, phase, other)
                result = summarize(bins)
                if (
                    result["unrestricted_net_bounds"]
                    != earlier[name]["paired_bounds"][pair]
                ):
                    raise ValueError(
                        "Net bound differs from the published direct/prerequisite split"
                    )
                current[pair][name] = {"bins": bins, "summary": result}
    return {
        "schema": "formal-same-card-bounds-v1",
        "previous_delivery_table_sha256": ENTRY_SHA,
        "original_grid_sha256": bounds.GRIDS["original"][1],
        "evaluator_sha256": bounds.EVALUATOR,
        "matching": "Same assigned request, packaged input and registry, native A2UI and PNG bytes, agreeing recorded evidence and passing lineage, with no observed onClick handlers. An absent handler is not evidence that the request required no action.",
        "net": "Post-hoc sensitivity: impose equal eventual binary complete-delivery outcomes on matching same-task cards, keeping known failures. All other unknowns remain free. Net is L5 minus its peer. This supplies no human judgment and does not resolve the absolute outcome of an unknown matching pair.",
        "visual_work": "Per reviewer and checkpoint, before subtracting any separately completed valid reviews. One unit per captured arm or one per matching pair if same-task same-card reuse is authorized for that reviewer. Unknown-only work omits already resolved delivery positions; all-captured retains them for absolute visual quality. No visual review resolves missing business, binding or action evidence by itself. Cross-checkpoint counts are not additive.",
        "cohorts": cohorts,
    }


def verify_public(table):
    previous = json.loads(bounds.verified(evidence.TABLE, ENTRY_SHA))["cohorts"]
    if (
        table["previous_delivery_table_sha256"] != ENTRY_SHA
        or table["cohorts"].keys() != previous.keys()
    ):
        raise ValueError("Missing or mismatched source cohorts")
    for key, pairs in table["cohorts"].items():
        if set(pairs) != {"L5-L4", "L5-L6"}:
            raise ValueError("Missing paired comparison")
        for pair, scenarios in pairs.items():
            if set(scenarios) != {"direct", "including_failed_prerequisite"}:
                raise ValueError("Missing evidence scenario")
            for name, row in scenarios.items():
                result = summarize(row["bins"])
                if result != row["summary"] or result["tasks"] != int(
                    key.split("/")[0]
                ):
                    raise ValueError("Anonymous bin counts do not reproduce the table")
                original = previous[key][name]
                if result["unrestricted_net_bounds"] != original["paired_bounds"][pair]:
                    raise ValueError(
                        "Unrestricted bounds differ from the historical aggregate"
                    )
                for i, arm in enumerate(pair.split("-")):
                    for status, expected in original["arms"][arm].items():
                        if (
                            sum(
                                b["tasks"]
                                for b in row["bins"]
                                if b["states"][i] == status
                            )
                            != expected
                        ):
                            raise ValueError(
                                "Arm margin differs from the historical aggregate"
                            )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--formal-root", type=Path, help="Recompute from protected inputs")
    cli.add_argument("--output", type=Path, help="Write a new anonymized table")
    args = cli.parse_args()
    if args.output and not args.formal_root:
        cli.error("Creating a table requires the frozen formal inputs.")
    table = (
        build(args.formal_root) if args.formal_root else json.loads(TABLE.read_bytes())
    )
    verify_public(table)
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as f:
            f.write(json.dumps(table, indent=2, sort_keys=True, allow_nan=False) + "\n")
    elif args.formal_root and json.loads(TABLE.read_bytes()) != table:
        raise ValueError("Published matched-card results differ from primary evidence")
    print("Verified matching-card net bounds and per-reviewer visual units.")


if __name__ == "__main__":
    main()
