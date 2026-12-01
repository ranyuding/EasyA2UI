"""Execute the registered T08 pairs once, with sealed transport and common L1 checks."""

import argparse
import json
import os
import socket
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from . import format_ablation as controlled
from . import t08_formal_schedule as schedule
from . import t08_paired_format as pilot
from .fixed_content_repeats import artifact_hash, canonical, check, digest
from .formal_format_burden import wire_shape
from .matched_structure_repeats import load_batch
from .technical_yield import DECISION

REGISTRATION = "t08_formal_schedule_20261201/registration.private.json"
OUTPUT = "t08_formal_live_20261201"
STAGE = "one_shot"


def load(vault, batch, schedule_sha):
    lock = (vault / REGISTRATION).resolve()
    check(lock.is_relative_to(vault), "Registration must remain in custody")
    expected = json.loads(lock.read_bytes())
    check(digest(canonical(expected)) == schedule_sha, "Registration digest mismatch")
    current, _ = schedule.prepare(batch, vault)
    check(expected == current, "Registered order, prompts or dependencies differ")
    prep, plan_sha, package, roster = load_batch(batch)
    transport, model = prep.transport, prep.engine.model
    check(
        plan_sha == expected["formal_plan_sha256"]
        and (transport.API, transport.MODEL)
        == (pilot.PROFILE["url"], pilot.PROFILE["model"]),
        "Frozen source or provider changed",
    )
    tasks = {}
    for subject in roster:
        task = subject["id"]
        raw, registry = package(task)
        prep.queue.ensure_identity(subject, raw, registry)
        source = prep.engine.trial.source_for(json.loads(raw), registry["data_model"])
        prompts = {
            "direct": model.build_messages(STAGE, source),
            "controlled_text": controlled.build_messages(STAGE, source),
        }
        entry = expected["cases"][task]
        check(
            digest(canonical(source)) == entry["source_canonical_sha256"]
            and {k: digest(canonical(v)) for k, v in prompts.items()}
            == entry["prompt_sha256"],
            "Execution input or prompt differs from registration",
        )
        tasks[task] = (source, registry, prompts)
    binding = {
        "schema": "t08-formal-execution-v1",
        "schedule_sha256": schedule_sha,
        "runner_sha256": digest(Path(__file__).read_bytes()),
        "metric_code_sha256": digest(Path(pilot.__file__).read_bytes()),
        "maximum_intents": expected["maximum_planned_intents"],
    }
    return prep, expected, tasks, binding


def seat_receipt(transport, folder, prompt, origin, *, projected):
    rows = transport.physical_ledger(folder)["records"]
    check(len(rows) <= 1, "More than one intent in the same seat")
    if not rows:
        check(not projected, "Sealed result has no physical log")
        return None
    (row,) = rows
    wire = transport.wire(prompt)
    check(
        row["stage"] == STAGE
        and row["messages_sha256"] == digest(wire)
        and row["origin"] == origin,
        "Intent differs from locked prompt, stage or transport origin",
    )
    if projected:
        archive = folder / "calls" / STAGE
        check(
            (archive / "messages.json").read_bytes() == wire, "Archived prompt changed"
        )
        if row["state"] != "pending":
            pilot.verify(archive / "call.json", row["receipt_sha256"])
        if row["raw_sha256"]:
            pilot.verify(archive / "response.txt", row["raw_sha256"])
    return row


def verified_reply(row):
    receipt = row["receipt"]
    request_id = receipt.get("request_id")
    return (
        row["state"] == "completed"
        and receipt.get("http_status") == 200
        and receipt.get("returned_model") == pilot.PROFILE["model"]
        and receipt.get("physical_attempts") == 1
        and isinstance(request_id, str)
        and bool(request_id.strip())
    )


def read_seat(prep, folder, identity, prompt, origin):
    sealed = json.loads((folder / "result.private.json").read_bytes())
    result = sealed["result"]
    check(
        sealed["identity"] == identity
        and sealed["result_sha256"] == digest(canonical(result))
        and (result["task"], result["arm"], result["size"])
        == (identity["task"], identity["arm"], identity["size"])
        and result["ledger"]
        == seat_receipt(prep.transport, folder, prompt, origin, projected=True)
        and result["provider_completed"] == verified_reply(result["ledger"]),
        "Seat identity, content or receipt does not match its seal",
    )
    for moment in ("first", "final"):
        artifact_hash(folder, result["evaluation"], moment)
    return result


def execute_seat(prep, folder, identity, values, issue, origin):
    source, registry, prompts = values
    task, arm = identity["task"], identity["arm"]
    model, transport = prep.engine.model, prep.transport
    prior = seat_receipt(transport, folder, prompts[arm], origin, projected=False)
    caller = transport.make_caller(folder, issue, origin=origin)
    observed = {"format_decoded": None, "wire_shape": None, "compile_ms": None}
    callbacks = []

    def callback(stage, native_prompt):
        check(
            stage == STAGE and native_prompt == prompts["direct"] and not callbacks,
            "The common evaluator requested a different or additional call",
        )
        callbacks.append(stage)
        reply = caller(stage, prompts[arm])
        raw = reply["raw"]
        if arm == "direct":
            observed["wire_shape"] = wire_shape(raw, stage, model)
            observed["format_decoded"] = observed["wire_shape"] is not None
            return reply
        start = perf_counter()
        try:
            product = controlled.compile_text(raw)
            raw_native = "\n".join(model._json(doc) for doc in product)
        except (ValueError, TypeError, RecursionError):
            observed["format_decoded"] = False
            raise
        finally:
            if prior is None and origin == "official_http":
                observed["compile_ms"] = round(1000 * (perf_counter() - start), 4)
        observed["format_decoded"] = True
        observed["wire_shape"] = pilot.assignment_shape(raw, model)
        return {**reply, "raw": raw_native}

    evaluation = prep.engine.execute_case(
        "L1", source, callback, registry_case=registry
    )
    ledger = seat_receipt(transport, folder, prompts[arm], origin, projected=True)
    (step,) = evaluation["stages"]
    check(
        callbacks == [STAGE]
        and step["stage"] == STAGE
        and evaluation["source_canonical_sha256"] == digest(canonical(source)),
        "Common evaluator did not use the registered input and single callback",
    )
    if step["status"] == "completed":
        shapes = [pilot.shape(doc) for doc in step["product"]]
        observed["native_json_shape"] = [
            sum(k for k, _ in shapes),
            max(d for _, d in shapes),
        ]
    prep.queue.materialize(folder, evaluation)
    result = {
        "task": task,
        "arm": arm,
        "size": identity["size"],
        "ledger": ledger,
        "provider_completed": verified_reply(ledger),
        "format": observed,
        "evaluation": evaluation,
        "live_execution_ms": evaluation["elapsed_ms"]
        if prior is None and origin == "official_http"
        else None,
    }
    transport.export(
        folder / "result.private.json",
        transport.wire(
            {
                "identity": identity,
                "result_sha256": digest(canonical(result)),
                "result": result,
            }
        ),
    )
    return read_seat(prep, folder, identity, prompts[arm], origin)


def summarize(pairs, rows, origin):
    data = pilot.summarize(rows, planned=len(pairs))
    data.pop("paired_final_technical")
    data.pop("unpaired")
    indexed = {(r["task"], r["arm"]): r for r in rows}

    def decision(task, arm):
        row = indexed.get((task, arm))
        if row is None or not row["provider_completed"]:
            return "missing"
        if row["format"]["format_decoded"] is False and arm == "controlled_text":
            return "fail"
        return DECISION.get(row["evaluation"]["status"], "missing")

    strata = {}
    for pair in pairs:
        tag = pair["size"] + "/" + pair["arms"][0] + "_first"
        decisions = "/".join(decision(pair["task"], arm) for arm in pilot.ARMS)
        strata.setdefault(tag, Counter())[decisions] += 1
    return {
        "origin": origin,
        "status": "complete"
        if len(rows) == len(pairs) * 2 and rows[-1]["provider_completed"]
        else "stopped_provider_receipt",
        "model_requests_observed": data["known_physical_attempts"]
        if origin == "official_http"
        else 0,
        "intents_with_unknown_attempt_count": sum(
            r["ledger"]["receipt"].get("physical_attempts") is None for r in rows
        ),
        "provider_stop": None
        if not rows or rows[-1]["provider_completed"]
        else {
            "ledger_state": rows[-1]["ledger"]["state"],
            "http_status": rows[-1]["ledger"]["receipt"].get("http_status"),
        },
        "assigned_pairs": len(pairs),
        "decision_order": list(pilot.ARMS),
        "paired_decisions_by_size_and_order": strata,
        "controlled_format_rejections": sum(
            r["arm"] == "controlled_text" and r["format"]["format_decoded"] is False
            for r in rows
        ),
        "token_scope": "Verified model receipts with all five provider usage fields; actual billed cost is unavailable.",
        **data,
    }


def run(prep, manifest, tasks, binding, output, issue, origin):
    transport = prep.transport
    output.mkdir(exist_ok=True)
    with transport.seat_lock(output):
        transport.export(
            output / "execution.private.json",
            transport.wire({**binding, "origin": origin}),
        )
        jobs = [
            (
                {
                    **binding,
                    "task": pair["task"],
                    "size": pair["size"],
                    "arm": arm,
                    "origin": origin,
                },
                output / "seats" / pair["task"] / arm,
            )
            for pair in manifest["pairs"]
            for arm in pair["arms"]
        ]
        check(
            all(folder.resolve() == folder for _, folder in jobs),
            "Seat paths must stay in the canonical batch directory",
        )
        check(
            set((output / "seats").glob("*/*")) <= {folder for _, folder in jobs},
            "Found a seat outside the registered roster",
        )
        rows, local_ids, provider_ids = [], set(), set()

        def record(row):
            ledger = row["ledger"]
            local, remote = (
                ledger["local_request_id"],
                ledger["receipt"].get("request_id"),
            )
            check(
                local not in local_ids and (not remote or remote not in provider_ids),
                "Duplicate request identity across seats",
            )
            local_ids.add(local)
            if remote:
                provider_ids.add(remote)
            rows.append(row)

        for index, (identity, folder) in enumerate(jobs):
            if not (folder / "result.private.json").is_file():
                break
            record(
                read_seat(
                    prep,
                    folder,
                    identity,
                    tasks[identity["task"]][2][identity["arm"]],
                    origin,
                )
            )
            if not rows[-1]["provider_completed"]:
                break
        else:
            index = len(jobs)
        check(
            not any(folder.exists() for _, folder in jobs[index + 1 :]),
            "Found later seat evidence after a gap or a provider stop",
        )
        if rows and not rows[-1]["provider_completed"]:
            check(len(rows) == index + 1, "Broken stopped prefix")
        else:
            for identity, folder in jobs[index:]:
                folder.mkdir(parents=True, exist_ok=True)
                record(
                    execute_seat(
                        prep, folder, identity, tasks[identity["task"]], issue, origin
                    )
                )
                if not rows[-1]["provider_completed"]:
                    break
        summary = {**binding, **summarize(manifest["pairs"], rows, origin)}
        transport.export(output / "summary.public.json", transport.wire(summary))
        return summary


def rehearse(prep, manifest, tasks, binding):
    native = prep.engine.model._example_native()
    text = controlled.encode_text([json.loads(line) for line in native.splitlines()])
    used = []

    def mock(stage, messages):
        used.append(digest(canonical(messages)))
        return {
            "raw": text if controlled.TEXT_RULE in messages[0]["content"] else native,
            "receipt": {
                "stage": stage,
                "http_status": 200,
                "physical_attempts": 1,
                "returned_model": pilot.PROFILE["model"],
                "http_ms": 0,
                "request_id": f"synthetic-{len(used)}",
            },
        }

    with (
        TemporaryDirectory(prefix="t08-paired-fixture-") as scratch,
        patch.object(
            socket.socket,
            "connect",
            side_effect=AssertionError("The rehearsal must be offline"),
        ),
        patch.object(
            socket.socket,
            "connect_ex",
            side_effect=AssertionError("No rehearsal network"),
        ),
    ):
        output = Path(scratch)
        expected = [
            manifest["cases"][p["task"]]["prompt_sha256"][arm]
            for p in manifest["pairs"]
            for arm in p["arms"]
        ]
        result = run(prep, manifest, tasks, binding, output, mock, "synthetic")
        check(
            used == expected and result["status"] == "complete",
            "Rehearsal missed a locked intent",
        )
        repeated = run(prep, manifest, tasks, binding, output, mock, "synthetic")
        check(
            repeated == result and used == expected,
            "Rehearsal unexpectedly reissued a call",
        )
    return {
        "mode": "synthetic_queue_rehearsal",
        "assigned_pairs": len(manifest["pairs"]),
        "sealed_first_pass_intents": len(used),
        "duplicate_intents_on_resume": 0,
        "real_provider_requests": 0,
        "real_device_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "rehearse", "run"))
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--schedule-sha", required=True)
    parser.add_argument("--execution-sha")
    args = parser.parse_args()
    vault = args.vault.resolve()
    prep, manifest, tasks, binding = load(
        vault, args.batch.resolve(), args.schedule_sha
    )
    execution_sha = digest(canonical(binding))
    if args.command == "check":
        result = {
            **binding,
            "execution_sha256": execution_sha,
            "real_provider_requests": 0,
        }
    elif args.command == "rehearse":
        result = {**binding, **rehearse(prep, manifest, tasks, binding)}
    else:
        output = vault / OUTPUT
        check(
            output.resolve() == output and args.execution_sha == execution_sha,
            "Dispatch must use the canonical custody path and verified execution digest",
        )
        check(
            bool(os.getenv(pilot.KEY_VARIABLE)),
            "The registered official credential is unavailable",
        )
        issue = prep.transport.make_deepseek_issue(env_var=pilot.KEY_VARIABLE)
        result = run(prep, manifest, tasks, binding, output, issue, "official_http")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
