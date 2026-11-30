"""Register then run the finite grouped-tree development diagnostic. No model or device calls."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import dev8_grouped_counterfactual_trees as family
from six_arms.fixed_content_repeats import check
from six_arms.formal_web_geometry import encode, write_once
from six_arms.paired_delivery_bounds import verified

BASE = "3242ae93677e4fadc0e140104bfe2a6a131f21af7419089087459be334714636"
ROOT = Path(__file__).resolve().parents[4] / "paper/out/tables"
TABLE = ROOT / "dev8_grouped_counterfactual_results.json"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def observations(vault):
    prior = vault / "dev8_common_geometry_20261130"
    reg = json.loads(verified(prior / "registration-v2.private.json", BASE))
    sys.path.insert(0, str(vault / "layout_4arm_dev10_20261130/runtime"))
    import pilot

    for module in (
        pilot,
        pilot.stage,
        pilot.engine,
        pilot.engine.trial,
        pilot.emit_fidelity,
    ):
        verified(Path(module.__file__), reg["source_pins"][module.__name__])
    return prior, reg, pilot


def shared(vault, case):
    folder = (
        vault / "dev_generalization_7p0_20261130/cases" / case["task_id"] / "shared"
    )
    return [
        json.loads(verified(folder / n, case[k]))
        for n, k in (
            ("content.json", "content_sha256"),
            ("selected_source.json", "selected_source_sha256"),
        )
    ]


def as_plan(candidates):
    return [
        {
            "tree_sha256": sha(family.encode_tree(r["tree"])),
            "policy_count": r["policy_count"],
            "first_policy": r["first_policy"],
        }
        for r in candidates
    ]


def register(vault):
    prior, reg, pilot = observations(vault)
    data = {
        "schema": "dev8-grouped-counterfactual-registration-v1",
        "registered_after": "Eight common L5/L6 and default-menu results were already observed.",
        "base_registration_sha256": BASE,
        "source_pins": reg["source_pins"],
        "additional_renderer_pins": {
            p.name: sha(p.read_bytes()) for p in pilot.stage.DEPENDENCIES
        },
        "family_source_sha256": sha(Path(family.__file__).read_bytes()),
        "driver_source_sha256": sha(Path(__file__).read_bytes()),
        "policies_per_case": sum(1 for _ in family.policies()),
        "family": "One uniform policy per card: primary and support flow jointly (four run widths), or form role bands/columns (four widths per role). Action cluster below or trailing its own entity. Six layouts of the ordered entities. Title above or left. Ordered groups and ties retain first appearance, and no entity can be split. All policies are evaluated after exact-tree deduplication. Every unique tree must preserve the frozen references and pass unchanged pilot.fit with standard font sizes. No hard prefilter, no repair or device execution.",
        "primary_analysis": "Among all eight prospective seats, count cards with at least one confirmed standard-font witness in this finite family; show the paired comparison with the six earlier dual failures. Negative means exhaustive only for this family and frozen renderer. Count structural coverage separately from visual quality or an actual selection policy.",
        "cases": [],
    }
    for i, case in enumerate(
        sorted(reg["cases"], key=lambda r: sha(r["task_id"].encode())), 1
    ):
        content, _ = shared(vault, case)
        candidates = family.enumerate_trees(content)
        manifest = as_plan(candidates)
        check(
            sum(c["policy_count"] for c in manifest) == data["policies_per_case"],
            "Unexamined policies",
        )
        proof = prior / "cases" / case["task_id"]
        data["cases"].append(
            {
                **{
                    k: case[k]
                    for k in (
                        "task_id",
                        "size",
                        "content_sha256",
                        "selected_source_sha256",
                    )
                },
                "case": f"C{i:02d}",
                "candidate_manifest_sha256": sha(encode(manifest)),
                "unique_trees": len(candidates),
                "baseline_result_sha256": {
                    arm: sha((proof / arm / "result.json").read_bytes())
                    for arm in ("L5", "L6", "DEFAULT14")
                },
            }
        )
    out = vault / "dev8_grouped_counterfactual_20261130"
    out.mkdir(exist_ok=True)
    write_once(out / "registration.private.json", encode(data))
    return data, out, pilot


def failed_kind(message):
    if message.startswith("standard_font_required"):
        return "requires_compact_font"
    if message.startswith("reference_capacity"):
        return "capacity"
    if message.startswith("fidelity:"):
        return "fidelity"
    return "other_gate"


def measure(vault, case, out, pilot):
    content, source = shared(vault, case)
    candidates = family.enumerate_trees(content)
    manifest = as_plan(candidates)
    check(
        sha(encode(manifest)) == case["candidate_manifest_sha256"],
        "Candidate family changed",
    )
    folder = out / case["case"]
    folder.mkdir(exist_ok=True)
    trace = []
    succeeded = []
    counts = Counter()
    canonical_before = encode([content, source])
    for candidate, meta in zip(candidates, manifest, strict=True):
        tree = candidate["tree"]
        family.verify_structure(content, tree)
        try:
            native = pilot.fit(tree, content, source)
        except ValueError as exc:
            outcome = failed_kind(str(exc))
            record = {**meta, "outcome": outcome, "error": str(exc)}
        else:
            raw = pilot.native_bytes(native)
            digest = sha(raw)
            artifacts = folder / "native"
            artifacts.mkdir(exist_ok=True)
            write_once(artifacts / (meta["tree_sha256"] + ".jsonl"), raw)
            record = {**meta, "outcome": "passed", "native_sha256": digest}
            succeeded.append(digest)
        check(
            sha(family.encode_tree(tree)) == meta["tree_sha256"],
            "Renderer mutated registered topology",
        )
        counts[record["outcome"]] += 1
        trace.append(record)
    check(encode([content, source]) == canonical_before, "Semantic input drifted")
    trace_path = folder / "trials.private.json"
    write_once(trace_path, encode(trace))
    prior = vault / "dev8_common_geometry_20261130/cases" / case["task_id"]
    old = {
        k: json.loads(verified(prior / k / "result.json", v))
        for k, v in case["baseline_result_sha256"].items()
    }
    row = {
        "case": case["case"],
        "size": case["size"],
        "baseline_L5": old["L5"]["passed"],
        "baseline_L6": old["L6"]["passed"],
        "baseline_default_tree_passes": sum(
            x["passed"] for x in old["DEFAULT14"]["trials"]
        ),
        "unique_grouped_trees": len(trace),
        "outcomes": dict(sorted(counts.items())),
        "distinct_passing_native": len(set(succeeded)),
    }
    return row, sha(trace_path.read_bytes())


def summarize(rows, policy_count):
    check(
        len(rows) == 8
        and len({r["case"] for r in rows}) == 8
        and Counter(r["size"] for r in rows) == {"2x2": 4, "2x4": 4},
        "Wrong cohort",
    )
    totals = Counter()
    check_bounds = Counter()
    for r in rows:
        check(
            sum(r["outcomes"].values()) == r["unique_grouped_trees"]
            and all(type(n) is int and n >= 0 for n in r["outcomes"].values()),
            "Candidate coverage differs",
        )
        passed = r["outcomes"].get("passed", 0)
        check(
            0
            <= r["distinct_passing_native"]
            <= passed
            <= r["unique_grouped_trees"]
            <= policy_count,
            "Invalid witness count",
        )
        has_witness = bool(passed)
        previous = r["baseline_L5"] or r["baseline_L6"]
        totals.update(r["outcomes"])
        check_bounds["case_witnesses"] += has_witness
        check_bounds["earlier_dual_failures"] += not previous
        check_bounds["new_witnesses_among_earlier_dual_failures"] += (
            has_witness and not previous
        )
        check_bounds["earlier_passing_cases_also_have_grouped_witness"] += (
            has_witness and previous
        )
        check_bounds["open_physical_feasibility_among_earlier_dual_failures"] += (
            not has_witness and not previous
        )
    return {
        "assigned": len(rows),
        "uniform_policies_per_case": policy_count,
        "unique_trees_evaluated": sum(totals.values()),
        "tree_outcomes": dict(sorted(totals.items())),
        **dict(check_bounds),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("register", "collect", "audit", "public"))
    cli.add_argument("--vault", type=Path)
    cli.add_argument("--registration-sha256")
    args = cli.parse_args()
    if args.mode == "public":
        result = json.loads(TABLE.read_bytes())
        check(
            result["summary"]
            == summarize(result["rows"], sum(1 for _ in family.policies())),
            "Public finite-family counts differ",
        )
        print(json.dumps(result["summary"], sort_keys=True))
        return
    data, out, pilot = register(args.vault)
    lock = sha((out / "registration.private.json").read_bytes())
    print(lock, flush=True)
    if args.mode == "register":
        return
    check(args.registration_sha256 == lock, "Register before scoring")
    rows = []
    trace_sha = {}
    for case in data["cases"]:
        row, digest = measure(args.vault, case, out, pilot)
        rows.append(row)
        trace_sha[case["case"]] = digest
    result = {
        "schema": "dev8-grouped-counterfactual-results-v1",
        "registration_sha256": lock,
        "rows": rows,
        "summary": summarize(rows, data["policies_per_case"]),
        "new_physical_calls": 0,
        "new_device_runs": 0,
        "scope": "Post-hoc feasibility witnesses under semantic conservation and the original common geometry gate. The same input was tested against all registered policies. A negative outcome applies only to these tree families on this renderer. No automatic choice policy, visual preference or device validation was tested.",
    }
    write_once(out / "evidence-index.private.json", encode(trace_sha))
    if args.mode == "collect":
        write_once(TABLE, encode(result))
    else:
        check(TABLE.read_bytes() == encode(result), "Published results differ")
    print(json.dumps(result["summary"], sort_keys=True))


if __name__ == "__main__":
    main()
