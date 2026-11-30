"""Compare choose-first and screen-first on a separately registered development cohort."""

import argparse
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from six_arms import commercial_skeleton_census as census
from six_arms import dev10_packing_supplement as frozen
from six_arms.formal_web_geometry import encode, write_once


def hashed(data):
    return sha256(data).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def seal(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    write_once(path, encode(value))


def timed(function, *args, **kwargs):
    start = perf_counter_ns()
    value = function(*args, **kwargs)
    return value, (perf_counter_ns() - start) / 1e6


def pick(messages, offered, request_store, pilot, acquire):
    """An identical selection prompt uses one durable service response across arms."""
    from transport import make_caller, make_deepseek_issue

    payload = pilot.wire(messages).encode()
    key = hashed(payload)
    dest = request_store / key
    if not acquire and not (dest / "calls/pick/seal.json").is_file():
        raise ValueError("Missing sealed selector reply in offline mode")
    call = make_caller(dest, make_deepseek_issue(env_var="FUSION_OFFICIAL_API_KEY"))
    answer = call("pick", messages)
    receipt = answer["receipt"]
    if not (
        receipt["http_status"] == 200
        and receipt["physical_attempts"] == 1
        and receipt["requested_model"] == receipt["returned_model"] == "deepseek-flash"
    ):
        raise ValueError("Unmatched selection provider receipt")
    try:
        obj = pilot.model._load(answer["raw"].strip())
    except ValueError:
        obj = None
    ids = {x["id"] for x in offered}
    selected = None
    if (
        isinstance(obj, dict)
        and set(obj) == {"id"}
        and isinstance(obj["id"], str)
        and obj["id"] in ids
    ):
        selected = obj["id"]
    return selected, {
        "request_sha": key,
        "response_sha": hashed(answer["raw"].encode()),
        "http_ms": receipt["http_ms"],
        "tokens": receipt["usage"]["total_tokens"],
    }


def candidates_for_pick(arm, menu, trials):
    if arm == "L5b":
        return list(menu)
    if arm != "L5c":
        raise ValueError("Unknown arm")
    passed = {t["id"] for t in trials if t["selected"] is not None}
    return [o for o in menu if o["id"] in passed]


def run_arm(arm, content, source, root, runtime, acquire):
    pilot, catalog = runtime
    menu, menu_ms = timed(catalog.build_menu, content, source)
    trials, screen_ms = [], 0.0
    if arm == "L5c":
        trials, screen_ms = timed(census.catalogue, menu, content, source)
    offered = candidates_for_pick(arm, menu, trials)
    selection, call = None, None
    if len(offered) == 1 and arm == "L5c":
        selection = offered[0]["id"]
    elif offered:
        msg = [
            {"role": "system", "content": pilot.PICK},
            {
                "role": "user",
                "content": pilot.wire(
                    {
                        "content": content,
                        "choices": [pilot.choice_desc(o) for o in offered],
                    }
                ),
            },
        ]
        selection, call = pick(msg, offered, root / "requests", pilot, acquire)
    if arm == "L5b" and selection is not None:
        trials, screen_ms = timed(
            census.catalogue, menu, content, source, only=selection
        )
    selected = next(
        (t for t in trials if t["id"] == selection and t["selected"] is not None), None
    )
    conditions = {}
    for t in trials:
        conditions[t["id"]] = [
            {
                key: a[key]
                for key in (
                    "filling",
                    "passed",
                    "native_sha256",
                    "rows_sha256",
                    "missing_arguments",
                    "compiler_invocations",
                    "errors",
                )
            }
            for a in t["trials"]
        ]
    raw = selected["raw"] if selected else None
    return {
        "eligible": [o["id"] for o in menu],
        "offered": [o["id"] for o in offered],
        "selection": selection,
        "call": call,
        "checks": conditions,
        "pass": selected is not None,
        "all_action_parameters": selected is not None
        and not selected["trials"][-1]["missing_arguments"],
        "artifact_sha": hashed(raw) if raw is not None else None,
        "local_ms": menu_ms + screen_ms,
        "layout_ms": menu_ms + screen_ms + (call["http_ms"] if call else 0.0),
    }, raw


def binding_runtime(old):
    sys.path[:0] = [str(old / "runtime"), str(old / "supplement_v2")]
    import catalog14
    import pilot

    frozen.source_evidence(
        old,
        frozen.read(old / "planning/index.json", frozen.PINS["planning/index.json"]),
        pilot.DEV,
        catalog14.CLOUD.parents[1],
    )
    return pilot, catalog14


def paircheck(left, right):
    if left["eligible"] != right["eligible"] or not set(right["offered"]).issubset(
        left["eligible"]
    ):
        raise ValueError("Inputs or menu differ")
    for name, tests in left["checks"].items():
        if tests != right["checks"][name]:
            raise ValueError("Policies received different per-skeleton adjudication")
    if (
        left["selection"] == right["selection"]
        and left["artifact_sha"] != right["artifact_sha"]
    ):
        raise ValueError("Matching choices did not produce matching bytes")


def summarize(rows):
    both = [r for r in rows if "L5b" in r]
    arms = {}
    calls = {}
    for arm in ("L5b", "L5c"):
        observed = [r[arm] for r in both]
        service = [a["call"] for a in observed if a["call"]]
        for c in service:
            key = c["request_sha"]
            if key in calls and c != calls[key]:
                raise ValueError("Shared request has conflicting receipts")
            calls[key] = c
        arms[arm] = {
            "layout_pass": sum(a["pass"] for a in observed),
            "layout_pass_with_action_arguments": sum(
                a["all_action_parameters"] for a in observed
            ),
            "strict_plan_and_layout_pass": sum(
                r["strict"] and r[arm]["pass"] for r in both
            ),
            "selection_requests_logical": len(service),
            "local_ms_p50_among_entered": median(a["local_ms"] for a in observed)
            if observed
            else None,
            "layout_ms_p50_among_entered": median(a["layout_ms"] for a in observed)
            if observed
            else None,
            "layout_ms_p50_on_both_pass": median(
                r[arm]["layout_ms"]
                for r in both
                if r["L5b"]["pass"] and r["L5c"]["pass"]
            )
            if any(r["L5b"]["pass"] and r["L5c"]["pass"] for r in both)
            else None,
            "logical_selector_tokens": sum(c["tokens"] for c in service),
            "compiler_invocations": sum(
                t["compiler_invocations"]
                for a in observed
                for ts in a["checks"].values()
                for t in ts
            ),
        }
    bins = Counter((r["L5b"]["pass"], r["L5c"]["pass"]) for r in both)
    return {
        "assigned": len(rows),
        "entered_layout": len(both),
        "strict_plans": sum(r["strict"] for r in both),
        "upstream_failed": len(rows) - len(both),
        "arms": arms,
        "paired_pass": {
            "both": bins[True, True],
            "L5b_only": bins[True, False],
            "L5c_only": bins[False, True],
            "neither_after_planning": bins[False, False],
        },
        "feasible_menu_counts": dict(
            sorted(Counter(len(r["L5c"]["offered"]) for r in both).items())
        ),
        "selector_physical_requests": len(calls),
        "selector_physical_tokens": sum(c["tokens"] for c in calls.values()),
        "same_artifact_among_both_pass": sum(
            r["L5b"]["pass"] and r["L5b"]["artifact_sha"] == r["L5c"]["artifact_sha"]
            for r in both
        ),
    }


def execute(upstream, old, mode):
    root = upstream / "layout_pair"
    registration = upstream / "registration.private.json"
    rows = load(registration)["cases"]
    ids = [r["task_id"] for r in rows]
    if (
        not ids
        or len(ids) != len(set(ids))
        or not all(re.fullmatch(r"T-[0-9a-f]{16}", i) for i in ids)
    ):
        raise ValueError("Invalid development registration")
    runtime = binding_runtime(old)
    reg = {
        "upstream_registration_sha": hashed(registration.read_bytes()),
        "algorithm": hashed(Path(__file__).read_bytes()),
        "adjudicator": hashed(Path(census.__file__).read_bytes()),
        "original_code": frozen.TRIAL_SHA,
        "stages": frozen.STAGED_SHA,
        "compiler_tree": frozen.VENDOR_TREE_SHA,
        "ids": ids,
        "policy": "Each skeleton independently tries its default then registered alternatives. Alternate arm order by registration position. Reuse byte-identical choice requests. Leave failed plans in the assigned denominator. Measure local menu and trials plus metered selection service latency. No gold, repairs, or human votes.",
    }
    if mode == "register":
        seal(root / "registration.json", reg)
        return
    if load(root / "registration.json") != reg:
        raise ValueError("Post-registration implementation or roster changed")
    summary = load(upstream / "summary.private.json")
    if (
        summary["registration_sha256"] != reg["upstream_registration_sha"]
        or [v["task_id"] for v in summary["cases"]] != ids
    ):
        raise ValueError("Upstream receipts do not match registered cases")
    # Warm only module imports, using the original pilot. New cases never warm either policy.
    pilot, cat = runtime
    warm = pilot.read(old / "planning/index.json")["rows"][0]
    c, s, *_ = pilot.load_case(warm)
    census.catalogue(cat.build_menu(c, s), c, s)
    results = []
    for idx, source_record in enumerate(summary["cases"]):
        task = source_record["task_id"]
        case = upstream / "cases" / task
        folder = root / task
        out = folder / "result.json"
        proof = {"plan_state": source_record["state"]}
        if source_record["state"] != "unexecuted":
            proof["planner_receipt_sha"] = hashed((case / "receipt.json").read_bytes())
            if proof["planner_receipt_sha"] != source_record["receipt_sha256"]:
                raise ValueError("Unmatched planner receipt")
        share = case / "shared"
        if source_record["state"] in {"strict", "conditional"}:
            for name, field in (
                ("content.json", "content_sha256"),
                ("selected_source.json", "selected_source_sha256"),
                ("plan_audit.json", "audit_sha256"),
            ):
                proof[name] = hashed((share / name).read_bytes())
                if proof[name] != source_record[field]:
                    raise ValueError("Shared planner output differs from its receipt")
        if out.exists():
            r = load(out)
            if r["proof"] != proof:
                raise ValueError("Planner source changed")
        else:
            if mode != "run":
                raise ValueError("Missing terminal layout result")
            r = {"proof": proof, "strict": False}
            if "content.json" in proof:
                c, s = (
                    load(share / "content.json"),
                    load(share / "selected_source.json"),
                )
                r["strict"] = load(share / "plan_audit.json")["strict"]
                for arm in ("L5b", "L5c") if idx % 2 == 0 else ("L5c", "L5b"):
                    r[arm], raw = run_arm(arm, c, s, root, runtime, True)
                    if raw is not None:
                        folder.mkdir(parents=True, exist_ok=True)
                        write_once(folder / (arm + ".jsonl"), raw)
            seal(out, r)
        if "L5b" in r:
            paircheck(r["L5b"], r["L5c"])
            for arm in ("L5b", "L5c"):
                a = r[arm]
                if mode == "check":
                    replay, _ = run_arm(
                        arm,
                        load(share / "content.json"),
                        load(share / "selected_source.json"),
                        root,
                        runtime,
                        False,
                    )
                    if any(
                        value != a[key]
                        for key, value in replay.items()
                        if key not in {"local_ms", "layout_ms"}
                    ):
                        raise ValueError(
                            "Offline adjudication or sealed model choice differs"
                        )
                    if a["local_ms"] < 0 or a["layout_ms"] != a["local_ms"] + (
                        a["call"]["http_ms"] if a["call"] else 0.0
                    ):
                        raise ValueError("Recorded layout latency does not reconcile")
                if (
                    a["pass"]
                    and hashed((folder / (arm + ".jsonl")).read_bytes())
                    != a["artifact_sha"]
                ):
                    raise ValueError("Archived card differs")
        results.append(r)
    result = summarize(results)
    seal(root / "aggregate.json", result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("upstream", type=Path)
    cli.add_argument("old", type=Path)
    cli.add_argument("mode", choices=["register", "run", "check"])
    args = cli.parse_args()
    execute(args.upstream.resolve(), args.old.resolve(), args.mode)
