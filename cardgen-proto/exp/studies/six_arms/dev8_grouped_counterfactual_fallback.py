"""Post-hoc L6 first-fit replay on eight locked cases; read existing raw receipts only."""

import argparse
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import dev8_grouped_counterfactual_replay as grouped
from six_arms import dev8_grouped_counterfactual_trees as family
from six_arms.fixed_content_repeats import check
from six_arms.formal_web_geometry import encode, write_once
from six_arms.paired_delivery_bounds import verified

REGISTRATION = "3d2fdfc83ecad610569ec252a699939cb1d45295caaa451ccb05c95f1c6205de"
INDEX = "2a39cbdc6d65a484c6b4e12e4c1b6d6ec5146c7578be609d43f23e4ff0c54d29"
TABLE = grouped.ROOT / "dev8_grouped_counterfactual_fallback.json"


def first_fit(accepted, trace):
    if accepted:
        return "original", 0, None
    for attempts, trial in enumerate(trace, 1):
        if trial["outcome"] == "passed":
            return "grouped", attempts, trial
    return "exhausted", len(trace), None


def summarize(rows):
    check(len(rows) == len({r["case"] for r in rows}) == 8, "Wrong cohort")
    for r in rows:
        check(r["layout_trials"] == r["grouped_trials"] + 1, "Missing original attempt")
        check(
            (r["selected"] == "original") == r["baseline_L6"],
            "Original card was replaced",
        )
        both_emitted = r["selected"] != "exhausted" and r["baseline_L5"]
        check(
            (type(r["same_bytes_as_L5"]) is bool) == both_emitted, "Invalid comparison"
        )
    return {
        "assigned": len(rows),
        "original_L5_passes": sum(r["baseline_L5"] for r in rows),
        "original_L6_passes": sum(r["baseline_L6"] for r in rows),
        "post_hoc_passes": sum(r["selected"] != "exhausted" for r in rows),
        "retained_original_L6": sum(r["selected"] == "original" for r in rows),
        "additional_solutions": sum(r["selected"] == "grouped" for r in rows),
        "byte_identical_to_L5_among_selected": sum(
            r["same_bytes_as_L5"] is True for r in rows
        ),
        "additional_grouped_trials_in_replay": sum(r["grouped_trials"] for r in rows),
        "all_trials_in_replay": sum(r["layout_trials"] for r in rows),
    }


def replay(vault):
    folder = vault / "dev8_grouped_counterfactual_20261130"
    reg = json.loads(verified(folder / "registration.private.json", REGISTRATION))
    index = json.loads(verified(folder / "evidence-index.private.json", INDEX))
    verified(Path(family.__file__), reg["family_source_sha256"])
    verified(Path(grouped.__file__), reg["driver_source_sha256"])
    rows = []
    for c in reg["cases"]:
        blind = c["case"]
        source = vault / "dev8_common_geometry_20261130/cases" / c["task_id"]
        baseline = {}
        for arm in ("L5", "L6"):
            receipt = json.loads(
                verified(source / arm / "result.json", c["baseline_result_sha256"][arm])
            )
            baseline[arm] = (
                verified(source / arm / "native.jsonl", receipt["native_sha256"])
                if receipt["passed"]
                else None
            )
        trace = json.loads(
            verified(folder / blind / "trials.private.json", index[blind])
        )
        content, _ = grouped.shared(vault, c)
        menu = grouped.as_plan(family.enumerate_trees(content))
        check(
            grouped.sha(encode(menu)) == c["candidate_manifest_sha256"],
            "Candidate order drifted",
        )
        check(
            [{k: t[k] for k in m} for m, t in zip(menu, trace, strict=True)] == menu,
            "Trace does not match candidate order",
        )
        selection, trials, trial = first_fit(baseline["L6"] is not None, trace)
        chosen = baseline["L6"]
        if trial:
            artifact = folder / blind / "native" / (trial["tree_sha256"] + ".jsonl")
            chosen = verified(artifact, trial["native_sha256"])
        rows.append(
            {
                "case": blind,
                "size": c["size"],
                "baseline_L5": baseline["L5"] is not None,
                "baseline_L6": baseline["L6"] is not None,
                "selected": selection,
                "grouped_trials": trials,
                "layout_trials": trials + 1,
                "same_bytes_as_L5": (chosen == baseline["L5"])
                if chosen is not None and baseline["L5"] is not None
                else None,
            }
        )
    return {
        "schema": "dev8-grouped-counterfactual-fallback-v1",
        "grouped_registration_sha256": REGISTRATION,
        "trial_index_sha256": INDEX,
        "rows": rows,
        "summary": summarize(rows),
        "scope": "Post-hoc replay, after all eight cases and finite-family witness counts were observed. Retain the original passing L6 card, otherwise use the first standard-font pass in the registered distinct-tree order. Count one original L6 attempt on each case plus trials of distinct trees in the fallback stage. Does not estimate latency or out-of-sample success; no new model or device calls.",
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--vault", type=Path)
    args = cli.parse_args()
    if args.vault:
        result = replay(args.vault)
        write_once(TABLE, encode(result))
    else:
        result = json.loads(TABLE.read_bytes())
        check(result["summary"] == summarize(result["rows"]), "Public totals differ")
    print(json.dumps(result["summary"], sort_keys=True))


if __name__ == "__main__":
    main()
