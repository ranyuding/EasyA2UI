"""Measure single-path offline updates separately from archived native first frames."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from . import formal_binding_value_mutations as mutation
from . import formal_selected_bindings as original
from . import native_text_audit, selected_bindings
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import verified
from .reference_content import surface_data

TABLE = original.TABLE.with_name("formal_binding_value_replay.json")
ORIGINAL_SHA = "0a0eac1749e2d59c95d88cd56485576e935f339e6dc9269ae560ad8b0129cd4b"
SCOPE = (
    "Frozen L2-L6 artifacts with accepted selected dynamic paths. Change one registered "
    "scalar at a time without changing the original graph, checking exact dependency "
    "changes and unchanged unrelated supported text. First-frame native text confirmation "
    "is a separate observation. No new same-mounted update was performed. L1 has no "
    "independently observed selected-path stage in the formal archive."
)
EXACT = "exact_change"


def unconfirmed_reasons(batch, observation, raw, missing, control_audit):
    if not missing:
        return Counter()
    if control_audit is None:
        return Counter({"no_capture": len(missing)})
    tree_sha = control_audit["layout_sha256_at_audit"]
    if not tree_sha:
        return Counter({"no_archived_tree": len(missing)})
    capture = observation["provenance"]["capture"]
    tree_path = (batch / capture["proof_ref"]).with_name("native-layout.json")
    tree = json.loads(verified(tree_path, tree_sha))
    seen = {
        node.get("attributes", {}).get("id") for node in native_text_audit.nodes(tree)
    }
    graph, _, _ = surface_data(raw)
    carriers = defaultdict(set)
    for node in graph["components"]:
        field = selected_bindings.TEXT_FIELDS.get(node["component"])
        if field:
            paths = selected_bindings._dependencies(node[field]) or set()
            for path in missing & paths:
                carriers[path].add(node["id"])
    return Counter(
        "no_same_id_in_tree"
        if carriers[path] and not carriers[path] & seen
        else "other_unconfirmed"
        for path in missing
    )


def summarize(counter):
    phases = {}
    for checkpoint in original.POINTS:
        arms = phases[checkpoint] = {}
        for arm in original.ARMS:
            table = counter[checkpoint, arm]
            arms[arm] = {
                "artifacts_with_selected_paths": table["artifacts"],
                "artifacts_with_all_offline_updates_exact": table["exact_artifacts"],
                "selected_path_count": table["paths"],
                "native_first_frame_confirmed_path_count": table["native"],
                "unconfirmed_native_paths_with_capture": table[
                    "unconfirmed_with_capture"
                ],
                "unconfirmed_native_paths_without_capture": table[
                    "unconfirmed_without_capture"
                ],
                "unconfirmed_native_by_reason": dict(
                    sorted(
                        (state.removeprefix("native/"), n)
                        for state, n in table.items()
                        if state.startswith("native/")
                    )
                ),
                "native_confirmed_and_offline_exact_count": table["both"],
                "offline_paths_by_status": dict(
                    sorted(
                        (state.removeprefix("state/"), n)
                        for state, n in table.items()
                        if state.startswith("state/")
                    )
                ),
            }
    return phases


def build(batch):
    history = json.loads(verified(original.TABLE, ORIGINAL_SHA))
    counter, cases = defaultdict(Counter), defaultdict(set)
    outcomes = {}

    def observe(observation, raw, samples, wanted, confirmed, control_audit):
        task, arm, phase = (
            observation["task_id"],
            observation["arm"],
            observation["checkpoint"],
        )
        sha = observation["artifact_sha256"]
        key = task, sha, wanted
        if key not in outcomes:
            outcomes[key] = mutation.evaluate(raw, samples, wanted)
        results = outcomes[key]
        check(
            results.keys() == wanted and confirmed <= wanted,
            "Selected paths or native observations differ",
        )
        table = counter[phase, arm]
        table["artifacts"] += 1
        table["paths"] += len(results)
        table["native"] += len(confirmed)
        capture_state = (
            "with_capture"
            if observation["provenance"]["capture"]
            else "without_capture"
        )
        table["unconfirmed_" + capture_state] += len(wanted - confirmed)
        for reason, count in unconfirmed_reasons(
            batch, observation, raw, wanted - confirmed, control_audit
        ).items():
            table["native/" + reason] += count
        exact = {path for path, status in results.items() if status == EXACT}
        table["both"] += len(exact & confirmed)
        table["exact_artifacts"] += exact == wanted
        table.update("state/" + status for status in results.values())
        cases[arm].add((task, sha))

    check(
        original.run(batch, observe_emitted=observe) == history,
        "The frozen selected-path table changed",
    )
    return {
        "scope": SCOPE,
        "source_sha256": {
            "selected_path_report": ORIGINAL_SHA,
            "native_text_audit": history["native_text_audit_sha256"],
        },
        "checkpoints": summarize(counter),
        "distinct_task_artifacts_across_checkpoints": {
            arm: len(cases[arm]) for arm in original.ARMS
        },
        "new_device_runs": 0,
        "new_model_requests": 0,
        "new_formal_binding_verdicts": 0,
    }


def verify_public(report, history):
    check(
        report["scope"] == SCOPE
        and report["source_sha256"]
        == {
            "selected_path_report": ORIGINAL_SHA,
            "native_text_audit": history["native_text_audit_sha256"],
        }
        and set(report["checkpoints"]) == set(original.POINTS)
        and set(report["distinct_task_artifacts_across_checkpoints"])
        == set(original.ARMS)
        and report["new_device_runs"]
        == report["new_model_requests"]
        == report["new_formal_binding_verdicts"]
        == 0,
        "Dynamic binding evidence scope differs",
    )
    for phase, arms in report["checkpoints"].items():
        check(set(arms) == set(original.ARMS), "Missing staged arm")
        for arm, row in arms.items():
            base = history["phases"][phase]["arms"][arm]["counts"]
            statuses = row["offline_paths_by_status"]
            exact = statuses.get(EXACT, 0)
            expected = base["selected_task_paths_with_artifact"]
            native = base["native_confirmed_task_paths"]
            check(
                row["artifacts_with_selected_paths"]
                == base["emitted_with_dynamic_paths"]
                and 0
                <= row["artifacts_with_all_offline_updates_exact"]
                <= row["artifacts_with_selected_paths"]
                and expected == row["selected_path_count"] == sum(statuses.values())
                and native == row["native_first_frame_confirmed_path_count"]
                and expected - native
                == row["unconfirmed_native_paths_with_capture"]
                + row["unconfirmed_native_paths_without_capture"]
                and row["unconfirmed_native_paths_without_capture"]
                == base.get("selected_task_paths_without_capture_on_emitted", 0)
                and expected - native
                == sum(row["unconfirmed_native_by_reason"].values())
                and row["unconfirmed_native_by_reason"].get("no_capture", 0)
                == row["unconfirmed_native_paths_without_capture"]
                and max(0, exact + native - expected)
                <= row["native_confirmed_and_offline_exact_count"]
                <= min(exact, native)
                and all(type(n) is int and n > 0 for n in statuses.values()),
                "Offline and native denominators do not reconcile",
            )
    for arm, unique in report["distinct_task_artifacts_across_checkpoints"].items():
        counts = [
            report["checkpoints"][p][arm]["artifacts_with_selected_paths"]
            for p in original.POINTS
        ]
        check(max(counts) <= unique <= sum(counts), "Invalid checkpoint deduplication")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    if args.emit_aggregate and args.formal_root is None:
        parser.error("Supply the original custody root for a replay")
    report = (
        build(args.formal_root.resolve())
        if args.formal_root
        else json.loads(TABLE.read_bytes())
    )
    verify_public(report, json.loads(verified(original.TABLE, ORIGINAL_SHA)))
    if args.emit_aggregate:
        print(json.dumps(report, indent=2, sort_keys=True))
    elif report != json.loads(TABLE.read_bytes()):
        raise SystemExit("Published binding report differs from the sealed archive")
    else:
        print(json.dumps(report["checkpoints"]["after_common_repair"], sort_keys=True))
