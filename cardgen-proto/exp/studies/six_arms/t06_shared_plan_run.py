"""Run a sealed T06 shared Plan queue using the frozen DEV92 ledger and projector."""

import argparse
import json
from collections import Counter
from os.path import normcase
from pathlib import Path
from types import ModuleType

import httpx
from dataset.audit_common import unique_object

from . import t06_plan_intake as intake
from . import t06_preflight as preflight

PINS = {
    "calls": "72d27f9b5786683dd3a031d31748638c679a3fec3807a35b4c9ed564b2c7fec1",
    "transport": "be70823a92dd057967a5649560507328f5f80427ed872fb7a552b65b8ec8dc8f",
    "projector": "90b83af23d7db3052b71ad92d6a558c95a9344a8b943a5be93b8712ac6a85c4a",
}
QUEUE_FILE = "queue.private.json"
SESSION_FILE = "execution.private.json"
RELEASE_SCHEMA = "t06-shared-plan-release-v1"
MODEL = "deepseek-flash"
FILES = {"source.json", "planner_input.json", "request.json"}
INPUT_DIGESTS = (
    "intake_sha256",
    "history_sha256",
    "registration_sha256",
    "controls_sha256",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def document(value):
    return preflight.canonical(value) + b"\n"


def digest(path):
    return preflight.sha256(path.read_bytes())


def root_sha256(path):
    return preflight.sha256(normcase(str(Path(path).resolve())).encode())


def load_runtime(paths, output, input_root):
    require(set(paths) == set(PINS), "Frozen runtime paths are incomplete")
    modules = {}
    for name, pin in PINS.items():
        path = Path(paths[name]).resolve()
        preflight.separate(path, output, input_root)
        raw = path.read_bytes()
        require(preflight.sha256(raw) == pin, "Frozen DEV92 runtime digest mismatch")
        module = ModuleType(f"t06_frozen_{name}")
        module.__file__ = str(path)
        exec(compile(raw, str(path), "exec"), module.__dict__)  # noqa: S102
        modules[name] = module
    require(modules["transport"].MODEL == MODEL, "Unexpected Plan model")
    return modules


def checked_inputs(input_root, pin, runtime):
    preflight.inventory(input_root, {intake.MANIFEST, "cases"})
    registered = preflight.verified_json(input_root / intake.MANIFEST, pin)
    kind = registered["evidence_kind"]
    plan = registered["frozen_plan"]
    transport = runtime["transport"]
    old, adapter = runtime["projector"].adapters()
    require(
        registered["schema"] == "t06-plan-intake-v1"
        and registered["development_reference"] == intake.REFERENCE
        and kind in {"synthetic", "actual_capture"}
        and registered["eligible_for_real_run"] is (kind == "actual_capture")
        and registered["official_send_enabled"] is False
        and registered["provider_intents"]
        == registered["historical_replies_reused"]
        == 0
        and registered["design"] == preflight.DESIGN
        and registered["assigned"] == len(registered["cases"]) == preflight.COUNT
        and plan
        == {
            "adapter_sha256": intake.PLANNER_SHA256,
            "planner_sha256": adapter.OLD_CODE,
            "source_builder_sha256": adapter.TRIAL_CODE,
            "commercial_rules_sha256": adapter.RULE,
            "system_prompt_sha256": adapter.PROMPT,
        }
        and preflight.sha256(old.prompt().encode()) == plan["system_prompt_sha256"]
        and all(preflight.SHA.fullmatch(registered[key]) for key in INPUT_DIGESTS),
        "Intake design or pinned Plan provenance differs",
    )
    jobs, bodies = [], {}
    task_ids = [row["task_id"] for row in registered["cases"]]
    require(
        len(set(task_ids)) == len(task_ids)
        and all(preflight.ID.fullmatch(task_id) for task_id in task_ids),
        "Invalid T06 Plan seat identifiers",
    )
    preflight.inventory(input_root / "cases", set(task_ids))
    for row in registered["cases"]:
        task_id = row["task_id"]
        folder = input_root / "cases" / task_id
        preflight.inventory(folder, FILES)
        hashes = row["files"]
        require(set(hashes) == FILES, "Unregistered Plan input file")
        source = preflight.verified_json(folder / "source.json", hashes["source.json"])
        wire = preflight.verified_json(
            folder / "planner_input.json", hashes["planner_input.json"]
        )
        body = preflight.verified_json(folder / "request.json", hashes["request.json"])
        messages = body["messages"]
        expected = runtime["calls"].layout_body(messages, transport)
        expected["response_format"] = {"type": "json_object"}
        require(
            preflight.ID.fullmatch(row["family_id"])
            and row["size"] in {"2x2", "2x4"}
            and source["size"] == wire["request"]["size"] == row["size"]
            and row["source_sha256"] == hashes["source.json"]
            and all(
                preflight.SHA.fullmatch(row[key])
                for key in (
                    "raw_sha256",
                    "snapshot_sha256",
                    "actions_sha256",
                )
            )
            and preflight.canonical(body) == preflight.canonical(expected)
            and len(messages) == 2
            and messages[0] == {"role": "system", "content": old.prompt()}
            and messages[1]["role"] == "user"
            and preflight.canonical(
                json.loads(messages[1]["content"], object_pairs_hook=unique_object)
            )
            == preflight.canonical(wire)
            and runtime["calls"].body_key(body, transport) == row["payload_sha256"]
            and transport.sha(transport.wire(messages)) == row["messages_sha256"]
            and transport.sha(httpx.Request("POST", old.API, json=body).content)
            == row["http_json_body_sha256"],
            "Prepared Plan body or input custody differs from intake",
        )
        jobs.append(row)
        bodies[task_id] = body
    require(
        len({row["payload_sha256"] for row in jobs}) == len(jobs),
        "Two T06 seats resolve to the same Plan request",
    )
    return registered, jobs, bodies


def queue_for(input_root, pin, paths, output, runtime):
    registered, jobs, bodies = checked_inputs(input_root, pin, runtime)
    return {
        "schema": "t06-shared-plan-queue-v1",
        "input_root": str(input_root),
        "intake_manifest_sha256": pin,
        "execution_root_sha256": root_sha256(output),
        "runner_sha256": digest(Path(__file__)),
        "frozen_runtime": {
            key: {"path": str(Path(paths[key]).resolve()), "sha256": pin}
            for key, pin in PINS.items()
        },
        "frozen_plan": registered["frozen_plan"],
        "development_reference": intake.REFERENCE,
        **{key: registered[key] for key in INPUT_DIGESTS},
        "expected_origin": (
            "official_http" if registered["eligible_for_real_run"] else "synthetic"
        ),
        "expected_model": MODEL,
        "design": registered["design"],
        "cases": jobs,
    }, bodies


def prepare(intake_root, intake_manifest_sha256, runtime_paths, output):
    input_root, output = Path(intake_root).resolve(), Path(output).resolve()
    preflight.separate(input_root, output)
    runtime = load_runtime(runtime_paths, output, input_root)
    queue, _ = queue_for(
        input_root, intake_manifest_sha256, runtime_paths, output, runtime
    )
    raw = document(queue)
    output.mkdir()
    with (output / QUEUE_FILE).open("xb") as handle:
        handle.write(raw)
    return {
        "queue_sha256": preflight.sha256(raw),
        "assigned": len(queue["cases"]),
        "expected_origin": queue["expected_origin"],
        "official_send_enabled": False,
        "provider_intents": 0,
    }


def open_queue(output, pin):
    path = output / QUEUE_FILE
    require(path.resolve() == path, "Linked Plan queue")
    queue = preflight.verified_json(path, pin)
    input_root = Path(queue["input_root"]).resolve()
    paths = {name: item["path"] for name, item in queue["frozen_runtime"].items()}
    preflight.separate(input_root, output)
    runtime = load_runtime(paths, output, input_root)
    expected, bodies = queue_for(
        input_root, queue["intake_manifest_sha256"], paths, output, runtime
    )
    require(document(expected) == path.read_bytes(), "T06 queue changed")
    return queue, bodies, runtime


def check_release(value, queue_sha256, run_root_sha256):
    expected = {
        "schema": RELEASE_SCHEMA,
        "queue_sha256": queue_sha256,
        "execution_root_sha256": run_root_sha256,
        "provider_and_input_transfer_authorized": True,
        "approved_by": value.get("approved_by"),
        "approved_at_utc": value.get("approved_at_utc"),
    }
    require(
        preflight.canonical(value) == preflight.canonical(expected),
        "Plan release does not authorize this queue and execution root",
    )
    preflight.validate_approval(
        {
            "approved_by": value["approved_by"],
            "approved_at_utc": value["approved_at_utc"],
        }
    )


def check_fixtures(value, queue, queue_sha256):
    require(
        set(value) == {"schema", "queue_sha256", "replies"}
        and value["schema"] == "t06-synthetic-plan-replies-v1"
        and value["queue_sha256"] == queue_sha256
        and isinstance(value["replies"], dict),
        "Synthetic replies do not match this Plan queue",
    )
    job_hashes = {job["task_id"]: job["messages_sha256"] for job in queue["cases"]}
    for task_id, reply in value["replies"].items():
        status = reply.get("status")
        require(
            task_id in job_hashes
            and reply.get("messages_sha256") == job_hashes[task_id]
            and status in {"ok", "unknown", "unauthorized", "payment"}
            and set(reply)
            == (
                {"messages_sha256", "status", "raw"}
                if status == "ok"
                else {"messages_sha256", "status"}
            )
            and (status != "ok" or isinstance(reply["raw"], str)),
            "Synthetic reply is unregistered or has invalid provenance",
        )
    return value["replies"]


def issue_synthetic(transport, task_id, fixture):
    def issue(stage, messages):
        require(
            stage == "plan"
            and transport.sha(transport.wire(messages)) == fixture["messages_sha256"],
            "Synthetic callback received a different Plan",
        )
        receipt = transport.unknown_receipt(stage, transport.utc())
        status = fixture["status"]
        if status != "ok":
            receipt["http_status"] = {"unauthorized": 401, "payment": 402}.get(status)
            raise transport.TransportUncertain(
                "Synthetic Plan transport interruption", receipt
            )
        receipt.update(
            request_id=f"synthetic-{task_id}",
            http_status=200,
            returned_model=MODEL,
            finish_reason="stop",
            physical_attempts=1,
        )
        return {"raw": fixture["raw"], "receipt": receipt}

    return issue


def check_identity(receipt, task_id, origin):
    request_id = receipt.get("request_id")
    require(
        isinstance(request_id, str)
        and bool(request_id.strip())
        and receipt.get("stage") == "plan"
        and receipt.get("http_status") == 200
        and receipt.get("returned_model") == MODEL
        and type(receipt.get("physical_attempts")) is int
        and receipt["physical_attempts"] == 1
        and (
            request_id == f"synthetic-{task_id}"
            if origin == "synthetic"
            else not request_id.startswith("synthetic-")
        ),
        "Plan response identity or transport does not match",
    )


def read_ledger(transport, folder, job, origin):
    if folder.exists():
        require(folder.resolve() == folder, "Linked Plan seat directory")
        for path in (
            folder / "calls",
            folder / "calls/ledger.sqlite3",
            folder / "calls/plan",
        ):
            require(path.resolve() == path, "Linked Plan ledger evidence")
    records = transport.physical_ledger(folder)["records"]
    if not records:
        return None
    require(len(records) == 1, "T06 has exactly one Plan phase per seat")
    record = records[0]
    require(
        record["stage"] == "plan"
        and record["origin"] == origin
        and record["messages_sha256"] == job["messages_sha256"],
        "T06 Plan ledger does not match the registered seat",
    )
    return record


def read_call(transport, folder, job, origin):
    record = read_ledger(transport, folder, job, origin)
    if record is None:
        return None
    if record["state"] == "pending":
        return record
    base = folder / "calls/plan"
    data = {
        "messages.json": record["messages_sha256"],
        "call.json": record["receipt_sha256"],
    }
    if record["raw_sha256"] is not None:
        data["response.txt"] = record["raw_sha256"]
    preflight.inventory(base, set(data) | {"intent.json", "seal.json"})
    for name, pin in data.items():
        path = base / name
        require(
            path.resolve() == path and path.is_file() and digest(path) == pin,
            "Plan call export does not match its sealed ledger",
        )
    seal_path = base / "seal.json"
    require(seal_path.resolve() == seal_path, "Linked Plan receipt seal")
    seal = json.loads(seal_path.read_bytes(), object_pairs_hook=unique_object)
    intent = json.loads(
        (base / "intent.json").read_bytes(), object_pairs_hook=unique_object
    )
    keys = (
        "stage",
        "local_request_id",
        "state",
        "messages_sha256",
        "raw_sha256",
        "receipt_sha256",
    )
    require(
        all(seal.get(key) == record[key] for key in keys), "Plan receipt seal differs"
    )
    require(
        intent
        == {
            key: seal[key]
            for key in ("stage", "local_request_id", "started_utc", "messages_sha256")
        },
        "Plan intent export differs from its receipt seal",
    )
    if record["state"] == "completed":
        check_identity(record["receipt"], job["task_id"], origin)
    return record


def recover_terminal_exports(output, jobs, bodies, transport, origin):
    """Recover exports after the durable SQLite commit without issuing a request."""

    def blocked(*_):
        raise RuntimeError("The recovery callback must never issue a request")

    for job in jobs:
        task_id = job["task_id"]
        folder = output / "cases" / task_id
        record = read_ledger(transport, folder, job, origin)
        if record is None or record["state"] == "pending":
            break
        phase = folder / "calls/plan"
        names = {"messages.json", "intent.json", "call.json", "seal.json"}
        if record["raw_sha256"] is not None:
            names.add("response.txt")
        require(
            all((phase / name).resolve() == phase / name for name in names),
            "Linked Plan ledger export",
        )
        if not all((phase / name).is_file() for name in names):
            caller = transport.make_caller(folder, blocked, origin=origin)
            try:
                caller("plan", bodies[task_id]["messages"])
            except transport.TransportUncertain:
                pass
        if record["state"] == "failed":
            break


def seat_projection(queue, queue_sha256, output, job, record, runtime):
    task_id = job["task_id"]
    origin = queue["expected_origin"]
    result = {
        "task_id": task_id,
        "family_id": job["family_id"],
        "size": job["size"],
        "input_sha256": job["raw_sha256"],
        "payload_sha256": job["payload_sha256"],
        "input_source_sha256": job["source_sha256"],
        "messages_sha256": job["messages_sha256"],
        "source_coverage": job["source_coverage"],
        "display_coverage": job["display_coverage"],
        "queue_sha256": queue_sha256,
        "execution_origin": origin,
        "plan_sha256": None,
        "content_sha256": None,
        "selected_source_sha256": None,
        "plan_audit_sha256": None,
        "state": "not_started",
        "layout_ready": False,
        "phase_calls": [],
    }
    products = {}
    if record is not None:
        receipt = record["receipt"]
        result["phase_calls"] = [
            {
                "phase": "plan",
                "state": record["state"],
                "origin": origin,
                "messages_sha256": record["messages_sha256"],
                "raw_sha256": record["raw_sha256"],
                "receipt_sha256": record["receipt_sha256"],
                "request_id": receipt.get("request_id"),
                "usage": receipt.get("usage"),
                "http_ms": receipt.get("http_ms"),
                "http_status": receipt.get("http_status"),
            }
        ]
        if record["state"] != "completed":
            result["state"] = "transport_unconfirmed"
        elif receipt.get("finish_reason") != "stop":
            result.update(state="failed", plan_sha256=record["raw_sha256"])
        else:
            raw = (output / "cases" / task_id / "calls/plan/response.txt").read_bytes()
            require(
                preflight.sha256(raw) == record["raw_sha256"], "Plan response changed"
            )
            case_dir = Path(queue["input_root"]) / "cases" / task_id
            projection = runtime["projector"].project(case_dir, None, raw.decode())
            result.update(
                state=projection["state"],
                layout_ready=projection["layout_ready"],
                plan_sha256=record["raw_sha256"],
            )
            if not projection["layout_ready"]:
                result["reason"] = projection.get("reason") or projection["state"]
            for name in ("content", "selected_source", "plan_audit"):
                if name in projection:
                    blob = document(projection[name])
                    products[f"{name}.json"] = blob
                    result[f"{name}_sha256"] = preflight.sha256(blob)
    return result, products


def execution_evidence(output, origin):
    return output / (
        "release.private.json" if origin == "official_http" else "fixtures.private.json"
    )


def execution_session(output, queue, queue_sha256):
    path = output / SESSION_FILE
    if not path.exists():
        return None, {}
    require(path.resolve() == path, "Linked Plan execution metadata")
    session = json.loads(path.read_bytes(), object_pairs_hook=unique_object)
    require(
        set(session) == {"queue_sha256", "origin", "evidence_sha256"}
        and session["queue_sha256"] == queue_sha256
        and session["origin"] == queue["expected_origin"]
        and preflight.SHA.fullmatch(session["evidence_sha256"]),
        "Plan execution provenance differs from the sealed queue",
    )
    origin = session["origin"]
    path = execution_evidence(output, origin)
    require(path.resolve() == path, "Linked Plan execution evidence")
    value = preflight.verified_json(path, session["evidence_sha256"])
    if origin == "official_http":
        check_release(value, queue_sha256, queue["execution_root_sha256"])
        return origin, {}
    return origin, check_fixtures(value, queue, queue_sha256)


def audit(output, queue_sha256, queue, runtime, *, publish=False):
    transport = runtime["transport"]
    origin, fixtures = execution_session(output, queue, queue_sha256)
    cases_root = output / "cases"
    require(cases_root.resolve() == cases_root, "Linked Plan output cases directory")
    if cases_root.exists():
        require(
            {path.name for path in cases_root.iterdir()}
            <= {job["task_id"] for job in queue["cases"]},
            "Unregistered Plan seat or output files",
        )
    results, ids = {}, set()
    stopped = False
    for job in queue["cases"]:
        task_id = job["task_id"]
        folder = cases_root / task_id
        record = read_call(transport, folder, job, origin)
        result, products = seat_projection(
            queue, queue_sha256, output, job, record, runtime
        )
        if record is None:
            require(not (folder / "shared").exists(), "Shared Plan without a ledger")
        else:
            require(
                not stopped and origin is not None,
                "Plan execution is outside the registered queue order",
            )
            request_id = record["receipt"].get("request_id")
            if record["state"] == "completed" and request_id:
                require(
                    request_id not in ids,
                    "Plan request identity appears in multiple seats",
                )
                ids.add(request_id)
            if origin == "synthetic":
                fixture = fixtures.get(task_id)
                require(
                    fixture is not None, "Synthetic seat has no bound local response"
                )
                if record["state"] == "completed":
                    require(
                        fixture["status"] == "ok"
                        and preflight.sha256(fixture["raw"].encode())
                        == record["raw_sha256"],
                        "Synthetic reply bytes changed",
                    )
            products["result.json"] = document(result)
            shared = folder / "shared"
            require(shared.resolve() == shared, "Linked shared Plan directory")
            if publish:
                shared.mkdir(exist_ok=True)
                for name, blob in products.items():
                    require(
                        (shared / name).resolve() == shared / name,
                        "Linked shared Plan file",
                    )
                    transport.export(shared / name, blob)
            if shared.exists() or record["state"] != "pending":
                preflight.inventory(shared, set(products))
                require(
                    all(
                        (shared / name).read_bytes() == blob
                        for name, blob in products.items()
                    ),
                    "Shared Plan products differ from offline projection",
                )
        stopped |= record is None or result["state"] == "transport_unconfirmed"
        results[task_id] = result
    return {
        "queue": queue,
        "cases": results,
        "summary": {
            "queue_sha256": queue_sha256,
            "assigned": len(results),
            "execution_origin": origin,
            "states": dict(Counter(row["state"] for row in results.values())),
            "layout_ready": sum(row["layout_ready"] for row in results.values()),
            "provider_intents": sum(
                bool(row["phase_calls"]) for row in results.values()
            )
            if origin == "official_http"
            else 0,
        },
    }


def verify(output, queue_sha256):
    """Read and reproject sealed evidence without creating ledger rows or dispatching."""
    output = Path(output).resolve()
    queue, _, runtime = open_queue(output, queue_sha256)
    return audit(output, queue_sha256, queue, runtime)


def run(output, queue_sha256, *, dispatch=False, release=None, fixtures=None):
    output = Path(output).resolve()
    queue, bodies, runtime = open_queue(output, queue_sha256)
    trans = runtime["transport"]
    origin = queue["expected_origin"]
    if origin == "official_http":
        require(
            dispatch is True and release is not None and fixtures is None,
            "T06 official sending requires separate approval and explicit dispatch",
        )
        evidence = release
    else:
        require(
            dispatch is False and release is None and fixtures is not None,
            "T06 synthetic queues require local synthetic replies",
        )
        evidence = fixtures
    evidence_path, evidence_sha = evidence
    evidence_path = Path(evidence_path).resolve()
    preflight.separate(evidence_path, output, Path(queue["input_root"]))
    value = preflight.verified_json(evidence_path, evidence_sha)
    if origin == "official_http":
        check_release(value, queue_sha256, queue["execution_root_sha256"])
    else:
        local = check_fixtures(value, queue, queue_sha256)

    new_intents = 0
    with trans.seat_lock(output):
        raw = evidence_path.read_bytes()
        require(
            preflight.sha256(raw) == evidence_sha, "Plan execution evidence changed"
        )
        evidence = execution_evidence(output, origin)
        require(evidence.resolve() == evidence, "Linked Plan execution evidence")
        trans.export(evidence, raw)
        require(
            (output / SESSION_FILE).resolve() == output / SESSION_FILE,
            "Linked Plan execution metadata",
        )
        trans.export(
            output / SESSION_FILE,
            document(
                {
                    "origin": origin,
                    "queue_sha256": queue_sha256,
                    "evidence_sha256": evidence_sha,
                }
            ),
        )
        recover_terminal_exports(output, queue["cases"], bodies, trans, origin)
        known = audit(output, queue_sha256, queue, runtime, publish=True)["cases"]
        request_ids = {
            reply["request_id"]
            for row in known.values()
            for reply in row["phase_calls"]
            if reply["request_id"]
        }
        for job in queue["cases"]:
            task_id = job["task_id"]
            state = known[task_id]["state"]
            if state == "transport_unconfirmed":
                break
            if state != "not_started":
                continue
            body = bodies[task_id]
            if origin == "synthetic":
                if task_id not in local:
                    break
                issue = issue_synthetic(trans, task_id, local[task_id])
            else:
                original = runtime["calls"].issue_plan(body, trans)

                def issue(stage, messages, original=original, task_id=task_id):
                    reply = original(stage, messages)
                    receipt = reply["receipt"]
                    try:
                        check_identity(receipt, task_id, origin)
                        require(
                            receipt["request_id"] not in request_ids,
                            "Repeated Plan receipt",
                        )
                    except ValueError as exc:
                        raise trans.TransportUncertain(
                            "Unconfirmed Plan receipt identity", receipt
                        ) from exc
                    return reply

            caller = trans.make_caller(output / "cases" / task_id, issue, origin=origin)
            new_intents += 1
            try:
                result = caller("plan", body["messages"])
            except trans.TransportUncertain:
                break
            request_ids.add(result["receipt"]["request_id"])
        summary = audit(output, queue_sha256, queue, runtime, publish=True)["summary"]
    return {
        **summary,
        "new_intents": new_intents,
        "official_dispatch_authorized": dispatch,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    register = subs.add_parser("prepare")
    for name in (
        "intake-root",
        "intake-manifest-sha256",
        "calls",
        "transport",
        "projector",
    ):
        register.add_argument("--" + name, required=True)
    verify_cli = subs.add_parser("verify")
    rehearsal = subs.add_parser("rehearse")
    execute = subs.add_parser("execute")
    for command in (register, verify_cli, rehearsal, execute):
        command.add_argument("--output", required=True)
    for command in (verify_cli, rehearsal, execute):
        command.add_argument("--queue-sha256", required=True)
    rehearsal.add_argument(
        "--fixtures", nargs=2, metavar=("PATH", "SHA256"), required=True
    )
    execute.add_argument(
        "--release", nargs=2, metavar=("PATH", "SHA256"), required=True
    )
    execute.add_argument("--dispatch", action="store_true", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        result = prepare(
            args.intake_root,
            args.intake_manifest_sha256,
            {name: getattr(args, name) for name in PINS},
            args.output,
        )
    elif args.command == "verify":
        result = verify(args.output, args.queue_sha256)["summary"]
    else:
        result = run(
            args.output,
            args.queue_sha256,
            dispatch=getattr(args, "dispatch", False),
            release=getattr(args, "release", None),
            fixtures=getattr(args, "fixtures", None),
        )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
