"""Offline, aggregate-only accounting for the eight registered development transfers."""

import argparse
import json
import math
from hashlib import sha256
from pathlib import Path
from statistics import median

from six_arms.fixed_content_repeats import canonical, check
from six_arms.packing_projection.dev_transfer import paircheck, summarize
from six_arms.paired_delivery_bounds import verified

UPSTREAM = "f6d19fdce3092bc63668d71b865b94e3e39924309d08e2ebdad152d635719dde"
DOWNSTREAM = "b89cd87380b3e09aacdb17db5d40d528edee386da0be8b44a7231cbfa86416c4"
ARMS = ("L5b", "L5c")
METERS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)
TABLE = (
    Path(__file__).resolve().parents[5] / "paper/out/tables/dev_transfer_evidence.json"
)


def sha(blob):
    return sha256(blob).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def metering(usage):
    vals = {k: usage[k] for k in METERS}
    check(all(type(v) is int and v >= 0 for v in vals.values()), "Invalid token meter")
    check(
        vals["prompt_tokens"] + vals["completion_tokens"] == vals["total_tokens"]
        and vals["prompt_cache_hit_tokens"] + vals["prompt_cache_miss_tokens"]
        == vals["prompt_tokens"]
        and usage["prompt_tokens_details"]["cached_tokens"]
        == vals["prompt_cache_hit_tokens"],
        "Token identities differ",
    )
    return vals


def clock(values):
    # Very small strata. Expose the actual range and the median without tail or population inference.
    values = list(values)
    check(all(math.isfinite(x) for x in values), "Invalid elapsed clock")
    return (
        {
            "n": len(values),
            "min": round(min(values), 3),
            "median": round(median(values), 3),
            "max": round(max(values), 3),
        }
        if values
        else {"n": 0, "min": None, "median": None, "max": None}
    )


def pointer(obj, path):
    for part in path[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    return obj


def handler_refs(obj):
    import re

    if isinstance(obj, list):
        for value in obj:
            yield from handler_refs(value)
    elif isinstance(obj, dict):
        if isinstance(obj.get("path"), str) and obj["path"].startswith("/"):
            yield obj["path"]
        for value in obj.values():
            yield from handler_refs(value)
    elif isinstance(obj, str):
        yield from re.findall(r"\$\{(/[^}]+)\}", obj)


def verify_plan(wire, response, shared, source, audit, state, intake):
    check(response["name"] == "submit_card_plan", "Unexpected semantic output")
    a = response["arguments"]
    check(
        set(a) == {"domain", "title", "preferences", "facts", "actions", "missing"}
        and set(shared)
        == {"domain", "title", "preferences", "size", "items", "actions"}
        and all(
            shared[k] == a[k] for k in ("title", "domain", "preferences", "actions")
        )
        and shared["size"] == wire["request"]["size"] == intake["size"]
        and a["missing"] == audit["missing"],
        "Shared plan changed",
    )
    selected = {f["id"]: f for f in wire["fields"]}
    available = {f["path"]: f for f in intake["candidate_fields"]}
    check(
        [f["path"] for f in selected.values()]
        == [f["path"] for f in available.values() if f["display_candidate"]]
        and all(
            f["has_sample"]
            and canonical(f["value"]) == canonical(available[f["path"]]["value"])
            for f in selected.values()
        ),
        "Display inventory or sample changed",
    )
    paths = []
    owner_missing = 0
    for i, (f, item) in enumerate(zip(a["facts"], shared["items"], strict=True), 1):
        check(bool(f["ref"]) != bool(f["literal"]), "A fact needs exactly one source")
        rebuilt = {"id": f"f{i}", "entity": f["entity"], "role": f["role"]}
        if f["ref"]:
            original = selected[f["ref"]]
            rebuilt.update(path=original["path"], text=str(original["value"]))
            paths.append(original["path"])
        else:
            check(
                any(
                    f["literal"] in str(v)
                    for k, v in wire["request"].items()
                    if k != "size"
                ),
                "Unattributed static fact",
            )
            rebuilt["text"] = f["literal"]
        rebuilt.update({k: f[k] for k in ("label", "unit") if f[k]})
        check(
            rebuilt == item
            and audit["priorities"][item["id"]] == f["priority"]
            and f["priority"] in ("must", "should")
            and f["role"] in ("primary", "support"),
            "Fact/owner changed",
        )
        owner_missing += not f["entity"].strip()
    check(
        paths == source["candidate_paths"] and len(paths) == len(set(paths)),
        "Selected paths differ",
    )
    acts = {v["id"]: v for v in wire["actions"]}
    actions = {v["id"]: acts[v["id"]]["handler"] for v in a["actions"]}
    check(
        actions == source["action_handlers"]
        and all(v["entity"].strip() for v in a["actions"])
        and source["candidate_actions"]
        == [{**acts[v["id"]], "label": v["label"]} for v in a["actions"]],
        "Wrong action owner/handler",
    )
    wanted = set(handler_refs(list(actions.values())))
    missing = {
        p for p in wanted if p not in available or available[p]["status"] != "available"
    }
    for p in (set(paths) | wanted) - missing:
        check(
            canonical(pointer(source["sample_data"], p))
            == canonical(available[p]["value"]),
            "Changed action or fact sample",
        )
    check(
        sorted(wanted) == audit["action_parameter_paths"]
        and sorted(missing) == audit["missing_action_parameter_paths"]
        and (state == "strict") == audit["strict"] == (owner_missing == 0),
        "Missing state differs",
    )
    return {
        "selected_facts": len(paths) + sum(bool(f["literal"]) for f in a["facts"]),
        "selected_actions": len(actions),
        "unselected_candidate_paths": len(selected) - len(paths),
        "omissions_declared_by_model": len(a["missing"]),
        "empty_fact_owners": owner_missing,
        "missing_selected_action_paths": len(missing),
    }


def planner_row(root, allocation, outcome, pool, reg):
    t = allocation["task_id"]
    folder = root / "cases" / t
    src = json.loads(
        verified(
            root / "runs/dev_v2/sources" / (t + ".json"), allocation["source_sha256"]
        )
    )
    request = json.loads(
        verified(folder / "request.json", allocation["request_sha256"])
    )
    wire = read(folder / "planner_input.json")
    check(
        [m["role"] for m in request["messages"]] == ["system", "user"]
        and sha(request["messages"][0]["content"].encode()) == reg["prompt_sha256"]
        and json.loads(request["messages"][1]["content"]) == wire
        and sha(canonical(request))
        == allocation["payload_sha"]
        == read(folder / "call_intent.json")["payload_sha"]
        and read(folder / "call_intent.json")["physical_attempt"] == 1,
        "Planner input or intent differs",
    )
    check(
        request["model"] == reg["model"]
        and request["temperature"] == 0
        and request["thinking"] == {"type": "disabled"}
        and request["stream"] is False
        and request["max_tokens"] == 8192
        and request["response_format"] == {"type": "json_object"},
        "Planner settings differ",
    )
    check(
        wire["request"]
        == {
            k: pool["raw_content"][k]
            for k in ("userQuery", "originalQuery", "size", "title", "description")
            if k in pool["raw_content"]
        }
        and wire["actions"] == src["candidate_actions"]
        and src["candidate_paths"] == [f["path"] for f in wire["fields"]]
        and wire["data_capabilities"] == pool["raw_content"]["candidateDataBindings"],
        "Different planning source",
    )
    receipt = json.loads(verified(folder / "receipt.json", outcome["receipt_sha256"]))
    check(
        receipt["status"] == outcome["http_status"] == 200
        and receipt["finish_reason"] == "stop"
        and receipt["return_model"] == receipt["model_requested"] == reg["model"]
        and receipt["usage"] == outcome["usage"]
        and receipt["wall_ms"] == outcome["wall_ms"] > 0,
        "Unmatched planner receipt",
    )
    original = json.loads((folder / "response.txt").read_bytes())
    check(original == read(folder / "response.json"), "Raw model reply differs")
    state = outcome["state"]
    # The registered run has a terminal response/plan for all eight; fail closed on any changed seat.
    check(
        state in {"strict", "conditional"}
        and receipt["content_ready"] == (state == "strict"),
        "Unverified plan",
    )
    vals = [
        json.loads(verified(folder / "shared" / (name + ".json"), outcome[field]))
        for name, field in (
            ("content", "content_sha256"),
            ("selected_source", "selected_source_sha256"),
            ("plan_audit", "audit_sha256"),
        )
    ]
    metrics = verify_plan(wire, original, *vals, state, pool)
    check(
        vals[-1]["missing"] == outcome["missing"]
        and vals[-1]["missing_action_parameter_paths"]
        == outcome["missing_action_parameter_paths"],
        "Planner completion ledger differs",
    )
    return {
        "size": pool["size"],
        "state": state,
        "tokens": metering(receipt["usage"]),
        "planner_ms": receipt["wall_ms"],
        "provider_id": receipt["response_id"],
        **metrics,
    }


def selector(root, call):
    folder = root / "requests" / call["request_sha"] / "calls/pick"
    seal = read(folder / "seal.json")
    check(
        all(seal[k] == v for k, v in read(folder / "intent.json").items())
        and seal["stage"] == "pick"
        and seal["state"] == "completed"
        and seal["messages_sha256"] == call["request_sha"]
        and seal["raw_sha256"] == call["response_sha"],
        "Incorrect selector seal",
    )
    verified(folder / "messages.json", seal["messages_sha256"])
    verified(folder / "response.txt", seal["raw_sha256"])
    receipt = json.loads(verified(folder / "call.json", seal["receipt_sha256"]))
    check(
        receipt["physical_attempts"] == 1
        and receipt["http_status"] == 200
        and receipt["requested_model"] == receipt["returned_model"] == "deepseek-flash"
        and receipt["http_ms"] == call["http_ms"]
        and receipt["usage"]["total_tokens"] == call["tokens"],
        "Selector cost differs",
    )
    return receipt["request_id"], metering(receipt["usage"])


def cell(rows):
    n = len(rows)
    return {
        "assigned": n,
        "strict_plans": sum(r["state"] == "strict" for r in rows),
        "declared_missing_cases": sum(
            bool(r["omissions_declared_by_model"]) for r in rows
        ),
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "selected_facts",
                "selected_actions",
                "unselected_candidate_paths",
                "omissions_declared_by_model",
                "empty_fact_owners",
                "missing_selected_action_paths",
            )
        },
        "shared_planner_ms": clock(r["planner_ms"] for r in rows),
        "paired_layout_pass": {
            "both": sum(all(r[a]["pass"] for a in ARMS) for r in rows),
            "L5b_only": sum(r["L5b"]["pass"] and not r["L5c"]["pass"] for r in rows),
            "L5c_only": sum(r["L5c"]["pass"] and not r["L5b"]["pass"] for r in rows),
            "neither": sum(not any(r[a]["pass"] for a in ARMS) for r in rows),
        },
        "paired_L5b_minus_L5c_layout_ms": clock(
            r["L5b"]["layout_ms"] - r["L5c"]["layout_ms"] for r in rows
        ),
        "arms": {
            a: {
                "pass_with_action_parameters": sum(
                    r[a]["all_action_parameters"] for r in rows
                ),
                "layout_ms": clock(r[a]["layout_ms"] for r in rows),
                "planner_plus_layout_ms": clock(
                    r["planner_ms"] + r[a]["layout_ms"] for r in rows
                ),
                "selector_calls_logical": sum(r[a]["call"] is not None for r in rows),
            }
            for a in ARMS
        },
    }


def compact(rows):
    result = cell(rows)
    return {
        k: result[k]
        for k in (
            "assigned",
            "strict_plans",
            "declared_missing_cases",
            "selected_facts",
            "selected_actions",
            "empty_fact_owners",
            "paired_layout_pass",
        )
    }


def menu_route(rows):
    routes = {}
    for r in rows:
        b, c = r["L5b"], r["L5c"]
        menu = len(b["eligible"])
        options = len(c["offered"])
        key = (menu, options)
        counts = routes.setdefault(
            key,
            {
                "tasks": 0,
                "L5b_logical_calls": 0,
                "L5c_logical_calls": 0,
                "both_pass": 0,
            },
        )
        counts["tasks"] += 1
        counts["L5b_logical_calls"] += int(b["call"] is not None)
        counts["L5c_logical_calls"] += int(c["call"] is not None)
        counts["both_pass"] += int(b["pass"] and c["pass"])
    return [
        {"initial_candidates": k[0], "feasible_candidates": k[1], **v}
        for k, v in sorted(routes.items())
    ]


def joint_failure_causes(rows):
    counts = {
        "both_failed": 0,
        "empty_initial_menu": 0,
        "nonempty_menu_exhausted": 0,
        "nonempty_cases_with_vertical_overflow": 0,
        "nonempty_cases_with_horizontal_overflow": 0,
        "nonempty_cases_with_button_label_limit": 0,
        "nonempty_cases_with_unclassified_error": 0,
        "nonempty_cases_without_diagnostic": 0,
    }
    for r in rows:
        if any(r[a]["pass"] for a in ARMS):
            continue
        counts["both_failed"] += 1
        c = r["L5c"]
        if not c["eligible"]:
            counts["empty_initial_menu"] += 1
            continue
        check(
            set(c["eligible"]) == set(c["checks"]) and not c["offered"],
            "Incomplete feasibility evidence",
        )
        counts["nonempty_menu_exhausted"] += 1
        labels = set()
        for attempts in c["checks"].values():
            for attempt in attempts:
                check(not attempt["passed"], "Successful candidate mislabeled")
                for error in attempt["errors"]:
                    if "vertical layout requires at least" in error:
                        labels.add("vertical_overflow")
                    elif "horizontal layout requires at least" in error:
                        labels.add("horizontal_overflow")
                    elif "Button.label must contain at most" in error:
                        labels.add("button_label_limit")
                    else:
                        labels.add("unclassified_error")
        for label in labels:
            counts["nonempty_cases_with_" + label] += 1
        counts["nonempty_cases_without_diagnostic"] += not labels
    return counts


def audit(root, intake):
    reg = json.loads(verified(root / "registration.private.json", UPSTREAM))
    down = root / "layout_pair"
    dreg = json.loads(verified(down / "registration.json", DOWNSTREAM))
    input_rows = [
        json.loads(line) for line in verified(intake, reg["intake_sha256"]).splitlines()
    ]
    pool = {r["task_id"]: r for r in input_rows}
    ordered = []
    for size in ("2x2", "2x4"):
        complete = [
            r
            for r in input_rows
            if r["size"] == size
            and all(
                f["status"] == "available"
                for f in r["candidate_fields"]
                if f["display_candidate"]
            )
        ]
        check(
            len(complete) == reg["eligible_by_size"][size], "Eligibility count differs"
        )
        ordered.extend(
            r["task_id"]
            for r in sorted(complete, key=lambda r: sha(r["task_id"].encode()))[:4]
        )
    summary = read(root / "summary.private.json")
    check(
        summary["registration_sha256"] == dreg["upstream_registration_sha"] == UPSTREAM
        and [r["task_id"] for r in summary["cases"]]
        == [r["task_id"] for r in reg["cases"]]
        == dreg["ids"]
        == ordered
        and len(ordered) == len(set(ordered)) == 8,
        "Selection postdates or differs from registration",
    )
    rows, layout_rows, selector_calls, ids, anchored_plans = [], [], {}, set(), []
    for plan, outcome in zip(reg["cases"], summary["cases"], strict=True):
        task = plan["task_id"]
        row = planner_row(root, plan, outcome, pool[task], reg)
        folder = root / "cases" / task
        anchored_plans.append(
            [
                sha((folder / name).read_bytes())
                for name in (
                    "request.json",
                    "call_intent.json",
                    "receipt.json",
                    "response.txt",
                    "response.json",
                    "shared/content.json",
                    "shared/selected_source.json",
                    "shared/plan_audit.json",
                )
            ]
        )
        ident = row["provider_id"]
        check(ident and ident not in ids, "Duplicate planner reply")
        ids.add(ident)
        layout = read(down / task / "result.json")
        proof = layout["proof"]
        check(
            proof["plan_state"] == row["state"]
            and layout["strict"] == (row["state"] == "strict")
            and all(
                proof[k] == outcome[v]
                for k, v in (
                    ("planner_receipt_sha", "receipt_sha256"),
                    ("content.json", "content_sha256"),
                    ("selected_source.json", "selected_source_sha256"),
                    ("plan_audit.json", "audit_sha256"),
                )
            ),
            "Layout arm received a different plan",
        )
        paircheck(layout["L5b"], layout["L5c"])
        for arm in ARMS:
            info = layout[arm]
            call = info["call"]
            check(
                info["local_ms"] >= 0
                and info["layout_ms"]
                == info["local_ms"] + (call["http_ms"] if call else 0.0),
                "Clock mismatch",
            )
            if info["pass"]:
                verified(down / task / (arm + ".jsonl"), info["artifact_sha"])
            if call and call["request_sha"] not in selector_calls:
                sid, use = selector(down, call)
                check(sid and sid not in ids, "Repeated physical request")
                ids.add(sid)
                selector_calls[call["request_sha"]] = use
            row[arm] = info
        rows.append(row)
        layout_rows.append(layout)
    downstream = read(down / "aggregate.json")
    check(
        json.loads(json.dumps(summarize(layout_rows))) == downstream,
        "Original downstream aggregate differs",
    )
    check(
        len(selector_calls) == downstream["selector_physical_requests"]
        and sum(v["total_tokens"] for v in selector_calls.values())
        == downstream["selector_physical_tokens"],
        "Physical selector totals differ",
    )

    def meter(values):
        return {k: sum(v[k] for v in values) for k in METERS}

    passed = [r for r in rows if all(r[a]["pass"] for a in ARMS)]
    return {
        "schema": "dev-transfer-input-output-evidence.v1",
        "registration_sha256": UPSTREAM,
        "layout_registration_sha256": DOWNSTREAM,
        "layout_aggregate_sha256": sha((down / "aggregate.json").read_bytes()),
        "planner_source_sha256": reg["planner_sha256"],
        "original_semantic_planner_sha256": reg["original_planner_sha256"],
        "aggregate_planner_input_receipt_output_sha256": sha(canonical(anchored_plans)),
        "system_prompt_sha256": reg["prompt_sha256"],
        "frozen_intake_sha256": reg["intake_sha256"],
        "eligible_development_pool": reg["eligible_by_size"],
        "assigned_families": len({r["family_id"] for r in reg["cases"]}),
        "denominator": "Four development requests per size had samples on all declared display paths. All eight are counted. This audit verifies receipts. Native first frames are examined separately. Semantic completeness has no independent rating.",
        "accounting": "Planner used once per task, shared by both policies. Count unique sealed selector requests once physically. End-to-end estimates add the recorded shared planning HTTP time and original logical layout time; missing entries are model-declared, not verified user omissions.",
        "planner_physical_requests": len(rows),
        "selector_physical_requests": len(selector_calls),
        "invoice_amount": None,
        "planner_physical_usage": meter([r["tokens"] for r in rows]),
        "selector_physical_usage": meter(list(selector_calls.values())),
        "all": cell(rows),
        "by_size": {
            s: cell([r for r in rows if r["size"] == s]) for s in ("2x2", "2x4")
        },
        "by_plan_state": {
            s: compact([r for r in rows if r["state"] == s])
            for s in sorted({r["state"] for r in rows})
        },
        "by_selected_content": {
            s: compact([r for r in rows if (r["selected_actions"] > 0) == has_action])
            for s, has_action in (("includes_action", True), ("no_action", False))
        },
        "menu_routes": menu_route(rows),
        "joint_failure_causes_all_recorded_fillings": joint_failure_causes(rows),
        "both_pass_timing": {
            "n": len(passed),
            "pair_difference_L5b_minus_L5c_ms": clock(
                r["L5b"]["layout_ms"] - r["L5c"]["layout_ms"] for r in passed
            ),
            "arms": {
                a: {
                    "layout_ms": clock(r[a]["layout_ms"] for r in passed),
                    "including_shared_planner_ms": clock(
                        r[a]["layout_ms"] + r["planner_ms"] for r in passed
                    ),
                }
                for a in ARMS
            },
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("intake", type=Path)
    parser.add_argument(
        "--output", type=Path, help="Default verifies the published table"
    )
    args = parser.parse_args()
    result = audit(args.experiment, args.intake)
    if args.output:
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        check(result == read(TABLE), "Published aggregate differs")
    print("Verified shared plans, selector receipts and both registered layout arms.")
