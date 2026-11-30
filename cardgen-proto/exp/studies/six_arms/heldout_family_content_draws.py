"""Count follow-up content draws whose family supplied no original L5 layout pair.

By default recompute the paired endpoints from the published anonymous frequencies.
Custodians can reconstruct those frequencies with --formal-root and --roster.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PUBLIC = HERE.parents[3] / "paper/out/tables/heldout_family_content_draws.json"
PINS = {
    "roster": "9410d02eb35bcb9e251f5dba068f1c8d0fdb0797b3e974864ff5f6d2b687e32e",
    "original_pairs": "67442c8bd70bb82a85b85a86d61208c801a4c5364ed1157ce9da5cb45a954651",
    "all_draws": "403f1cefa2181c260a56b57f9e566b4d27ed10baf6a77a83d08bdd6d58e0aa43",
    "formal_plan": "66a65da3c893fb2c0bd6ecd9feb8a09d669e95996e6692fffc635bdbe7c17d18",
    "selector37": "00440b0cb5f74a973829527289abd4c6685ef8988ca9bbaabc0c15c9a8aa8947",
}
POLICY = (
    "Post-hoc cohort conditional on no original L5 layout pair in the entire family. "
    "Both arms use the same donor content and standard fonts; the model comparator is "
    "the donor's archived model structure and the program comparator is enhanced L6. "
    "These draws were already counted in the 759-pair analysis. They are distinct from "
    "the original 187 pairs and their families but do not provide independent external validation."
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def pinned(path, key, *, lines=False):
    raw = path.read_bytes()
    require(digest(raw) == PINS[key], f"Evidence digest differs for {key}")
    return [json.loads(row) for row in raw.splitlines()] if lines else json.loads(raw)


def paired_table(frequencies, keep_order):
    cells = {"both": 0, "model_only": 0, "program_only": 0, "neither": 0}
    outcomes = {
        (True, True): "both",
        (True, False): "model_only",
        (False, True): "program_only",
        (False, False): "neither",
    }
    for row in frequencies:
        matches = row["same_order"]
        model = row["model_standard_pass"] and (matches or not keep_order)
        program = row["program_standard_pass"]
        require(
            all(type(v) is bool for v in (matches, model, program)), "Invalid decision"
        )
        n = row["count"]
        require(type(n) is int and n > 0, "Invalid frequency")
        cells[outcomes[model, program]] += n
    return {
        **cells,
        "pairs": sum(cells.values()),
        "model_standard_pass": cells["both"] + cells["model_only"],
        "program_standard_pass": cells["both"] + cells["program_only"],
    }


def summarize(observations):
    frequencies = observations["joint_order_and_standard_font_verdicts"]
    results = {
        "model_own_order": paired_table(frequencies, keep_order=False),
        "fixed_common_order": paired_table(frequencies, keep_order=True),
    }
    flow = observations["cohort_flow"]
    n = results["model_own_order"]["pairs"]
    require(
        n == flow["ready"] == sum(observations["ready_draws_by_donor"].values()),
        "Denominators disagree",
    )
    require(
        flow["ready"] + flow["content_rejected"] + flow["content_unknown"]
        == flow["assigned_draws"],
        "Input flow",
    )
    return {
        "scope": POLICY,
        "input_sha256": PINS,
        "observations": observations,
        "results": results,
    }


def source_record(root, task, arm):
    path = root / "live" / digest(task.encode()) / arm / "outcome.json"
    record = json.loads(path.read_bytes())
    require(
        record["plan_sha256"] == PINS["formal_plan"]
        and record["task"] == task
        and record["arm"] == arm,
        "Wrong original seat",
    )
    require(
        digest(canonical(record["execution"])) == record["execution_sha256"],
        "Unsealed stage record",
    )
    return record["execution"]


def audit_order(root, row):
    # These two frozen functions only need content and do not measure or render text.
    from harness_v2.program_stages import program_route
    from portable_layout_menus import leaf_sequence

    outcome = source_record(root, row["task"], row["donor"])
    original = source_record(root, row["task"], "L5")
    require(
        outcome["source_canonical_sha256"] == original["source_canonical_sha256"],
        "Source request mismatch",
    )
    stages = {s["stage"]: s for s in outcome["stages"]}
    content = stages["content"]["product"]
    require(
        digest(canonical(content)) == row["content_sha256"], "Changed donor content"
    )
    model_tree = stages["structure"]["product"]["root"]
    program_order = leaf_sequence(program_route(content)["root"])
    model_order = leaf_sequence(model_tree)
    require(
        Counter(program_order) == Counter(model_order),
        "The trees use different references",
    )
    return model_order == program_order


def custodian_observations(root, roster_path):
    roster_rows = pinned(roster_path, "roster", lines=True)
    roster = {r["task_id"]: r["family_id"] for r in roster_rows}
    require(len(roster) == len(roster_rows), "Duplicate case in roster")
    original = pinned(
        root / "same_content_l56_followup" / "paired187.private.json", "original_pairs"
    )
    blocked = {r["family"] for r in original}
    require(
        all(roster[r["task"]] == r["family"] for r in original),
        "Original family mismatch",
    )
    initial_selector = pinned(
        root / "small_structure_selector_20261128/holdout/manifest.private.json",
        "selector37",
    )
    require(
        all(
            r["family"] == roster[r["task_id"]] and r["family"] in blocked
            for r in initial_selector["rows"]
        ),
        "Tuning families not wholly excluded",
    )
    pinned(root / "live/plan.json", "formal_plan")
    all_draws = pinned(
        root / "augmented_content_draws_20261128/rows_verdicts.private.json",
        "all_draws",
    )
    donors = ("L2", "L3", "L4", "L5")
    keys = {(r["task"], r["donor"]) for r in all_draws}
    require(
        len(keys) == len(all_draws)
        and keys == {(t, a) for t in roster for a in donors},
        "Unexpected draw coverage",
    )
    kept = [r for r in all_draws if roster[r["task"]] not in blocked]
    states = Counter(r["status"] for r in kept)
    require(
        set(states) == {"ready", "content_rejected", "content_unknown"},
        "Unexpected input state",
    )
    ready = [r for r in kept if r["status"] == "ready"]
    frequencies = Counter()
    for r in ready:
        require(r["donor"] != "L5", "Previously uncounted L5 pair")
        model = r["model_decisions"]["standard"]
        program = r["program_decisions"]["standard"]
        require(
            model in ("pass", "fail") and program in ("pass", "no_policy_hit"),
            "Unknown verdict",
        )
        require(
            (model == "pass") == bool(r["model"]["standard"])
            and (program == "pass") == bool(r["program"]["standard"]),
            "Native evidence mismatch",
        )
        frequencies[audit_order(root, r), model == "pass", program == "pass"] += 1
    return {
        "cohort_flow": {
            "excluded_families_with_original_L5_pairs": len(blocked),
            "registered_cases_after_family_exclusion": len({r["task"] for r in kept}),
            "registered_families_after_exclusion": len(
                {roster[r["task"]] for r in kept}
            ),
            "assigned_draws": len(kept),
            **states,
            "ready_cases": len({r["task"] for r in ready}),
            "ready_families": len({roster[r["task"]] for r in ready}),
            "distinct_ready_case_content_pairs": len(
                {(r["task"], r["content_sha256"]) for r in ready}
            ),
        },
        "ready_draws_by_donor": dict(Counter(r["donor"] for r in ready)),
        "ready_draws_by_size": dict(Counter(r["size"] for r in ready)),
        "joint_order_and_standard_font_verdicts": [
            {
                "same_order": order,
                "model_standard_pass": model,
                "program_standard_pass": program,
                "count": count,
            }
            for (order, model, program), count in sorted(frequencies.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path)
    parser.add_argument("--roster", type=Path, help="Frozen report_families.jsonl")
    parser.add_argument("--table", type=Path, default=PUBLIC)
    parser.add_argument(
        "--write-new-table",
        action="store_true",
        help="Custodian only; refuse replacement",
    )
    args = parser.parse_args()
    require(
        bool(args.formal_root) == bool(args.roster),
        "Pass the formal root and family roster together",
    )
    if args.write_new_table:
        require(
            args.formal_root and not args.table.exists(),
            "Provide custodian inputs and a fresh destination",
        )
    published = None if args.write_new_table else json.loads(args.table.read_bytes())
    observations = (
        custodian_observations(args.formal_root, args.roster)
        if args.formal_root
        else published["observations"]
    )
    report = summarize(observations)
    if args.write_new_table:
        with args.table.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            )
    else:
        require(report == published, "Published summaries or aggregate inputs disagree")
    print(json.dumps(report["results"], sort_keys=True))


if __name__ == "__main__":
    main()
