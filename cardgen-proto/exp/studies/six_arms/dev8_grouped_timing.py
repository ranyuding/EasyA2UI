"""Measure the complete local selection and rendering cost on the eight locked cases."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import dev8_grouped_counterfactual_replay as census
from six_arms.formal_web_geometry import encode, write_once
from six_arms.paired_delivery_bounds import verified

REGISTERED = "3d2fdfc83ecad610569ec252a699939cb1d45295caaa451ccb05c95f1c6205de"
FALLBACK = "91af22be4a948541df0a0cf2190f730e78cde50f02e64cd9cc0b8954764d28ce"
TABLE = census.ROOT / "dev8_grouped_timing.json"
ARMS = ("original", "first_feasible")
ROUNDS = 4


def render(pilot, data, search):
    content, source = data

    def try_tree(tree):
        try:
            return pilot.native_bytes(pilot.fit(tree, content, source))
        except ValueError as exc:
            if census.failed_kind(str(exc)) not in {
                "capacity",
                "requires_compact_font",
            }:
                raise
            return None

    native = try_tree(pilot.stage.program_route(content))
    count = 0
    if native is None and search:
        # Include the actual cost of building the ordered, deduplicated menu.
        for candidate in census.family.enumerate_trees(content):
            count += 1
            native = try_tree(candidate["tree"])
            if native is not None:
                break
    return native, count


def load_inputs(vault):
    prior, _, pilot = census.observations(vault)
    root = vault / "dev8_grouped_counterfactual_20261130"
    reg = json.loads(verified(root / "registration.private.json", REGISTERED))
    verified(Path(census.family.__file__), reg["family_source_sha256"])
    for path in pilot.stage.DEPENDENCIES:
        verified(path, reg["additional_renderer_pins"][path.name])
    control = json.loads(
        verified(census.ROOT / "dev8_grouped_counterfactual_fallback.json", FALLBACK)
    )
    rows = []
    for case, truth in zip(reg["cases"], control["rows"], strict=True):
        saved = prior / "cases" / case["task_id"]
        expected = {}
        for arm, original in (("original", "L6"), ("first_feasible", "L5")):
            result = json.loads(
                verified(
                    saved / original / "result.json",
                    case["baseline_result_sha256"][original],
                )
            )
            if (
                truth["case"] != case["case"]
                or truth["baseline_" + original] != result["passed"]
            ):
                raise ValueError("Baseline seat differs")
            if arm == "first_feasible" and (
                result["passed"] != (truth["selected"] != "exhausted")
                or (result["passed"] and truth["same_bytes_as_L5"] is not True)
            ):
                raise ValueError(
                    "The selected outcome differs from the witnessed model artifact"
                )
            raw = (
                verified(saved / original / "native.jsonl", result["native_sha256"])
                if result["passed"]
                else None
            )
            expected[arm] = (
                raw,
                truth["grouped_trials"] if arm == "first_feasible" else 0,
            )
        rows.append((case["case"], census.shared(vault, case), expected))
    return pilot, rows


def summary(rows):
    if len(rows) != 8 or len({r["case"] for r in rows}) != len(rows):
        raise ValueError("Expected one row per development case")
    for row in rows:
        for arm in ARMS:
            ns = row["times_ns"][arm]
            if len(ns) != ROUNDS or any(type(t) is not int or t <= 0 for t in ns):
                raise ValueError("Incomplete timings")
    groups = {
        "all": rows,
        "passed_with_search": [r for r in rows if r["fallback_pass"]],
        "exhausted": [r for r in rows if not r["fallback_pass"]],
    }
    return {
        k: {
            arm: round(median(median(r["times_ns"][arm]) for r in cases) / 1e6, 3)
            for arm in ARMS
        }
        for k, cases in groups.items()
    }


def collect(vault):
    pilot, cases = load_inputs(vault)
    destination = vault / "dev8_grouped_timing_20261130"
    destination.mkdir(exist_ok=True)
    write_once(
        destination / "method.json",
        encode(
            {
                "driver_sha256": census.sha(Path(__file__).read_bytes()),
                "registration": REGISTERED,
                "fallback": FALLBACK,
                "paired_rounds": ROUNDS,
                "order": "Reverse case order each round. Alternate which arm runs first within each case.",
            }
        ),
    )
    if (destination / "timing.json").exists():
        raise ValueError("An archived timing run already exists")
    # Warm the renderer for each policy on a development input before measurement.
    for arm in ARMS:
        render(pilot, cases[0][1], arm == "first_feasible")
    rows = {
        label: {
            "case": label,
            "fallback_pass": expect["first_feasible"][0] is not None,
            "times_ns": {arm: [] for arm in ARMS},
        }
        for label, _, expect in cases
    }
    for trial in range(ROUNDS):
        order = list(enumerate(cases))
        if trial % 2:
            order.reverse()
        for index, (label, data, expect) in order:
            for arm in ARMS if (index + trial) % 2 == 0 else ARMS[::-1]:
                start = perf_counter_ns()
                observed = render(pilot, data, arm == "first_feasible")
                elapsed = perf_counter_ns() - start
                if observed != expect[arm]:
                    raise ValueError(
                        "Actual output bytes or trial count differ from the registered replay"
                    )
                rows[label]["times_ns"][arm].append(elapsed)
    observations = list(rows.values())
    report = {
        "scope": "Post-hoc, warm local layout only, four paired rounds. Times include menu generation, failed candidates and rendering. No model service or device times.",
        "registration": REGISTERED,
        "fallback": FALLBACK,
        "rows": observations,
        "median_of_case_medians_ms": summary(observations),
    }
    write_once(destination / "timing.json", encode(report))
    write_once(TABLE, encode(report))
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--collect", type=Path, metavar="VAULT")
    args = cli.parse_args()
    data = collect(args.collect) if args.collect else json.loads(TABLE.read_bytes())
    stats = summary(data["rows"])
    if (
        stats != data["median_of_case_medians_ms"]
        or data["fallback"] != FALLBACK
        or data["registration"] != REGISTERED
    ):
        raise ValueError("Published timing statistics differ")
    print(json.dumps(stats))
