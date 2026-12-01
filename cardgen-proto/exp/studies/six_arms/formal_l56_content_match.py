"""Pair original L5 and L6 outcomes with exactly matching accepted content."""

import argparse
import json
from collections import Counter
from pathlib import Path

from . import formal_joint_delivery_tradeoff as tradeoff
from . import formal_stage_timing as timing
from .failure_modes import terminal_reason
from .fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
from .formal_input_gap_sensitivity import paired_resources
from .matched_content_repeats import VALID, verified_response
from .matched_structure_repeats import archived
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .web_geometry_inputs import MOMENTS, VIEWPORTS

ARMS = ("L5", "L6")
TABLE = tradeoff.exact.TABLES / "formal_l56_content_match.json"


def product(stage):
    if stage is None or stage["status"] != "completed":
        return None
    check(isinstance(stage["product"], dict), "Completed stage lacks a product")
    return digest(canonical(stage["product"]))


def contains_row(node):
    return node["kind"] == "row" or any(
        contains_row(child) for child in node.get("children", [])
    )


def project(batch, row, cost, artifacts):
    task, arm, proof = row["task_id"], row["arm"], row["provenance"]
    path = batch / proof["outcome_ref"]
    record = json.loads(verified(path, proof["outcome_sha256"]))
    run = record["execution"]
    check(
        (record["task"], record["arm"], record["plan_sha256"], run["arm"])
        == (task, arm, FORMAL_PLAN, arm)
        and digest(canonical(run))
        == record["execution_sha256"]
        == proof["execution_sha256"],
        "Original outcome is outside the paired seat",
    )
    for phase, name in MOMENTS.items():
        artifact = run[name]
        check(
            (artifact["sha256"] if artifact else None) == artifacts[task, arm, phase],
            "Different endpoint artifact",
        )
    measured = timing.project(record, cost, path.parent)
    prompt, response, request_id = verified_response(path.parent, run)
    stages = {s["stage"]: s for s in run["stages"]}
    content = product(stages["content"])
    if content is not None:
        check(
            response is not None
            and run["entry"]["status"] in VALID
            and "structure" in stages,
            "Structure did not receive accepted content",
        )
    else:
        check("structure" not in stages, "An unaccepted object reached structure")
    structure = product(stages.get("structure"))
    if structure is not None:
        step = stages["structure"]
        check(
            step["owner"] == ("model_free" if arm == "L5" else "program_route"),
            "Unexpected structure ownership",
        )
        if arm == "L5":
            archived(path.parent / "calls/structure", step)
    reason = "/".join(terminal_reason(run))
    known, missing = tradeoff.cost.usage(cost["calls"])
    return {
        "source": run["source_canonical_sha256"],
        "content_prompt": digest(prompt),
        "content_reply": digest(response) if response else None,
        "content_request": request_id,
        "content_state": stages["content"]["status"],
        "content": content,
        "structure": structure,
        "has_row": contains_row(stages["structure"]["product"]["root"])
        if structure is not None
        else None,
        "geometry": product(stages.get("geometry")),
        "terminal_reason": reason,
        "technical": tradeoff.cost.DECISION[measured["status"]],
        "clock": measured,
        "tokens": known["total_tokens"] if not missing else None,
    }


def identity(left, right, field):
    a, b = left[field], right[field]
    if a is None or b is None:
        return "unavailable"
    return "equal" if a == b else "different"


def paired_quality(tasks, states):
    pairs = Counter(f"{states[t, 'L5']}/{states[t, 'L6']}" for t in tasks)
    passed = {arm: sum(states[t, arm] == "pass" for t in tasks) for arm in ARMS}
    missing = {arm: sum(states[t, arm] == "missing" for t in tasks) for arm in ARMS}
    difference = passed["L5"] - passed["L6"]
    return {
        "confirmed_pass": passed,
        "pair_states_L5_then_L6": dict(sorted(pairs.items())),
        "L5_minus_L6_tasks": difference,
        "L5_minus_L6_missingness_bounds_tasks": [
            difference - missing["L6"],
            difference + missing["L5"],
        ],
    }


def compare(tasks, rows, joint, roster):
    tech = {(t, a): rows[t, a]["technical"] for t in tasks for a in ARMS}
    content = {
        (t, a): joint[t, a, tradeoff.FINAL]["content"] for t in tasks for a in ARMS
    }
    buttons = {
        (t, a): joint[t, a, tradeoff.FINAL]["joint"] for t in tasks for a in ARMS
    }
    timings = timing.adjacent(*({t: rows[t, a]["clock"] for t in tasks} for a in ARMS))
    stopped = {}
    row_patterns = {}
    for arm, other in (("L5", "L6"), ("L6", "L5")):
        stopped[f"{arm}_pass_{other}_not_pass"] = dict(
            sorted(
                Counter(
                    rows[t, other]["terminal_reason"]
                    for t in tasks
                    if tech[t, arm] == "pass" and tech[t, other] != "pass"
                ).items()
            )
        )
        row_patterns[f"{arm}_pass_{other}_fail"] = dict(
            sorted(
                Counter(
                    f"{rows[t, 'L5']['has_row']}/{rows[t, 'L6']['has_row']}"
                    for t in tasks
                    if tech[t, arm] == "pass" and tech[t, other] == "fail"
                ).items()
            )
        )
    return {
        "tasks": len(tasks),
        "families": len({roster[t]["family"] for t in tasks}),
        "technical": paired_quality(tasks, tech),
        "three_item": paired_quality(tasks, content),
        "four_item": paired_quality(tasks, buttons),
        "structure_wall_ms_L6_minus_L5_when_both_reached": timings["structure"][
            "both_reached_right_minus_left_ms"
        ],
        "geometry_wall_ms_L6_minus_L5_when_both_completed": timings["geometry"][
            "both_completed_right_minus_left_ms"
        ],
        "elapsed_and_metered_savings_L6": paired_resources(
            tasks,
            {(t, a): rows[t, a]["clock"] for t in tasks for a in ARMS},
            {(t, a): rows[t, a]["tokens"] for t in tasks for a in ARMS},
            "L5",
            "L6",
        ),
        "reasons_when_only_one_technology_pass_confirmed": stopped,
        "tree_contains_row_on_technical_disagreement_L5_then_L6": row_patterns,
    }


def build(batch, vault):
    exact = tradeoff.exact
    published = json.loads(
        verified(exact.TABLES / "formal_content_button_exact.json", tradeoff.EXACT_SHA)
    )
    published_cost = json.loads(
        verified(exact.TABLES / "six_arm_cost_frontier.json", tradeoff.COST_SHA)
    )
    roster, artifacts, joint, _ = exact.joined_decisions(batch, vault)
    check(
        exact.decision_digest(artifacts, joint)
        == published["private_seat_decisions_sha256"],
        "Earlier joint scoring changed",
    )
    times = tradeoff.signed_times(batch, artifacts)
    tradeoff.cost_panel(roster, joint, times, published_cost)
    rows = {}
    for obs in timing.read_lines(batch / timing.INDEX, timing.PINS["observations"]):
        key = obs["task_id"], obs["arm"]
        if key[1] not in ARMS or obs["checkpoint"] != "raw_first":
            continue
        check(key not in rows, "Repeated original observation")
        rows[key] = project(batch, obs, times[key], artifacts)
    check(
        rows.keys() == {(task, arm) for task in roster for arm in ARMS},
        "Incomplete L5 and L6 roster",
    )
    request_ids = [
        r["content_request"] for r in rows.values() if r["content_request"] is not None
    ]
    check(
        len(set(request_ids)) == len(request_ids), "A physical content reply was reused"
    )
    sizes = {
        case["id"]: case["size"]
        for case in json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))[
            "assignment"
        ]["cases"]
    }
    check(
        sizes.keys() == roster.keys() and set(sizes.values()) == set(VIEWPORTS),
        "Wrong requested-size roster",
    )
    content_states, content_groups, tree_groups = Counter(), {}, {}
    equal_reply = matching_same_tree_geometry = matching_same_tree_cards = 0
    for task in roster:
        l5, l6 = (rows[task, arm] for arm in ARMS)
        check(
            l5["source"] == l6["source"]
            and l5["content_prompt"] == l6["content_prompt"],
            "The two first prompts do not match",
        )
        equal_reply += identity(l5, l6, "content_reply") == "equal"
        content_states[f"{l5['content_state']}/{l6['content_state']}"] += 1
        state = identity(l5, l6, "content")
        content_groups.setdefault(state, []).append(task)
        if state != "equal":
            continue
        tree = identity(l5, l6, "structure")
        tree_groups.setdefault(tree, []).append(task)
        if tree == "equal":
            matching_same_tree_geometry += identity(l5, l6, "geometry") == "equal"
            a, b = (artifacts[task, arm, tradeoff.FINAL] for arm in ARMS)
            matching_same_tree_cards += a is not None and a == b
    return {
        "scope": "Retrospective original L5/L6 paired execution. Compare canonical accepted content products without reordering arrays or dropping fields. Eligibility never uses terminal success. No content or structure is regenerated.",
        "limits": "An exact content pair is a selected subgroup, not a randomized or forced-content arm. L5 can still read the full original source and candidate context and chooses its own tree. The program L6 router sees accepted content. Stage wall includes callback overhead. The three- and four-item proxies are separate from the complete-delivery endpoint.",
        "assigned_tasks": len(roster),
        "identical_original_content_prompts": len(roster),
        "distinct_received_content_requests": len(request_ids),
        "byte_identical_nonempty_content_replies": equal_reply,
        "content_stage_pair_states_L5_then_L6": dict(sorted(content_states.items())),
        "content_identity": {
            state: compare(tasks, rows, joint, roster)
            for state, tasks in sorted(content_groups.items())
        },
        "structure_identity_within_equal_content": {
            state: compare(tasks, rows, joint, roster)
            for state, tasks in sorted(tree_groups.items())
        },
        "equal_content_by_requested_size": {
            size: compare(
                [t for t in content_groups["equal"] if sizes[t] == size],
                rows,
                joint,
                roster,
            )
            for size in VIEWPORTS
        },
        "equal_content_original_sources": compare(
            [
                t
                for t in content_groups["equal"]
                if roster[t]["included_in_217_sensitivity"]
            ],
            rows,
            joint,
            roster,
        ),
        "exact_content_and_structure": {
            "equal_geometry_products": matching_same_tree_geometry,
            "equal_nonempty_final_artifacts": matching_same_tree_cards,
        },
        "source_sha256": {
            "formal_plan": FORMAL_PLAN,
            "outcome_index": timing.PINS["observations"],
            "joint_scores": tradeoff.EXACT_SHA,
            "resource_table": tradeoff.COST_SHA,
            **tradeoff.native.SOURCE,
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "vault"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    batch, vault = args.batch.resolve(), args.vault.resolve()
    out = args.out.resolve() if args.out else None
    if out is not None and (out.parent.parent != vault or out.is_relative_to(batch)):
        parser.error("Use a separate output subdirectory in custody")
    result = build(batch, vault)
    if out:
        save_once(out, result)
    else:
        check(
            result == json.loads(TABLE.read_bytes()), "Published content match differs"
        )
    print(
        json.dumps(
            {label: row["tasks"] for label, row in result["content_identity"].items()}
        )
    )
