"""Replay the visibility of two explicitly named cities in the original native batch."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from . import formal_clock_readout as clock
from . import formal_date_readout as date
from . import selected_bindings as bindings
from .composite_cost_stats import ARMS, PHASES
from .fixed_content_repeats import check
from .formal_additional_entry_evidence import summarize
from .formal_delivery_deadline_replay import DATE_SHA
from .formal_subday_countdown import verified_requests
from .paired_delivery_bounds import verified
from .reference_content import surface_data

TABLE = date.TABLE.with_name("formal_city_identity.json")
TABLE_SHA = "80a54f10c18be31bfdffdf1a7f34b572c4fe9e7a2da307b19ee56ff1c28b8215"
SCOPE = (
    "Exploratory closed native-control audit of requests that affirmatively name two distinct "
    "cities and register exactly two ViewWeather calls for those cities. A name observation "
    "does not certify grouping, actions, or complete delivery. A failure requires two separately "
    "bound weather columns with identical rendered text and no distinguishing label. "
    "No new independent rating, experiment, or native action was performed."
)
SOURCE = {
    "frozen_inputs": date.COUNTDOWN.entries.MANIFEST,
    "original_request_index": date.COUNTDOWN.entries.REQUEST_INDEX_SHA,
    "native_control_text": date.COUNTDOWN.PINS["control_text"],
    "prior_direct_delivery": DATE_SHA,
}
LABELS = {
    "both_names_reported",
    "unlabeled_identical_groups",
    "unresolved",
    "no_capture",
}
MISSING = "unlabeled_identical_groups"
GENERIC_HEADING = re.compile(r"(?:双城|两城|两地|城市)?天气(?:对比|速览|概览)?")
POSITION_CUE = re.compile(
    r"左[边侧]|右[边侧]|上[边方面]|下[边方面]|从左到右|从右到左|按顺序|第[一二12]个"
)


def screen(batch):
    selected, calls = {}, Counter()
    for case, raw, package in verified_requests(batch):
        definitions = package["candidateDataBindings"]
        weather = [
            row for row in definitions if row.get("capabilityId") == "ViewWeather"
        ]
        calls[str(len(weather))] += 1
        if len(weather) != 2:
            continue
        query = package["originalQuery"] or package["userQuery"]
        args = [entry.get("arguments", {}).get("prefectureName") for entry in weather]
        if not all(isinstance(name, str) and name.strip() for name in args):
            continue
        names = [name.strip().removesuffix("市") for name in args]
        if any(not name or name not in query for name in names) or any(
            left in right for left, right in (names, names[::-1])
        ):
            continue
        if any(clock.NEGATED.search(query[: query.index(name)]) for name in names):
            continue
        check(
            raw["content"]["candidateDataBindings"] == definitions,
            "Multi-city definitions differ from the original request",
        )
        prefixes = [entry["writeResultTo"].rstrip("/") + "/" for entry in weather]
        if not all(
            bindings._pointer(prefix[:-1]) and prefix != "/" for prefix in prefixes
        ):
            continue
        if any(left.startswith(right) for left, right in (prefixes, prefixes[::-1])):
            continue
        selected[case["id"]] = (
            case,
            tuple(names),
            tuple(prefixes),
            bool(POSITION_CUE.search(query)),
        )
    check(sum(calls.values()) == 219, "Wrong frozen request count")
    return selected, dict(sorted(calls.items()))


def anonymous_columns(root, texts, prefixes, confirmed):
    """Require a generic title and two separate, identically displayed weather columns."""
    if root["kind"] != "column" or len(root["children"]) != 2:
        return False
    heading, row = root["children"]
    if (
        heading["kind"] != "text"
        or not GENERIC_HEADING.fullmatch(texts[heading["id"]].strip())
        or bindings._dependencies(heading["component"]["content"]) != set()
        or row["kind"] != "row"
        or len(row["children"]) != 2
    ):
        return False
    owners, ordered = [], []
    for column in row["children"]:
        if column["kind"] != "column" or not column["children"]:
            return False
        paths, words = set(), []
        for child in column["children"]:
            if child["kind"] != "text" or child["children"]:
                return False
            deps = bindings._dependencies(child["component"]["content"])
            if not deps or not deps <= confirmed:
                return False
            paths.update(deps)
            words.append(texts[child["id"]])
        city = [
            prefix for prefix in prefixes if all(p.startswith(prefix) for p in paths)
        ]
        if len(city) != 1:
            return False
        owners.append(city[0])
        ordered.append(words)
    return set(owners) == set(prefixes) and ordered[0] == ordered[1]


def observe(batch, row, registered, frames):
    case, cities, prefixes, positional = registered
    prov = row["provenance"]
    check(
        (
            prov["packaged_request_sha256"],
            prov["raw_request_sha256"],
            prov["registry_sha256"],
        )
        == (case["request_sha256"], case["original_sha256"], case["registry_sha256"]),
        "Multi-city capture has different source or registry",
    )
    cap = prov["capture"]
    if cap is None:
        return "no_capture", None
    raw = verified(batch / prov["artifact_ref"], row["artifact_sha256"])
    confirmed = date.COUNTDOWN.frames.verified_paths(batch, row, raw, frames)
    audit = frames[cap["proof_ref"]].audit
    if (
        audit["state"] != "all_control_text_matches"
        or not audit["layout_sha256_at_audit"]
    ):
        return "unresolved", None
    try:
        graph, _, prefix = surface_data(raw)
        root = bindings._tree(raw)
        leaves = clock.closed_components(graph)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return "unresolved", None
    if prefix or leaves is None:
        return "unresolved", None
    texts = clock.native_inventory(
        batch, cap, audit, {ident: node["component"] for ident, node in leaves.items()}
    )
    if texts is None:
        return "unresolved", None
    names = [any(city in text for text in texts.values()) for city in cities]
    if all(names):
        return "both_names_reported", None
    if (
        positional
        or any(names)
        or not anonymous_columns(root, texts, prefixes, confirmed)
    ):
        return "unresolved", None
    return MISSING, (case["id"], row["artifact_sha256"], cap["screenshot_sha256"])


def build(batch, *, on_cohort=None):
    cases, calls = screen(batch)
    frames = date.COUNTDOWN.frames.load_frame_index(batch)
    cohorts, negatives = {}, set()

    def consume(label, tasks, phase, grid, baseline):
        if not label.startswith("219/"):
            return
        check(
            cases and cases.keys() <= tasks,
            "Multi-city cases differ from the assigned roster",
        )
        counts = {arm: Counter() for arm in ARMS}
        updated = baseline.copy()
        added, overlap = Counter(), Counter()
        for tid, case in cases.items():
            for arm in ARMS:
                key = tid, arm, phase
                verdict, identity = observe(batch, grid[key], case, frames)
                counts[arm][verdict] += 1
                if identity is not None:
                    negatives.add(identity)
                    check(
                        baseline[key] != "pass",
                        "Unlabeled city groups conflict with prior full pass",
                    )
                    (added if baseline[key] == "unknown" else overlap)[arm] += 1
                    updated[key] = "fail"
        cohorts[phase] = {
            "by_arm": {
                arm: dict(sorted(totals.items())) for arm, totals in counts.items()
            },
            "additional_failures_by_arm": dict(sorted(added.items())),
            "prior_failure_overlap_by_arm": dict(sorted(overlap.items())),
            "delivery_sensitivity": summarize(updated, tasks, phase),
        }
        if on_cohort is not None:
            on_cohort(label, tasks, phase, grid, updated)

    check(
        date.build(batch, on_cohort=consume)
        == json.loads(verified(date.TABLE, DATE_SHA)),
        "Prior sealed city-independent evidence no longer reproduces",
    )
    return {
        "scope": SCOPE,
        "source_sha256": SOURCE,
        "weather_call_counts": calls,
        "affirmative_two_city_requests": len(cases),
        "distinct_native_failure_cards": len(negatives),
        "checkpoints": cohorts,
    }


def verify_public(report):
    baseline = json.loads(verified(date.TABLE, DATE_SHA))["cohorts"]
    n, calls, phases = (
        report[key]
        for key in (
            "affirmative_two_city_requests",
            "weather_call_counts",
            "checkpoints",
        )
    )
    check(
        report["scope"] == SCOPE
        and report["source_sha256"] == SOURCE
        and set(phases) == set(PHASES)
        and sum(calls.values()) == 219
        and type(n) is int
        and 0 < n <= calls["2"],
        "Unexpected city-identity scope or roster",
    )
    failures = 0
    for phase, row in phases.items():
        by_arm = row["by_arm"]
        added, overlap = (
            row["additional_failures_by_arm"],
            row["prior_failure_overlap_by_arm"],
        )
        expected = baseline[f"219/{phase}"]["delivery"]
        observed = row["delivery_sensitivity"]
        check(
            set(by_arm) == set(expected["arms"]) == set(observed["arms"]) == set(ARMS)
            and set(added) | set(overlap) <= set(ARMS),
            "Missing or unknown arm in city results",
        )
        for arm in ARMS:
            verdicts = by_arm[arm]
            difference = added.get(arm, 0)
            failures += verdicts.get(MISSING, 0)
            check(
                sum(verdicts.values()) == n
                and set(verdicts) <= LABELS
                and all(type(count) is int and count > 0 for count in verdicts.values())
                and 0 <= difference <= expected["arms"][arm]["unknown"]
                and difference + overlap.get(arm, 0) == verdicts.get(MISSING, 0)
                and observed["arms"][arm]
                == {
                    "pass": expected["arms"][arm]["pass"],
                    "fail": expected["arms"][arm]["fail"] + difference,
                    "unknown": expected["arms"][arm]["unknown"] - difference,
                },
                "City counts do not reconcile with the original delivery evidence",
            )
        check(
            observed["total"]
            == {
                stat: sum(a[stat] for a in observed["arms"].values())
                for stat in ("pass", "fail", "unknown")
            },
            "Incorrect post-hoc delivery denominator",
        )
        for arm in ("L4", "L6"):
            left, right = observed["arms"]["L5"], observed["arms"][arm]
            net = left["pass"] - right["pass"]
            check(
                observed["paired_bounds"][f"L5-{arm}"]
                == [net - right["unknown"], net + left["unknown"]],
                "Post-hoc city sensitivity bounds disagree with the verified arm margins",
            )
    check(
        0 <= report["distinct_native_failure_cards"] <= failures,
        "City failure deduplication exceeds the number of checkpoints",
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    if args.emit_aggregate and args.formal_root is None:
        parser.error("Aggregate generation needs the original custody batch")
    report = verify_public(
        build(args.formal_root.resolve())
        if args.formal_root
        else json.loads(TABLE.read_bytes())
    )
    if args.emit_aggregate:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        check(
            report == json.loads(TABLE.read_bytes()),
            "Published multi-city evidence differs",
        )
        print(json.dumps(report["checkpoints"]["after_common_repair"], sort_keys=True))


if __name__ == "__main__":
    main()
