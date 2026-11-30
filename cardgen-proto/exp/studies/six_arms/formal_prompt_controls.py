"""Audit prompt material, common business input and tool availability in the formal run.

Custodian-side, offline. Only anonymous counts and an audit of the synthetic
instruction example leave the custody directory.
"""

import argparse
import ast
import inspect
import json
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms.fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
from six_arms.formal_stage_timing import INDEX
from six_arms.matched_structure_repeats import (
    load_batch,
    missing_prompt,
    received_reply,
)
from six_arms.native_repeated_facts import PINS
from six_arms.paired_delivery_bounds import verified
from six_arms.technical_yield import ARMS, read_lines

TABLE = (
    Path(__file__).resolve().parents[4] / "paper/out/tables/formal_prompt_controls.json"
)


def check_example(engine):
    """Score the exact shared worked example once with the formal output checks."""
    model = engine.model
    raw = model._example_native()
    source = model._EXAMPLE_SOURCE
    artifact = model.parse_output("one_shot", raw, source)
    result = {"entry": {"status": "not_applicable"}}
    engine._finish(artifact, source, result)
    report = result["exit"]
    nodes = artifact[1]["updateComponents"]["components"]
    leaves = [node for node in nodes if node["component"] in {"Text", "Button"}]
    return {
        "synthetic_business_examples": 1,
        "size": source["size"],
        "native_operations": len(artifact),
        "all_nodes_have_width_and_height": all(
            {"width", "height"} <= n["styles"].keys() for n in nodes
        ),
        "all_text_and_button_nodes_have_fontsize_lineheight_maxlines": all(
            {"fontSize", "lineHeight", "maxLines"} <= n["styles"].keys() for n in leaves
        ),
        "first_source_check_errors": result["first_native"]["checks"]["errors"],
        "first_geometry_violations": sorted(
            ({"code": v["code"], "excess": v["excess"]} for v in report["before"]),
            key=lambda r: (r["code"], r["excess"]),
        ),
        "final_geometry_violations": len(report["after"]),
        "common_exit_status": report["status"],
        "accepted_repair_round": report.get("accepted_round"),
    }


def tool_access(plan, program):
    """Inspect the pinned original sender and solver, not an installed API client."""
    dep = {Path(k).name: (Path(k), v) for k, v in plan["dependencies"].items()}
    transport = ast.parse(verified(*dep["transport.py"]).decode("utf-8-sig"))
    sender = next(
        n for n in transport.body if getattr(n, "name", None) == "make_deepseek_issue"
    )
    payloads = [
        n.value
        for n in ast.walk(sender)
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "payload" for t in n.targets)
    ]
    check(
        len(payloads) == 1 and isinstance(payloads[0], ast.Dict),
        "Transport body differs",
    )
    keys = sorted(key.value for key in payloads[0].keys)
    check(
        keys
        == ["max_tokens", "messages", "model", "stream", "temperature", "thinking"],
        "Formal transport field list differs",
    )
    geometry = inspect.getsource(program.program_geometry)
    check(
        "oracle = _measure()" in geometry
        and "oracle.text(" in geometry
        and "font.getlength(" in inspect.getsource(program._natural_width),
        "Original solver measurement path differs",
    )
    for font in (program.REGULAR, program.BOLD):
        check(font == dep[font.name][0], "Unregistered solver font")
    return {
        "provider_request_fields": keys,
        "model_font_measurement_tool_exposed": False,
        "program_geometry_uses_registered_regular_and_bold_font_measurement": True,
        "scope": "generation-time interfaces; separate from the common post-emission geometry check",
    }


def audit(root):
    root = Path(root)
    plan = json.loads(verified(root / "live/plan.json", FORMAL_PLAN))
    prep, plan_sha, package, cases = load_batch(root)
    check(plan_sha == FORMAL_PLAN, "Plan differs")
    model = prep.engine.model
    # Reconstruct the system text without any private business data. In
    # particular, test that each contains the same full worked example.
    systems = {
        phase: model.build_messages(
            phase,
            model._EXAMPLE_SOURCE,
            model._EXAMPLE_CONTENT,
            model._EXAMPLE_STRUCTURE,
        )[0]["content"]
        for phase in model.STAGES
    }
    common = systems["one_shot"].split("\n本次阶段：", 1)[0]
    check(
        common.startswith(model.SHARED_RULES)
        and common.endswith(model._example_native()),
        "Shared rules or native example differs",
    )
    for phase, system in systems.items():
        check(
            system.startswith(common) and system.count(model._example_native()) == 1,
            "Worked example differs",
        )
        intermediate = phase in {"content", "structure", "geometry", "theme"}
        check(
            ("\n同一示例在本阶段的输出：" in system) == intermediate,
            "Intermediate worked projection differs",
        )

    index = {
        (row["task_id"], row["arm"]): row["provenance"]
        for row in read_lines(root / INDEX, PINS["observations"])
        if row["checkpoint"] == "raw_first"
    }
    check(len(index) == len(cases) * len(ARMS), "Incomplete observation index")
    per_arm = {arm: defaultdict(Counter) for arm in ARMS}
    comparisons = defaultdict(Counter)
    paired = defaultdict(Counter)
    request_ids = set()
    source_checks = 0
    for case in cases:
        raw, registry = package(case["id"])
        prep.queue.ensure_identity(case, raw, registry)
        source = prep.engine.trial.source_for(json.loads(raw), registry["data_model"])
        same_task = defaultdict(dict)
        for arm in ARMS:
            proof = index.pop((case["id"], arm))
            path = root / proof["outcome_ref"]
            record = json.loads(verified(path, proof["outcome_sha256"]))
            run = record["execution"]
            check(
                record["task"] == case["id"]
                and record["arm"] == run["arm"] == arm
                and record["plan_sha256"] == plan_sha
                and record["execution_sha256"]
                == proof["execution_sha256"]
                == digest(canonical(run)),
                "Outcome binding differs",
            )
            previous_content = previous_tree = None
            for stage in run["stages"]:
                phase = stage["stage"]
                counter = per_arm[arm][phase]
                if stage["receipt"] is None:
                    check(
                        stage["owner"].startswith("program_")
                        and not stage.get("messages"),
                        "Unidentified stage owner",
                    )
                    counter["program_stages_reached"] += 1
                    continue
                folder = path.parent / "calls" / phase
                if stage["status"] == "callback_failed":
                    wire = missing_prompt(folder, stage)
                    counter["transport_unconfirmed"] += 1
                else:
                    reply = received_reply(folder, stage)
                    check(
                        reply.request_id not in request_ids, "Repeated provider receipt"
                    )
                    request_ids.add(reply.request_id)
                    wire = reply.prompt
                    counter["matched_provider_reply"] += 1
                intent = json.loads((folder / "intent.json").read_bytes())
                seal = json.loads((folder / "seal.json").read_bytes())
                check(
                    all(intent[k] == seal[k] for k in intent)
                    and digest(wire) == seal["messages_sha256"],
                    "Intent mismatch",
                )
                msgs = json.loads(wire)
                check(
                    [m["role"] for m in msgs] == ["system", "user"]
                    and msgs[0]["content"] == systems[phase],
                    "Unexpected system, roles or example",
                )
                user = msgs[1]["content"]
                prefix = "本次输入："
                check(user.startswith(prefix), "Missing business input envelope")
                data = json.loads(user[len(prefix) :])
                check(
                    data["source"] == source
                    and data.get("content") == previous_content
                    and data.get("tree") == previous_tree,
                    "Source or previous-stage state differs",
                )
                check(
                    msgs == model.build_messages(phase, **data_as_args(data)),
                    "Unexpected user message or reconstructed leaf list",
                )
                same_task[phase][arm] = digest(wire)
                counter["model_intents"] += 1
                source_checks += 1
                if stage["status"] == "completed":
                    if phase == "content":
                        previous_content = stage["product"]
                    elif phase in {"structure", "geometry", "theme"}:
                        previous_tree = stage["product"]
        for phase, arms in same_task.items():
            if len(arms) > 1:
                comparisons[phase]["tasks_with_two_or_more_intents"] += 1
                comparisons[phase]["all_reached_messages_byte_identical"] += int(
                    len(set(arms.values())) == 1
                )
            for left, right in combinations(sorted(arms), 2):
                counts = paired[phase, left, right]
                counts["both_reached"] += 1
                counts["messages_byte_identical"] += int(arms[left] == arms[right])
    check(not index, "Unmatched formal seats")
    return {
        "schema": "formal_prompt_controls.v1",
        "formal_plan_sha256": FORMAL_PLAN,
        "tasks": len(cases),
        "seats": len(cases) * len(ARMS),
        "intents_with_exact_frozen_system_and_user": source_checks,
        "intent_roles": ["system", "user"],
        "distinct_successful_provider_receipts": len(request_ids),
        "settings": plan["parameters"],
        "geometry_tool_access": tool_access(plan, prep.engine.program),
        "common_material_location": "embedded_in_system",
        "additional_projection_of_same_example": [
            "content",
            "structure",
            "geometry",
            "theme",
        ],
        "example": check_example(prep.engine),
        "by_arm_by_stage": per_arm,
        "within_task_same_stage": comparisons,
        "within_task_arm_pairs": [
            {"stage": phase, "left": left, "right": right, **counts}
            for (phase, left, right), counts in sorted(paired.items())
        ],
    }


def data_as_args(data):
    """The frozen builder derives required_leaf_refs from content."""
    return {k: data[k] for k in ("source", "content", "tree") if k in data}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal_root", type=Path)
    parser.add_argument(
        "--output", type=Path, help="Otherwise verify the published counts"
    )
    args = parser.parse_args()
    result = audit(args.formal_root)
    if args.output:
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        check(result == json.loads(TABLE.read_bytes()), "Published aggregate differs")
    print(
        f"Verified {result['seats']} seats and {result['intents_with_exact_frozen_system_and_user']} intents"
    )
