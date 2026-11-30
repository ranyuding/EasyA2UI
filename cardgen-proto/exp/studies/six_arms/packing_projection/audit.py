"""Check whether the frozen common leaf language can encode the development fillings.

Run from exp/studies with python -B -m six_arms.packing_projection.audit BATCH NEW_OUTPUT.
Reads the historical offline compiler and runner. Only aggregate.json is exportable.
"""

import argparse
import copy
import json
import sys
from collections import Counter
from pathlib import Path

from six_arms import dev10_packing_supplement as sealed
from six_arms import portable_packing
from six_arms import portable_packing_fidelity as semantic


def wire(tree):
    return json.dumps(
        tree, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def container(kind, children):
    return children[0] if len(children) == 1 else {"kind": kind, "children": children}


def projection(option, native, content):
    """Read actual native groups. Collapse captions and expand joined text only in the diagnostic."""
    tree = native[1]["updateComponents"]
    nodes = {n["id"]: n for n in tree["components"]}
    parent = {child: n["id"] for n in nodes.values() for child in n.get("children", [])}
    replacements = {}
    blockers = Counter()

    def chain(key):
        yield key
        while key in parent:
            key = parent[key]
            yield key

    def text_leaves(key):
        node = nodes[key]
        if node["component"] in {"Text", "Button"} and node.get(
            "content", node.get("label", "")
        ) not in ("", "\u200b"):
            yield key
        for child in node.get("children", []):
            yield from text_leaves(child)

    def place(hosts, refs, kind):
        common = next(
            key
            for key in chain(hosts[0])
            if all(key in chain(host) for host in hosts[1:])
        )
        covered = [leaf for host in hosts for leaf in text_leaves(host)]
        sealed.check(
            sorted(covered) == sorted(text_leaves(common))
            and common not in replacements,
            "Unassigned text inside selected host, or overlapping assignment",
        )
        if len(refs) == 1 and len(covered) > 1:
            blockers["one_ref_needs_separate_text_leaves"] += 1
        elif len(refs) > 1 and len(covered) == 1:
            blockers["multiple_refs_need_one_text_leaf"] += 1
        else:
            sealed.check(
                len(refs) == len(covered) == 1, "Unclassified text/field relation"
            )
        leaves = [{"kind": kind, "ref": ref} for ref in refs]
        # The coarse control places joined facts next to each other. This creates
        # separate Text leaves and retains their individual bindings. It cannot
        # reproduce shaping and wrapping in one joined native Text.
        replacements[common] = container("row", leaves)

    place([option["title_component"]], ["title"], "text")
    for group in option["atomic_groups"]:
        place(group["components"], group["facts"], "text")
    for ref, host in option["actions"].items():
        place([host], [ref], "button")

    def reduce(key):
        if key in replacements:
            return replacements.pop(key)
        node = nodes[key]
        children = [reduce(n) for n in node.get("children", [])]
        sealed.check(
            node["component"] in {"Row", "Column"} and children,
            "Unmapped native component",
        )
        return container(node["component"].lower(), children)

    root = reduce(tree["root"])
    sealed.check(not replacements, "Nested assignments were dropped")
    demand = {
        "title",
        *(f["id"] for f in content["items"]),
        *(a["id"] for a in content["actions"]),
    }

    def refs(node):
        if "ref" in node:
            yield node["ref"]
        else:
            for child in node["children"]:
                yield from refs(child)

    sealed.check(
        Counter(refs(root)) == Counter(demand),
        "Projection lost or duplicated a frozen reference",
    )
    return {"root": root}, dict(blockers)


def check_types(stage, tree, content):
    entries, actions = stage._index(content)
    stage._check_tree(tree, entries, actions)
    # Three tempting encodings all violate the common input grammar.
    ids = [ref for ref in entries if ref != "title" and ref not in actions]
    for bad in (ids[0], "unregistered-projection-caption", ids[:2]):
        invalid = copy.deepcopy(tree)
        invalid["root"] = {
            "kind": "column",
            "children": [invalid["root"], {"kind": "text", "ref": bad}],
        }
        try:
            stage._check_tree(invalid, entries, actions)
        except ValueError:
            continue
        raise ValueError(
            "Frozen checker accepted a repeated, new or compound reference"
        )


def common_fit(pilot, tree, content, source):
    try:
        native = pilot.fit(tree, content, source)
    except ValueError as exc:
        return {"pass": False, "reason": str(exc)}
    return {"pass": True, "native_sha256": pilot.sha(pilot.native_bytes(native))}


def audit(batch):
    plan = sealed.read(
        batch / "planning/index.json", sealed.PINS["planning/index.json"]
    )
    checked = sealed.read(
        batch / "qa/four_arm_verified.private.json",
        "633308fc7aefd6589c8d8937d239edde601790ff9380ecc599e1df6fc9bc808b",
    )
    sys.path[:0] = [str(batch / "supplement_v2"), str(batch / "runtime")]
    import catalog14
    import pilot
    import run_comparison

    sealed.source_evidence(batch, plan, pilot.DEV, catalog14.CLOUD.parents[1])
    cases = []
    artifacts = {}
    stats = Counter()
    modes = Counter()
    reasons = Counter()
    strict_subset = Counter()
    attribution = Counter()
    for row, cert in zip(plan["rows"], checked["verified"], strict=True):
        task = row["task_id"]
        sealed.check(task == cert["task_id"], "Task order differs")
        original = cert["arms"]["L5c"]
        files = batch / "outputs" / task / "L5c"
        for name, pin in original["file_sha256"].items():
            sealed.check(
                sealed.sha(files / name) == pin, "Original L5c evidence differs"
            )
        previous = sealed.read(files / "result.json")
        content, source, strict, ch, sh = pilot.load_case(row)
        sealed.check(
            (strict, ch, sh)
            == (
                previous["strict_upstream"],
                previous["content_sha256"],
                previous["source_sha256"],
            ),
            "Original input differs",
        )
        menu = catalog14.build_menu(content, source)
        sealed.check(
            pilot.sha(pilot.wire([pilot.choice_desc(x) for x in menu]).encode())
            == previous["menu_sha256"],
            "Original menu differs",
        )
        baseline_trees = {wire(o["tree"]) for o in menu}
        baseline_fit = {
            wire(o["tree"]): common_fit(pilot, o["tree"], content, source) for o in menu
        }
        raw_hashes = {}
        for option in menu:
            expected = previous["trials"][option["id"]]
            try:
                native, _ = pilot.trial_option(option, content, source)
            except ValueError as exc:
                sealed.check(
                    not expected["pass"] and str(exc) == expected["reason"],
                    "Baseline rejection differs",
                )
            else:
                digest = pilot.sha(pilot.native_bytes(native))
                sealed.check(
                    expected["pass"] and digest == expected["artifact_sha256"],
                    "Baseline accepted artifact differs",
                )
                raw_hashes[option["id"]] = digest
        sealed.check(
            list(raw_hashes) == previous["feasible"]
            and bool(raw_hashes) == original["pass"],
            "Baseline feasible set differs",
        )
        if original["pass"]:
            sealed.check(
                raw_hashes[original["choice"]]
                == original["file_sha256"]["native.jsonl"],
                "Chosen baseline bytes differ",
            )
        stats["cases"] += 1
        stats["original_common_pass"] += bool(raw_hashes)
        stats["baseline_fills_replayed"] += len(menu)
        stats["baseline_feasible_fills"] += len(raw_hashes)

        records = []
        seen = {}
        for option in portable_packing.options(content, source, menu):
            result, raw = run_comparison.alternate_eval(option, content, source)
            sealed.check(raw is not None, "No native tree to inspect")
            native = [json.loads(line) for line in raw.splitlines() if line.strip()]
            local = semantic.check(content, source, option, native)
            sealed.check(
                local == result["local_fidelity"] and local["pass"],
                "Unverified commercial semantic assignment",
            )
            tree, blockers = projection(option, native, content)
            check_types(pilot.stage, tree, content)
            sealed.check(
                bool(blockers),
                "New fully atomic case requires exact native expression and geometry checks",
            )
            fingerprint = wire(tree)
            if fingerprint not in seen:
                seen[fingerprint] = baseline_fit.get(fingerprint) or common_fit(
                    pilot, tree, content, source
                )
            common = seen[fingerprint]
            record = {
                "variant": option["variant_id"],
                "skeleton": option["id"],
                "commercial_semantic": local["pass"],
                "commercial_pass": result["pass"],
                "commercial_native_sha256": pilot.sha(raw),
                "blockers": blockers,
                "field_topology": tree,
                "field_topology_already_in_menu": fingerprint in baseline_trees,
                "field_topology_fit": common,
                "conditional_accept": bool(result["pass"] and common["pass"]),
            }
            records.append(record)
            variant = option["variant_id"]
            mode = (
                "peer-values-pair"
                if variant.startswith("peer-values-pair-")
                else variant
            )
            modes[mode] += 1
            reasons.update(blockers.keys())
            stats["commercial_alternatives_passing"] += result["pass"]
            stats["projected_variants_passing_common_fit"] += common["pass"]
            stats["projected_variants_passing_both_checks"] += record[
                "conditional_accept"
            ]
        stats["cases_with_alternatives"] += bool(records)
        stats["variants"] += len(records)
        stats["distinct_projected_trees_within_case"] += len(seen)
        stats["projected_trees_already_in_menu"] += len(baseline_trees & set(seen))
        stats["additional_projected_trees_passing_fit"] += sum(
            seen[k]["pass"] for k in seen.keys() - baseline_trees
        )
        relaxed_pass = bool(raw_hashes) or any(r["conditional_accept"] for r in records)
        stats["case_pass_if_only_whole_field_topology_required"] += relaxed_pass
        retained = set(raw_hashes)
        if not retained:
            retained.update(r["skeleton"] for r in records if r["conditional_accept"])
        stats["multiple_feasible_skeletons_in_topology_control"] += len(retained) > 1
        if relaxed_pass and not raw_hashes:
            winners = [r for r in records if r["conditional_accept"]]
            for winner in winners:
                blob = pilot.native_bytes(
                    pilot.fit(winner["field_topology"], content, source)
                )
                digest = winner["field_topology_fit"]["native_sha256"]
                sealed.check(
                    pilot.sha(blob) == digest, "Diagnostic artifact replay differs"
                )
                name = f"case-{row['index']:02d}/{digest}.native.jsonl"
                artifacts[name] = blob
                winner["private_native_file"] = name
            prior = [r for r in baseline_fit.values() if r["pass"]]
            winner_hashes = {r["field_topology_fit"]["native_sha256"] for r in winners}
            prior_choices = {
                arm["file_sha256"].get("native.jsonl") for arm in cert["arms"].values()
            }
            attribution["added_cases"] += 1
            attribution["added_cases_already_passed_fit_on_old_menu"] += bool(prior)
            attribution["added_cases_reusing_an_old_menu_tree"] += any(
                r["field_topology_already_in_menu"] for r in winners
            )
            attribution["added_cases_matching_old_menu_fit_bytes"] += any(
                r["native_sha256"] in winner_hashes for r in prior
            )
            attribution["added_cases_matching_a_previous_four_arm_output"] += bool(
                winner_hashes & prior_choices
            )
            attribution["added_cases_with_a_legacy_commercial_width_rejection"] += any(
                r.get("reason", "").startswith("commercial_contract:")
                and "text width overflow" in r["reason"]
                for r in previous["trials"].values()
            )
        if strict:
            strict_subset["cases"] += 1
            strict_subset["original_common_pass"] += bool(raw_hashes)
            strict_subset["case_pass_if_only_whole_field_topology_required"] += (
                relaxed_pass
            )
        cases.append(
            {
                "ordinal": row["index"],
                "task": task,
                "size": content["size"],
                "strict_upstream": strict,
                "original_common_pass": original["pass"],
                "original_menu_common_fit": [
                    {
                        "id": o["id"],
                        "common_fit": baseline_fit[wire(o["tree"])],
                        "original_joint": previous["trials"][o["id"]],
                    }
                    for o in menu
                ],
                "content_sha256": ch,
                "source_sha256": sh,
                "alternatives": records,
            }
        )
    summary = {
        "scope": "Development only. Geometry, leaf identity, and handler checks use the frozen engines. No new model decision, device run or timing comparison.",
        "interpretation": "An observation with a leaf cardinality blocker cannot be transferred intact. The topology control collapses intra-field captions and substitutes a row of distinct fields for a compound Text; its screen is not the commercial screen.",
        "strict_common_pass": stats["original_common_pass"],
        "fully_representable_new_fills": sum(
            not variant["blockers"]
            for case in cases
            for variant in case["alternatives"]
        ),
        "complete_upstream_subset": dict(strict_subset),
        "attribution_of_conditional_increases": dict(attribution),
        "alternative_families": dict(modes),
        "blocking_features_in_variants": dict(reasons),
        "counts": dict(stats),
    }
    return summary, cases, artifacts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("new_output", type=Path)
    args = parser.parse_args()
    batch, out = args.batch.resolve(), args.new_output.resolve()
    sealed.check(
        not out.is_relative_to(batch),
        "Create the new evidence folder outside the frozen trial",
    )
    summary, records, artifacts = audit(batch)
    out.mkdir(parents=True, exist_ok=False)
    for name, blob in artifacts.items():
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
    for name, payload in (
        ("aggregate.json", summary),
        ("projection.private.json", records),
    ):
        (out / name).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(json.dumps(summary, indent=2))
