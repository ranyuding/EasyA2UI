"""Freeze or run a development-only paired L4 geometry prompt sensitivity experiment."""

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

FREEZE = "7129a537a90d49aa6a9e3f5572d457f2d23fb1c11d7ab2e75d9355e8948b88ca"
SUMMARY = "75bf5a4e29e100acd8de681e787a2b9938283ec3f58109b826345fd87169322e"
ENGINE = "07d2247962292f25a153657e190d46f09ee3b5b5ba7983d65502e5147b5ad4fc"
TRANSPORT = "be70823a92dd057967a5649560507328f5f80427ed872fb7a552b65b8ec8dc8f"
SEED = 2026113017
ARMS = ("original", "corrected")
EDITS = (
    ('"id":"caption","component":"Text","styles":{"width":126,"height":', "23", "24"),
    ('"id":"value","component":"Text","styles":{"width":126,"height":', "34", "35"),
    ('"kind":"text","ref":"title","style":{"width":126,"height":', "23", "24"),
    ('"kind":"text","ref":"v","style":{"width":126,"height":', "34", "35"),
)


def check(ok, why):
    if not ok:
        raise ValueError(why)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def fixed(path, raw):
    if path.exists():
        check(path.read_bytes() == raw, "Immutable file differs")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(raw)


def read(path, expected=None):
    raw = path.read_bytes()
    if expected:
        check(sha(raw) == expected, "Source digest differs")
    return json.loads(raw)


def replace_heights(system, edits):
    changed = system
    for prefix, old, new in edits:
        check(
            changed.count(prefix + old + ",") == 1,
            "Expected exactly one anchored example height",
        )
        changed = changed.replace(prefix + old + ",", prefix + new + ",")
    differences = [
        (a, b) for a, b in zip(system.encode(), changed.encode(), strict=True) if a != b
    ]
    check(
        len(differences) == len(edits) and all(b == a + 1 for a, b in differences),
        "Unexpected modification outside the four individual digits",
    )
    return changed


def example(engine, changes):
    model = engine.model
    text = replace_heights(model._example_native(), changes)
    result = {"entry": {"status": "not_applicable"}}
    engine._finish(
        model.parse_output("one_shot", text, model._EXAMPLE_SOURCE),
        model._EXAMPLE_SOURCE,
        result,
    )
    return sorted((x["code"], x["excess"]) for x in result["exit"]["before"])


def design(dev, out, engine):
    run = dev / "runs/dev_v2"
    frozen = read(run / "freeze.json", FREEZE)
    check(
        all(sha(Path(p).read_bytes()) == h for p, h in frozen["dependencies"].items()),
        "Changed development implementation",
    )
    check(
        (
            frozen["model"],
            frozen["temperature"],
            frozen["thinking"],
            frozen["max_tokens"],
        )
        == ("deepseek-flash", 0, False, 8192),
        "Historical parameters differ",
    )
    rows = [
        r
        for r in read(dev / "results_v2/attempt_summary.json", SUMMARY)["rows"]
        if r["arm"] == "L4"
    ]
    check(
        len(rows) == len({r["task"] for r in rows}) == 10
        and [r["task"] for r in rows]
        == [task for task, arm in frozen["queue"] if arm == "L4"],
        "Assignment differs",
    )
    all_cases = []
    for row in rows:
        task = row["task"]
        folder = run / task / "L4"
        source = read(run / "sources" / (task + ".json"), frozen["source_hashes"][task])
        source_hash = sha((run / "sources" / (task + ".json")).read_bytes())
        case = {
            "task": task,
            "source_sha256": source_hash,
            "original_stages": row["stages_completed"],
            "v2_receipt_sha256": sha((folder / "receipt.json").read_bytes()),
        }
        check(
            source_hash == row["source_sha256"], "Source differs from original summary"
        )
        msg_file = folder / "geometry/messages.json"
        case["eligible"] = msg_file.exists()
        if msg_file.exists():
            c = read(folder / "content.json")
            tree = read(folder / "structure.json")
            original = read(msg_file)
            check(
                original == engine.model.build_messages("geometry", source, c, tree),
                "Original messages differ",
            )
            corrected = [
                dict(
                    original[0], content=replace_heights(original[0]["content"], EDITS)
                ),
                original[1].copy(),
            ]
            check(wire(original[1]) == wire(corrected[1]), "User message changed")
            case.update(
                original_messages_file=sha(msg_file.read_bytes()),
                messages_sha256=dict(
                    zip(ARMS, (sha(wire(v)) for v in (original, corrected)))
                ),
                user_sha256=sha(original[1]["content"].encode()),
                content_sha256=sha((folder / "content.json").read_bytes()),
                tree_sha256=sha((folder / "structure.json").read_bytes()),
                historical_raw_sha256=sha(
                    (folder / "geometry/response.txt").read_bytes()
                ),
                historical_call_sha256=sha(
                    (folder / "geometry/call.json").read_bytes()
                ),
            )
            for arm, messages in zip(ARMS, (original, corrected)):
                fixed(out / "messages" / task / (arm + ".json"), wire(messages))
        else:
            check(
                "structure" not in row["stages_completed"],
                "Unexplained missing geometry stage",
            )
        all_cases.append(case)
    eligible = [r for r in all_cases if r["eligible"]]
    rng = random.Random(SEED)
    rng.shuffle(eligible)
    first = ["original"] * ((len(eligible) + 1) // 2) + ["corrected"] * (
        len(eligible) // 2
    )
    rng.shuffle(first)
    schedule = [
        (r["task"], [a, next(b for b in ARMS if b != a)])
        for r, a in zip(eligible, first, strict=True)
    ]
    proof = {
        name: example(engine, edits)
        for name, edits in (
            ("original", ()),
            ("caption_only", EDITS[:1]),
            ("value_only", EDITS[1:2]),
            ("corrected", EDITS[:2]),
        )
    }
    check(
        [len(proof[k]) for k in proof] == [2, 1, 1, 0],
        "Example does not pass the minimality check",
    )
    return {
        "scope": "Post-hoc development-only sensitivity check, same source/content/tree, single draw/condition.",
        "seed": SEED,
        "model": "deepseek-flash",
        "temperature": 0,
        "thinking": False,
        "max_tokens": 8192,
        "budget": "one request per reached geometry branch per variant; no retries; stop on uncertain transport or 401/402",
        "endpoint": "First technical pass requires source and first reference geometry pass; terminal technical pass is accepted common exit. Retain stage failures and distinguish transport missing. No device or visual judgement.",
        "historical": "Replay prior geometry responses with the same parser, program theme/emit and common exit, separate from the concurrent pair.",
        "schema": "demo-height-paired-v1",
        "assigned": all_cases,
        "schedule": schedule,
        "example_geometry_before": proof,
        "development_freeze_sha256": FREEZE,
        "summary_sha256": SUMMARY,
        "dependencies": {
            "runner": sha(Path(__file__).read_bytes()),
            "stage_execution": ENGINE,
            "transport": TRANSPORT,
        },
    }


def score(engine, raw, source, c, tree):
    result = {"entry": {"status": "valid"}, "first_native": None, "final_native": None}
    try:
        for stage in ("geometry", "theme", "emit"):
            if stage != "geometry":
                raw = engine._program_wire(stage, c, tree, source)
            tree = engine.model.parse_output(stage, raw, source, content=c, tree=tree)
    except engine.STAGE_ERRORS as exc:
        return {
            "status": "stage_rejected",
            "failed_stage": stage,
            "error": str(exc),
            "first": False,
            "final": False,
        }
    engine._finish(tree, source, result)
    report = result["exit"]
    first_ok = (
        not result["first_native"]["checks"]["errors"]
        and report["status"] == "no_change"
    )
    if report["status"] == "unsupported":
        first_ok = None
    return {
        "status": result["status"],
        "failed_stage": result.get("failed_stage"),
        "first": first_ok,
        "final": None
        if result["status"] == "geometry_unknown"
        else result["status"] == "accepted",
        "source_errors": result["first_native"]["checks"]["errors"],
        "exit": report,
        "first_sha256": result["first_native"]["sha256"],
        "final_sha256": result["final_native"]["sha256"],
    }


def process(dev, out, engine, transport, plan, live):
    index = {r["task"]: r for r in plan["assigned"]}
    for task, arms in plan["schedule"]:
        folder = dev / "runs/dev_v2" / task / "L4"
        r = index[task]
        src = read(dev / "runs/dev_v2/sources" / (task + ".json"), r["source_sha256"])
        c = read(folder / "content.json", r["content_sha256"])
        tree = read(folder / "structure.json", r["tree_sha256"])
        for arm in ["historical", *arms]:
            branch = out / "runs" / task / arm
            if arm == "historical":
                raw = (folder / "geometry/response.txt").read_bytes()
                check(
                    sha(raw) == r["historical_raw_sha256"], "Original response differs"
                )
                response = raw.decode()
                receipt = read(
                    folder / "geometry/call.json", r["historical_call_sha256"]
                )
            else:
                msgs = read(
                    out / "messages" / task / (arm + ".json"), r["messages_sha256"][arm]
                )
                if live:
                    call = transport.make_caller(
                        branch,
                        transport.make_deepseek_issue(
                            env_var="FUSION_OFFICIAL_API_KEY"
                        ),
                    )
                    try:
                        got = call("geometry", msgs)
                    except transport.TransportUncertain as exc:
                        print(
                            "Stopped on uncertain or failed transport:",
                            exc.receipt.get("http_status"),
                            flush=True,
                        )
                        raise SystemExit(3) from None
                    response, receipt = got["raw"], got["receipt"]
                else:
                    calls = branch / "calls/geometry"
                    seal = read(calls / "seal.json")
                    check(
                        seal["state"] == "completed"
                        and seal["messages_sha256"] == sha(transport.wire(msgs)),
                        "Receipt does not match frozen request",
                    )
                    receipt = read(calls / "call.json", seal["receipt_sha256"])
                    raw = (calls / "response.txt").read_bytes()
                    check(sha(raw) == seal["raw_sha256"], "Sealed response differs")
                    response = raw.decode()
            outcome = score(engine, response, src, c, tree)
            fixed(
                branch / "evaluation.json",
                wire(
                    {
                        "outcome": outcome,
                        "receipt": receipt,
                        "raw_sha256": sha(response.encode()),
                    }
                ),
            )
            print(task, arm, outcome["status"], receipt.get("http_ms"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "verify"))
    parser.add_argument("--dev", type=Path, required=True)
    parser.add_argument("--custody", type=Path, required=True)
    args = parser.parse_args()
    dev, out = args.dev.resolve(), args.custody.resolve()
    staged = dev / "preregistration/staged_runner"
    for filename, h in (("stage_execution.py", ENGINE), ("transport.py", TRANSPORT)):
        check(sha((staged / filename).read_bytes()) == h, "Frozen runtime differs")
    sys.path.insert(0, str(staged))
    import stage_execution as engine
    import transport

    if args.mode == "prepare":
        out.mkdir(parents=True, exist_ok=False)
    plan = design(dev, out, engine)
    data = wire(plan)
    lock = out / "design.json"
    if args.mode == "prepare":
        fixed(lock, data)
        fixed(
            out / "freeze.json",
            wire(
                {
                    "utc": datetime.now(timezone.utc).isoformat(),
                    "design_sha256": sha(data),
                }
            ),
        )
        print("Frozen pre-run design:", sha(data), "eligible:", len(plan["schedule"]))
        return
    check(
        lock.read_bytes() == data
        and read(out / "freeze.json")["design_sha256"] == sha(data),
        "Design drift",
    )
    process(dev, out, engine, transport, plan, args.mode == "run")


if __name__ == "__main__":
    main()
