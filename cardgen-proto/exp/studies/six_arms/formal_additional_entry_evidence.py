"""Reconcile archived necessary-entry receipts with the earlier numeric/action union."""

import argparse
import itertools
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms import formal_delivery_evidence_union as prior
from six_arms import required_entry_bounds as entries

TABLE = prior.TABLE.with_name("formal_additional_entry_evidence.json")
PRIOR_TABLE_HASH = "22a3d8467ed3f5a5662315bbf2c583a2789c4ab2c2e5f9fdbf2550801954c79e"
DIRECT = {"explicit_open", "required_entry_absent"}
CONDITIONAL = "stronger_task_than_open"


def unrelated_entry(payload, target):
    """The two other kinds of published entry in the archived prerequisite cases."""
    args = payload.get("args", {})
    if target == "Clock":
        return (
            payload.get("call") == "clickToDeeplink"
            and args.get("intentName") == "Health"
            and args.get("uri") == "huaweischeme://healthapp/router/sleepDetail"
        )
    return (
        target == "Music"
        and payload.get("call") == "clickToIntent"
        and args.get("intentName") == "SetSettingSwitch"
        and args.get("params", {}).get("appBundleName") == "com.huawei.hmos.settings"
        and args.get("params", {}).get("itemName") == "bluetooth"
    )


def accounts_for_entries(native, recorded, scope):
    """Conservative for these original artifacts. An unexamined route stays unresolved."""
    operations = [json.loads(line) for line in native.splitlines()]
    expected = ("createSurface", "updateComponents", "updateDataModel")
    if len(operations) != len(expected) or any(
        set(row) != {"version", op} for op, row in zip(expected, operations)
    ):
        return False
    surface, tree, data = (r[k] for k, r in zip(expected, operations))
    if (
        set(surface) != {"surfaceId", "catalogId"}
        or set(tree) != {"surfaceId", "root", "components"}
        or set(data) != {"surfaceId", "value", "path"}
        or not surface["surfaceId"] == tree["surfaceId"] == data["surfaceId"]
    ):
        return False

    callbacks = {}
    for node in tree["components"]:
        # Closed over the observed native record formats. A new widget/property can
        # introduce another entry and therefore cannot establish an absence here.
        if node["component"] not in {"Text", "Button", "Row", "Column"} or set(node) - {
            "id",
            "component",
            "children",
            "content",
            "label",
            "styles",
            "itemMargin",
            "onClick",
        }:
            return False
        plain = {k: v for k, v in node.items() if k != "onClick"}
        if any(
            k.startswith("on")
            or k
            in {
                "call",
                "event",
                "action",
                "actions",
                "handler",
                "gesture",
                "url",
                "href",
            }
            for k in entries.walk_keys(plain)
        ):
            return False
        if node["component"] == "Button" or "onClick" in node:
            actions = node.get("onClick", [])
            if len(actions) != 1 or node["id"] in callbacks:
                return False
            callbacks[node["id"]] = actions[0]

    if len(recorded) != len(callbacks) or callbacks != {
        r["target_id"]: r["payload"] for r in recorded
    }:
        return False
    if scope == "required_entry_absent":
        return not callbacks
    required = [r for r in recorded if r["request_scope"] == scope]
    targets = {r["payload"]["args"]["intentName"] for r in required}
    if len(targets) != 1:
        return False
    target = targets.pop()
    return all(
        r["request_scope"] == scope or unrelated_entry(r["payload"], target)
        for r in recorded
    )


def summarize(states, tasks, checkpoint):
    stats = entries.counts(states, tasks, checkpoint)
    arms = {
        arm: {
            "pass": row["confirmed_pass"],
            "fail": row["confirmed_fail"],
            "unknown": row["unknown"],
        }
        for arm, row in stats["arms"].items()
    }
    return {
        "arms": arms,
        "total": {s: sum(arm[s] for arm in arms.values()) for s in prior.STATES},
        "paired_bounds": {
            name.replace("_minus_", "-"): row["possible_paired_count_difference"]
            for name, row in stats["paired_bounds"].items()
        },
    }


def reconcile_states(states, tasks, checkpoint, categories, unresolved):
    added, overlap = {}, Counter()
    for (task, arm), scope in categories.items():
        if task not in tasks:
            continue
        state = states[task, arm, checkpoint]
        prior.require(
            arm in {"L5", "L6"} and scope in DIRECT | {CONDITIONAL}, "Unexpected entry"
        )
        if state == "fail":
            overlap[scope] += 1
        elif (task, arm) not in unresolved:
            prior.require(state == "unknown", "An entry contradicts an accepted seat")
            added[task, arm] = scope
    result = {
        "already_counted_by_scope": dict(sorted(overlap.items())),
        "new_by_scope": dict(sorted(Counter(added.values()).items())),
        "unresolved_additional_routes": sum(t in tasks for t, _ in unresolved),
    }
    scenarios = {}
    for label, scopes in [
        ("direct", DIRECT),
        ("including_failed_prerequisite", DIRECT | {CONDITIONAL}),
    ]:
        current = dict(states)
        new_tasks = set()
        for (task, arm), scope in added.items():
            if scope in scopes:
                current[task, arm, checkpoint] = "fail"
                new_tasks.add(task)
        result[label] = {
            **summarize(current, tasks, checkpoint),
            "additional_seats": sum(s in scopes for s in added.values()),
            "additional_tasks": len(new_tasks),
        }
        scenarios[label] = current
    return result, scenarios


def reconcile(states, tasks, checkpoint, categories, unresolved):
    result, _ = reconcile_states(states, tasks, checkpoint, categories, unresolved)
    return result


def checked_cohorts(root):
    # The earlier study checks each literal, original input, artifact and native receipt.
    published = json.loads(prior.bounds.verified(prior.TABLE, PRIOR_TABLE_HASH))
    prior.require(
        prior.audit(root) == published, "Earlier published union did not replay"
    )
    roster = entries.lines(root / "analysis/roster.jsonl", entries.ROSTER)
    tasks = {r["task_id"] for r in roster}
    core = {r["task_id"] for r in roster if r["included_in_217_sensitivity"]}
    grid, base = entries.original_grids(root, tasks)
    states, _, _ = entries.previous_required_entries(root, grid, base["explicit_clock"])
    numbers = json.loads(
        prior.bounds.verified(
            root / prior.NUM / "numeric_observations.private.json", prior.NUM_ROWS
        )
    )
    for row in numbers:
        if row["verdict"] != "prior_stage_rejection":
            key = (row["task"], row["arm"], row["checkpoint"])
            prior.require(states[key] == "unknown", "Numeric seat collides with action")
            states[key] = "fail"

    # This verifies original and packaged queries, registered actions, each cited
    # physical receipt, and equal source/image bytes at both checkpoints.
    categories, _ = entries.evidenced_entries(root, grid)
    buttons = defaultdict(list)
    for item in json.loads(
        prior.bounds.verified(
            root / entries.INVENTORY / "actions/verified_actions.private.json",
            entries.PROBES,
        )
    ):
        buttons[item["task"], item["arm"]].append(item)
    unresolved = set()
    for (task, arm), scope in categories.items():
        if all(states[task, arm, p] == "fail" for p in entries.POINTS):
            continue
        row = grid[task, arm, "after_common_repair"]
        native = prior.bounds.verified(
            root / row["provenance"]["artifact_ref"], row["artifact_sha256"]
        )
        if not accounts_for_entries(native, buttons[task, arm], scope):
            unresolved.add((task, arm))
    for sample, phase in itertools.product((tasks, core), entries.POINTS):
        key = f"{len(sample)}/{phase}"
        old = summarize(states, sample, phase)
        row = published["cohorts"][key]
        prior.require(
            old["arms"] == row["arms"]
            and old["total"] == row["total"]
            and old["paired_bounds"]
            == {k: v["net_bounds"] for k, v in row["paired"].items()},
            "Earlier per-arm/checkpoint denominator differs",
        )
        result, scenarios = reconcile_states(
            states, sample, phase, categories, unresolved
        )
        yield key, sample, phase, grid, result, scenarios


def audit(root):
    return {
        "schema": "formal-additional-entry-evidence-v1",
        "scope": "Post-hoc same-host evidence. Direct covers explicitly requested entrances absent or unsuccessfully opened. The sensitivity also counts refused prerequisite dispatches; playback and reminder creation were not exercised. Shared first/final artifacts reuse one observation.",
        "prior_aggregate_sha256": PRIOR_TABLE_HASH,
        "entry_receipts_sha256": entries.PROBES,
        "missing_entries_sha256": entries.ABSENT,
        "cohorts": {key: result for key, _, _, _, result, _ in checked_cohorts(root)},
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--formal-root", required=True, type=Path)
    cli.add_argument(
        "--output", type=Path, help="Create an anonymized table at a new path"
    )
    args = cli.parse_args()
    result = audit(args.formal_root)
    if args.output and not args.output.exists():
        with args.output.open("xb") as f:
            f.write(
                (
                    json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2)
                    + "\n"
                ).encode()
            )
    else:
        prior.require(
            result == json.loads((args.output or TABLE).read_bytes()),
            "Published result differs",
        )
    print(
        json.dumps(
            {k: r["direct"]["total"] for k, r in result["cohorts"].items()},
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
