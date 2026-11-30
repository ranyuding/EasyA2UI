"""Join the two published post-hoc veto studies on locked formal seats. No new trials."""

import argparse
import itertools
import json
import runpy
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import paired_delivery_bounds as bounds

ARMS = tuple(f"L{i}" for i in range(1, 7))
STATES = ("pass", "fail", "unknown")
NUM = "explicit_content_evidence_20261128/literal"
OLD = "explicit_action_delivery_sensitivity_20261128"
NUM_ROWS = "bf9676c45a87d422c53156ea1ffe2aa5ec5f06d0e1431ea92da06c13e0f890a4"
NUM_REPORT = "cec227440f57fe0cd89950918c1f217a4bcaf20a3eecc3aba4ee76a500fefaf5"
NUM_VERIFIER = "173c0fe0b0e2f1888e27ae0c2257ea105fbf3b1194b8bc31128956d656f7ef2b"
ACT_VERIFIER = "d78150bfb1547c59bd3e86ff14de6c6e58441fd5894fe188f1d3f462cb8ed58c"
TABLE = (
    Path(__file__).resolve().parents[4]
    / "paper/out/tables/formal_delivery_evidence_union.json"
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verified_module(path, checksum):
    bounds.verified(path, checksum)
    return runpy.run_path(str(path))


def paired_summary(counts):
    lo = hi = 0
    for label, n in counts.items():
        left, right = label.split("/")
        require(
            left in STATES and right in STATES and type(n) is int and n >= 0,
            "Invalid pair",
        )
        a, b = bounds.interval(left, right)
        lo += n * a
        hi += n * b
    return [lo, hi]


def combine_seats(tasks, base, shared_action, numeric, alarm):
    """One checkpoint. Shared prior action evidence belongs to both branches."""
    seats = set(itertools.product(tasks, ARMS))
    require(seats <= base.keys(), "Missing frozen seat")
    shared, first, second = [x & seats for x in (shared_action, numeric, alarm)]
    require(
        not (shared & first or shared & second or first & second),
        "Overlapping distinct evidence categories",
    )
    branch_numeric, branch_alarm = shared | first, shared | second
    extra = branch_numeric | branch_alarm
    require(
        all(base[k] == "unknown" for k in extra),
        "Duplicate baseline veto or unsupported overwrite",
    )
    status = {k: ("fail" if k in extra else base[k]) for k in seats}
    arms = {}
    for arm in ARMS:
        counts = Counter(status[t, arm] for t in tasks)
        arms[arm] = {state: counts[state] for state in STATES}
    paired = {}
    for other in ("L4", "L6"):
        pairs = Counter(f"{status[t, 'L5']}/{status[t, other]}" for t in tasks)
        paired["L5-" + other] = {
            "pair_counts": dict(sorted(pairs.items())),
            "net_bounds": paired_summary(pairs),
        }
    return {
        "tasks": len(tasks),
        "baseline_fails": sum(base[k] == "fail" for k in seats),
        "explicit_action_prior": len(shared),
        "literal_numeric_only": len(first),
        "alarm_tab_only": len(second),
        "numeric_and_prior_action_branch": len(branch_numeric),
        "alarm_and_prior_action_branch": len(branch_alarm),
        "intersection": len(branch_alarm & branch_numeric),
        "unique_added_vetoes": len(extra),
        "arms": arms,
        "total": {s: sum(v[s] for v in arms.values()) for s in STATES},
        "paired": paired,
    }


def validate_public(result):
    expected = {f"{n}/{phase}" for n in (219, 217) for phase in bounds.POINTS}
    require(
        set(result["cohorts"]) == expected, "Incomplete set of cohorts and checkpoints"
    )
    for key, row in result["cohorts"].items():
        n = int(key.split("/")[0])
        require(row["tasks"] == n and set(row["arms"]) == set(ARMS), "Invalid cohort")
        require(
            all(
                sum(r.values()) == n
                and all(type(v) is int and v >= 0 for v in r.values())
                for r in row["arms"].values()
            ),
            "Invalid arm counts",
        )
        for state in STATES:
            require(
                row["total"][state] == sum(r[state] for r in row["arms"].values()),
                "Arm totals differ",
            )
        require(
            row["unique_added_vetoes"]
            == row["numeric_and_prior_action_branch"]
            + row["alarm_and_prior_action_branch"]
            - row["intersection"]
            == row["total"]["fail"] - row["baseline_fails"],
            "Veto union differs",
        )
        require(
            row["explicit_action_prior"] == row["intersection"],
            "Shared prior evidence differs",
        )
        require(
            row["numeric_and_prior_action_branch"]
            == row["literal_numeric_only"] + row["intersection"]
            and row["alarm_and_prior_action_branch"]
            == row["alarm_tab_only"] + row["intersection"],
            "Private branches overlap unexpectedly",
        )
        require(set(row["paired"]) == {"L5-L4", "L5-L6"}, "Incomplete comparison")
        for key_pair, pair in row["paired"].items():
            left, right = key_pair.split("-")
            c = pair["pair_counts"]
            require(
                sum(c.values()) == n and paired_summary(c) == pair["net_bounds"],
                "Pair bounds differ",
            )
            for i, arm in enumerate((left, right)):
                require(
                    all(
                        sum(v for k, v in c.items() if k.split("/")[i] == s)
                        == row["arms"][arm][s]
                        for s in STATES
                    ),
                    "Pair margin differs",
                )


def numeric_seats(root, grid, base, originals, originals_root):
    num = verified_module(root / NUM / "verify_numeric.py", NUM_VERIFIER)
    by_task = {r["task_id"]: r for r in num["read"]("inputs") if r["numeric_facts"]}
    controls = {r["proof"]: r for r in num["read"]("control")}
    prior_report = json.loads(
        bounds.verified(root / NUM / "numeric_result.private.json", NUM_REPORT)
    )
    require(prior_report["row_sha256"] == NUM_ROWS, "Prior numeric ledger differs")
    rows = json.loads(
        bounds.verified(root / NUM / "numeric_observations.private.json", NUM_ROWS)
    )
    for task, selection in by_task.items():
        source = originals[task]
        path = (
            originals_root / source["source_file"]
            if originals_root
            else Path(source["source_local_path"])
        )
        raw = json.loads(bounds.verified(path, selection["raw_request_sha256"]))
        packaged = json.loads(
            bounds.verified(
                root / "queue/package/requests" / (selection["file_id"] + ".json"),
                selection["packaged_request_sha256"],
            )
        )
        require(
            source["source_file_sha256"]
            == packaged["_custody_original_envelope_sha256"]
            == selection["raw_request_sha256"],
            "Numeric request lineage differs",
        )
        require(
            all(
                f["request_evidence"]
                and all(
                    f["request_evidence"] in text
                    for text in (
                        raw["userQuery"],
                        packaged["userQuery"],
                        selection["original_query"],
                    )
                )
                for f in selection["numeric_facts"]
            ),
            "Numeric requirement absent from original or shared input",
        )
    found, seen = set(), set()
    for row in rows:
        k = (row["task"], row["arm"], row["checkpoint"])
        require(
            k not in seen and row["base"] == base[k], "Numeric seat duplicated or stale"
        )
        seen.add(k)
        origin = grid[k]
        if row["verdict"] == "prior_stage_rejection":
            require(
                base[k] == "fail" and origin["execution"]["status"] == "stage_rejected",
                "Unexpected absent numeric artifact",
            )
            continue
        capture = origin["provenance"]["capture"]
        require(
            row["artifact_sha256"] == origin["artifact_sha256"]
            and row["original_artifact_sha256"] == origin["original_artifact_sha256"]
            and row["proof"] == capture["proof_ref"]
            and row["screenshot_sha256"] == capture["screenshot_sha256"],
            "Wrong numeric artifact or checkpoint",
        )
        selection = by_task[k[0]]
        observed = num["observed_values"](selection, origin, controls[row["proof"]])
        require(
            row["native_texts"] == observed
            and row["verdict"] == num["verdict"](selection["numeric_facts"], observed),
            "Frozen numeric mismatch did not reproduce",
        )
        found.add(k)
    require(
        seen == set(itertools.product(by_task, ARMS, bounds.POINTS)),
        "Incomplete numeric study",
    )
    return found, prior_report


def audit(root, originals_root=None, request_index=None):
    from six_arms import alarm_tab_evidence as tab
    from six_arms.fixed_content_sampling import REQUEST_INDEX_SHA
    from six_arms.technical_yield import read_lines

    require(__debug__, "Original numeric verifier requires assertions enabled")
    assess = bounds.frozen_assess()
    old = verified_module(root / OLD / "verify.py", ACT_VERIFIER)
    roster = {r["task_id"]: r for r in old["source"]("roster")}
    require(len(roster) == 219, "Changed frozen roster")
    seats = set(itertools.product(roster, ARMS, bounds.POINTS))
    grid = old["load_grid"]("original", seats)
    clock_grid = old["load_grid"]("clock", seats)
    base = {k: assess(r)["primary"]["status"] for k, r in grid.items()}
    clock, traces = old["clock_seats"](grid, clock_grid, assess)
    action_report = json.loads(
        bounds.verified(root / OLD / "summary.private.json", tab.PRIOR)
    )
    require(
        sorted(traces) == sorted(action_report["clock_probe_digests"]),
        "Original clock trace bytes differ",
    )
    battery = old["battery_seats"](grid, assess)
    require(not (clock & battery), "Duplicate clock and battery seat")
    originals_file = (
        request_index
        or root.parent / "paper_source219_verification_20261126/requests.private.jsonl"
    )
    originals = {r["task_id"]: r for r in read_lines(originals_file, REQUEST_INDEX_SHA)}
    numeric, previous = numeric_seats(root, grid, base, originals, originals_root)
    alarm_report = tab.audit(
        root, request_index=originals_file, originals_root=originals_root
    )
    require(
        alarm_report == json.loads(tab.TABLE.read_bytes()),
        "Published alarm study differs",
    )
    queue = json.loads(
        bounds.verified(root / tab.DIR / "queue.private.json", tab.QUEUE)
    )
    alarm = {(r["task"], r["arm"]) for r in queue["cases"]}
    require(len(alarm) == alarm_report["physical_taps"], "Duplicated alarm seat")
    cohorts = {}
    for phase in bounds.POINTS:
        by_seat = {(t, a): v for (t, a, p), v in base.items() if p == phase}
        number = {(t, a) for t, a, p in numeric if p == phase}
        for n, tasks in [
            (219, set(roster)),
            (217, {t for t, r in roster.items() if r["included_in_217_sensitivity"]}),
        ]:
            require(len(tasks) == n, "Wrong sensitivity cohort")
            key = f"{n}/{phase}"
            row = combine_seats(tasks, by_seat, clock | battery, number, alarm)
            require(
                row["baseline_fails"] + row["numeric_and_prior_action_branch"]
                == previous["outcomes"][key]["known_fail"],
                "Original numeric branch did not reproduce",
            )
            require(
                row["baseline_fails"] + row["alarm_and_prior_action_branch"]
                == alarm_report["posthoc_explicit_action_sensitivity"][key][
                    "known_fail"
                ],
                "Original action branch did not reproduce",
            )
            cohorts[key] = row
    result = {
        "schema": "formal-delivery-evidence-union-v1",
        "scope": "Post-hoc union of the explicit numeric first-frame and explicit action accessibility studies. Primary endpoint decisions remain frozen. Numeric contradictions use the specific initial value in the original request; five countdown samples conflict and one time/date sample is incomplete. Action outcomes apply to this host. Unmeasured criteria remain unknown.",
        "input_sha256": {
            "baseline_observations": bounds.GRIDS["original"][1],
            "roster": bounds.ROSTER,
            "frozen_evaluator": bounds.EVALUATOR,
            "numeric_original_verifier": NUM_VERIFIER,
            "numeric_observations": NUM_ROWS,
            "numeric_prior_summary": NUM_REPORT,
            "explicit_action_verifier": ACT_VERIFIER,
            "alarm_queue": tab.QUEUE,
            "alarm_dossier": tab.DOSSIER,
        },
        "cohorts": cohorts,
    }
    validate_public(result)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--formal-root", type=Path)
    cli.add_argument("--request-index", type=Path)
    cli.add_argument("--originals-root", type=Path)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if args.formal_root:
        result = audit(args.formal_root, args.originals_root, args.request_index)
        if args.output:
            raw = (
                json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
            ).encode()
            if args.output.exists():
                require(
                    raw == args.output.read_bytes(),
                    "Output already exists with different bytes",
                )
            else:
                with args.output.open("xb") as out:
                    out.write(raw)
        else:
            require(result == json.loads(TABLE.read_bytes()), "Published union differs")
    else:
        require(
            not (args.request_index or args.originals_root or args.output),
            "Private replay needs --formal-root",
        )
        result = json.loads(TABLE.read_bytes())
        validate_public(result)
    print(
        json.dumps(
            {k: r["total"] for k, r in result["cohorts"].items()}, sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
