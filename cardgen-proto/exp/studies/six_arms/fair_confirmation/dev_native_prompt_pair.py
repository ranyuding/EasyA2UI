"""Contemporaneous prompt contrast on sealed, already exposed DEV10 stages only."""

import argparse
import json
from collections import Counter
from functools import partial
from pathlib import Path

from ..content_choice import transport
from ..portable_layout_engine import load_engine
from . import acceptance, dev_compatibility, dev_continue, dev_run, prompts, runner

BASE_PLAN = "637db591eaec8afae8c6016dca35d0d1e43ab238dc924f8806854264c864b626"
BASE_SUMMARIES = (
    "42983e5d11c60431551bab9461a170ca36b3c477793ffbade46c301be3e01f2f",
    "0ab8f951cd4b28976bab91ee6cf3c8fc5277216bc4ce88363e5d6a8e9a86f32d",
    "01b2d4b8b799b4591593e2cf28931619ca1b4759ad0f9742015467140ac28d6d",
)
VARIANTS = ("control", "native")
REQUIRE = dev_compatibility._verify


def read_json(path, pin=None):
    raw = path.read_bytes()
    REQUIRE(pin is None or transport.sha(raw) == pin, "Sealed DEV10 evidence changed")
    return json.loads(raw)


def original_seats(root):
    original = plan = read_json(root / "plan.json", BASE_PLAN)
    result = []
    folder = root
    for number, pin in enumerate(BASE_SUMMARIES):
        summary = read_json(folder / "summary.json", pin)
        REQUIRE(
            read_json(folder / "plan.json", summary["plan_sha256"]) == plan,
            "Different archived DEV10 queue",
        )
        if number < len(BASE_SUMMARIES) - 1:
            rows, suffix = dev_continue.remaining(folder, plan, pin)
            plan = {**plan, "queue": suffix}
        else:
            REQUIRE(
                summary["stop_reason"] is None
                and len(plan["queue"]) == summary["seats_observed"],
                "Incomplete DEV10 tail",
            )
            rows = dev_continue.read_seats(folder, plan["queue"], plan["roster"])
        result.extend(
            (case, row, folder / "seats" / case / row["arm"]) for case, row in rows
        )
        folder /= "unstarted_suffix"
    REQUIRE(
        [(case, row["arm"]) for case, row, _ in result]
        == list(map(tuple, original["queue"])),
        "Archived queue order changed",
    )
    return original, result


def original_prompt(folder, stage, receipt):
    directory = folder / "calls" / stage
    seal = read_json(directory / "seal.json")
    intent = read_json(directory / "intent.json")
    call = read_json(directory / "call.json", seal["receipt_sha256"])
    raw = (directory / "response.txt").read_bytes()
    REQUIRE(
        set(intent) <= set(seal)
        and all(seal[k] == v for k, v in intent.items())
        and intent["stage"] == call["stage"] == stage
        and seal["state"] == "completed"
        and transport.sha(raw) == seal["raw_sha256"]
        and receipt["wire_sha256"] == seal["raw_sha256"]
        and call["returned_model"] == call["requested_model"] == transport.MODEL
        and call["http_status"] == 200
        and call["physical_attempts"] == 1
        and call["finish_reason"] == "stop"
        and call["request_id"] == receipt["provider_receipt"],
        "Historical target call is not sealed to the stage",
    )
    messages = read_json(directory / "messages.json", intent["messages_sha256"])
    REQUIRE(
        runner.digest(messages) == receipt["prompt_sha256"],
        "Different historical target prompt",
    )
    return messages, seal


def register(engine, archive, baseline):
    original, rows = original_seats(baseline)
    _, cases, _, _, sources = dev_compatibility._load(archive)
    REQUIRE(
        set(sources) == set(original["roster"])
        and all(
            runner.digest(s) == original["roster"][k]["source_sha256"]
            for k, s in sources.items()
        ),
        "Different archived source set",
    )
    theme = prompts.load_theme_catalog(engine.program.EASY / "rules/themes.json")
    targets, omitted, seen = [], Counter(), Counter()
    for index, (case, row, folder) in enumerate(rows, 1):
        arm = row["arm"]
        if arm not in ("L1", "L2"):
            continue
        stage = "one_shot" if arm == "L1" else "emit"
        kind = cases[case]["type"]
        old = next((s for s in row["stages"] if s["stage"] == stage), None)
        if old is None:
            REQUIRE(
                arm == "L2"
                and row["failed_stage"] == "theme"
                and not (folder / "calls" / stage).exists(),
                "Unexpected unobserved target",
            )
            omitted[kind] += 1
            continue
        baseline_messages, seal = original_prompt(folder, stage, old)
        prefix = "本次输入："
        user = baseline_messages[1]["content"]
        REQUIRE(user.startswith(prefix), "Missing sealed study input")
        payload = json.loads(user[len(prefix) :])
        content, prior = payload.get("content"), payload.get("tree")
        source = sources[case]
        REQUIRE(
            runner.digest(
                [
                    prompts.stage_source(stage, source),
                    prompts.stage_content(content),
                    prior,
                ]
            )
            == old["stage_input_sha256"],
            "Historical target input differs",
        )
        pair = {
            name: prompts.build_messages(
                engine.model,
                stage,
                source,
                content,
                prior,
                theme_catalog=theme,
                native_alignment=name == "native",
            )
            for name in VARIANTS
        }
        REQUIRE(
            transport.wire(pair["control"]) == transport.wire(baseline_messages)
            and pair["native"][1] == pair["control"][1]
            and pair["native"][0] != pair["control"][0],
            "Prompt contrast changed more than the registered system message",
        )
        orders = VARIANTS if seen[arm] % 2 == 0 else VARIANTS[::-1]
        seen[arm] += 1
        targets.append(
            {
                "index": index,
                "arm": arm,
                "stage": stage,
                "kind": kind,
                "source": source,
                "content": content,
                "prior": prior,
                "messages": pair,
                "order": orders,
                "old_raw_sha256": seal["raw_sha256"],
                "old_call_sha256": seal["receipt_sha256"],
            }
        )
    REQUIRE(
        seen == {"L1": 10, "L2": 8} and omitted == {"historical": 2},
        "Unexpected matched development denominator",
    )
    plan = {
        "purpose": "matched_development_native_prompt_diagnostic_not_heldout",
        "native_alignment": True,
        "baseline_plan": BASE_PLAN,
        "baseline_summaries": BASE_SUMMARIES,
        "L2_unreached_theme_stops": dict(omitted),
        "provider": {
            "api": transport.API,
            "model": transport.MODEL,
            "temperature": 0,
            "thinking": False,
            "max_tokens": 8192,
            "attempts": 1,
        },
        "max_initial_intents": 2 * len(targets),
        "targets": [
            {
                key: t[key]
                for key in (
                    "index",
                    "arm",
                    "stage",
                    "kind",
                    "order",
                    "old_raw_sha256",
                    "old_call_sha256",
                )
            }
            | {
                "source_sha256": runner.digest(t["source"]),
                "prior_sha256": runner.digest([t["content"], t["prior"]]),
                "prompt_sha256": {
                    k: transport.sha(transport.wire(v))
                    for k, v in t["messages"].items()
                },
            }
            for t in targets
        ],
    }
    from .formal_prepare import implementation_signature

    plan["implementation_sha256"] = implementation_signature(engine)
    plan["registry_implementation_sha256"] = dev_run.sha(Path(__file__))
    return plan, targets


def evaluate(engine, target, wire):
    stage, source, content, prior = (
        target[k] for k in ("stage", "source", "content", "prior")
    )
    parse = partial(prompts.parse_output, engine.model)
    try:
        product = parse(stage, wire, source, content=content, tree=prior)
    except (ValueError, TypeError, KeyError, IndexError):
        return {"status": "stage_rejected", "parsed": False}
    rows = product[1]["updateComponents"]["components"]
    row_enums = Counter(
        str(node.get("styles", {}).get("alignItems", "missing"))
        for node in rows
        if node.get("component") == "Row" and isinstance(node.get("styles"), dict)
    )
    check = acceptance.check_stage(
        engine, stage, product, source, content=content, prior=prior, parse_output=parse
    )
    result = {
        "status": "contract_" + check["status"],
        "parsed": True,
        "row_enums": row_enums,
        "contract": check,
    }
    if check["status"] == "pass":
        finish = {"entry": {"status": "not_attempted"}}
        engine._finish(product, source, finish)
        result.update(
            status=finish["status"],
            first_native_sha256=finish["first_native"]["sha256"],
            final_native_sha256=finish["final_native"]["sha256"],
            exit=finish["exit"],
        )
    return result


def dispatch(engine, plan, targets, root):
    (root / "seats").mkdir(exist_ok=False)
    issue = transport.make_deepseek_issue()
    rows, stop = [], None
    seen_requests = set()
    for t in targets:
        for variant in t["order"]:
            base = root / "seats" / f"{t['index']:02d}" / variant
            call = transport.make_caller(base, issue)
            try:
                reply = call(t["stage"], t["messages"][variant])
            except transport.TransportUncertain as exc:
                receipt = exc.receipt or {}
                stop = {
                    "http_status": receipt.get("http_status"),
                    "reason": receipt.get("error_class"),
                }
                assessment = {"status": "transport_unconfirmed"}
            else:
                receipt = reply["receipt"]
                request = receipt["request_id"]
                REQUIRE(
                    request not in seen_requests
                    and receipt["returned_model"] == transport.MODEL,
                    "Unexpected duplicate response or model",
                )
                seen_requests.add(request)
                assessment = evaluate(engine, t, reply["raw"])
            row = {key: t[key] for key in ("index", "arm", "stage", "kind")} | {
                "variant": variant,
                "assessment": assessment,
                "http_ms": receipt.get("http_ms"),
                "usage": receipt.get("usage"),
            }
            dev_run.write_new(base / "result.json", row)
            rows.append(row)
            if stop is not None:
                break
        if stop is not None:
            break
    result = {
        "assigned": plan["max_initial_intents"],
        "accounted": len(rows),
        "stop": stop,
        "rows": rows,
    }
    dev_run.write_new(root / "summary.json", result)
    return {key: result[key] for key in ("assigned", "accounted", "stop")}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("prepare", "run"))
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--baseline", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--plan-sha")
    args = cli.parse_args()
    engine = load_engine(native_alignment=True)
    archive, baseline, root = (
        p.resolve() for p in (args.archive, args.baseline, args.output)
    )
    REQUIRE(
        not any(
            root.is_relative_to(p)
            for p in (archive, baseline, Path(__file__).resolve().parents[5])
        ),
        "Use a separate private development output",
    )
    plan, targets = register(engine, archive, baseline)
    plan_path = root / "plan.json"
    if args.command == "prepare":
        root.mkdir(parents=True, exist_ok=False)
        dev_run.write_new(plan_path, plan)
        result = {
            "plan_sha256": dev_run.sha(plan_path),
            "assigned": plan["max_initial_intents"],
        }
    else:
        REQUIRE(
            dev_run.sha(plan_path) == args.plan_sha
            and plan_path.read_bytes() == transport.wire(plan),
            "Registered plan differs",
        )
        result = dispatch(engine, plan, targets, root)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
