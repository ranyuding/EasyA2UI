"""Run T06's fixed-content four-arm comparison with the frozen DEV92 evaluator."""

import argparse
import json
import runpy
import sys
from pathlib import Path
from types import FunctionType, SimpleNamespace

from . import four_layout_development, t06_layout_score
from . import t06_preflight as preflight
from .content_choice import transport as ledger
from .four_layout_development import ARMS

REFERENCE = "98ce2dd415487d851c59a2b6362b24fc17b02ef857c1e456fac32c83a1a7914b"
PEERS = "04790017ba4a90b29ddd09b36ba581696754d6233d15d1ac47115aa651bc92fa"
QUEUE = "layout_queue.private.json"
COMPLETE = "layout_complete.private.json"
RELEASE = "t06-layout-release-v1"
SCORE = "layout_score.json"
SESSION = "layout_session.private.json"
APPROVAL = "layout_release.private.json"
FIXTURES = "layout_fixtures.private.json"
SHARED_FILES = {
    "content.json": "content_sha256",
    "selected_source.json": "selected_source_sha256",
    "plan_audit.json": "plan_audit_sha256",
}
PHASES = {"L5": "structure", "L5b": "pick", "L5c": "pick"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return preflight.canonical(value) + b"\n"


def digest(value):
    return preflight.sha256(encode(value))


def checked(path, sha):
    require(
        path.resolve() == path and path.is_file(), "Missing or linked evidence file"
    )
    raw = path.read_bytes()
    require(preflight.sha256(raw) == sha, "Evidence file differs from its sealed bytes")
    return raw


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger.export(path, encode(value))


def load_evaluator(runner, registration):
    reference = preflight.verified_json(registration, REFERENCE)
    files = {Path(path).resolve(): sha for path, sha in reference["files"].items()}
    require(runner.resolve() in files, "Runner is outside the original DEV92 controls")
    for path, sha in files.items():
        checked(path, sha)
    # The old script resolves its frozen siblings by name. It is loaded without
    # invoking its historical main function or its old 92-item registration.
    with_path = list(sys.path)
    sys.path.insert(0, str(runner.parent))
    try:
        old = runpy.run_path(str(runner))
    finally:
        sys.path[:] = with_path
    from . import titled_peer_content as peers

    checks = (
        old["pilot"],
        old["catalog14"],
        old["wide"],
        old["wide"].stage,
        old["l6"],
        old["l6"].menus,
        old["l6"].menus.stage,
        old["pilot"].stage,
        old["pilot"].engine,
        old["pilot"].model,
        old["pilot"].engine.trial,
        old["pilot"].engine.native,
        old["pilot"].engine.exit_audit,
        old["trans"],
        old["pilot"].emit_fidelity,
        old["calls"],
        old["projector"],
    )
    for module in checks:
        require(
            preflight.sha256(Path(module.__file__).read_bytes()) in files.values(),
            "An imported layout dependency differs from the original controls",
        )
    checked(Path(peers.__file__).resolve(), PEERS)

    def menu(base, content):
        return peers.extend_menu(old["wide"].extend_menu(base, content), content)

    func = old["run_arm"]
    run_arm = FunctionType(
        func.__code__,
        {**func.__globals__, "wide": SimpleNamespace(extend_menu=menu)},
        argdefs=func.__defaults__,
    )
    return SimpleNamespace(
        run_arm=run_arm,
        pilot=old["pilot"],
        calls=old["calls"],
        transport=old["trans"],
        renderer_sha256=preflight.sha256(Path(old["pilot"].__file__).read_bytes()),
    )


def source_and_queue(shared, shared_pin, runner, reference, output):
    from . import t06_shared_plan_run as plan

    preflight.separate(shared, runner, reference, output)
    verified = plan.verify(shared, shared_pin)
    cases = verified["cases"]
    require(
        len(cases) == preflight.COUNT,
        "Shared Plan roster must preserve all twenty assignments",
    )
    states = {row["state"] for row in cases.values()}
    require(
        "not_started" not in states or "transport_unconfirmed" in states,
        "Shared Plan is still open without a recorded stop",
    )
    origin = verified["queue"]["expected_origin"]
    require(
        origin in {"synthetic", "official_http"}
        and verified["summary"]["execution_origin"] == origin,
        "Unregistered Plan evidence origin",
    )
    kind = "synthetic" if origin == "synthetic" else "actual_capture"
    for row in cases.values():
        if row["layout_ready"]:
            require(
                row["execution_origin"] == origin,
                "Shared Plan response origin differs from the layout cohort",
            )
    runtime = load_evaluator(runner, reference)
    item = {
        "schema": "t06-layout-queue-v1",
        "evidence_kind": kind,
        "execution_origin": origin,
        "shared_root": str(shared),
        "shared_queue_sha256": shared_pin,
        "shared_results_sha256": digest(cases),
        "reference_root": str(reference),
        "runner_file": str(runner),
        "reference_sha256": REFERENCE,
        "peer_menu_sha256": PEERS,
        "renderer_sha256": runtime.renderer_sha256,
        "output_root_sha256": digest(str(output)),
        "implementation_sha256": preflight.sha256(Path(__file__).read_bytes()),
        "scoring_sha256": {
            module.__name__: preflight.sha256(Path(module.__file__).read_bytes())
            for module in (t06_layout_score, four_layout_development)
        },
        "assignments": [[task, arm] for task in cases for arm in ARMS],
    }
    return item, cases, runtime


def prepare(shared, shared_pin, runner, reference, output):
    queue, _, _ = source_and_queue(shared, shared_pin, runner, reference, output)
    output.mkdir()
    save(output / QUEUE, queue)
    return {
        "layout_queue_sha256": digest(queue),
        "output_root_sha256": queue["output_root_sha256"],
        "seats": len(queue["assignments"]),
        "execution_origin": queue["execution_origin"],
        "new_provider_requests": 0,
    }


def read_queue(output, pin):
    queue = preflight.verified_json(output / QUEUE, pin)
    replay = source_and_queue(
        Path(queue["shared_root"]),
        queue["shared_queue_sha256"],
        Path(queue["runner_file"]),
        Path(queue["reference_root"]),
        output,
    )
    require(
        queue == replay[0],
        "Layout queue no longer matches its shared Plan and controls",
    )
    return replay


def authorized_release(queue, queue_pin, release_path, pin):
    allow = preflight.verified_json(release_path, pin)
    preflight.object_fields(
        allow,
        {
            "schema",
            "approved_by",
            "approved_at_utc",
            "layout_queue_sha256",
            "output_root_sha256",
            "allow_official_layout_dispatch",
        },
        "T06 layout release",
    )
    preflight.validate_timestamp(allow["approved_at_utc"])
    require(
        allow["schema"] == RELEASE
        and isinstance(allow["approved_by"], str)
        and allow["approved_by"].strip()
        and allow["layout_queue_sha256"] == queue_pin
        and allow["output_root_sha256"] == queue["output_root_sha256"]
        and allow["allow_official_layout_dispatch"] is True,
        "Layout dispatch is outside the signed release",
    )


def fixture_evidence(path, pin, queue, queue_pin):
    evidence = preflight.verified_json(path, pin)
    preflight.object_fields(
        evidence, {"schema", "layout_queue_sha256", "replies"}, "T06 layout fixtures"
    )
    require(
        evidence["schema"] == "t06-layout-fixtures-v1"
        and evidence["layout_queue_sha256"] == queue_pin,
        "Synthetic replies are outside their queue",
    )
    allowed = {f"{task}/{arm}" for task, arm in queue["assignments"] if arm in PHASES}
    replies = evidence["replies"]
    require(
        isinstance(replies, dict) and replies.keys() <= allowed,
        "Synthetic replies contain an unregistered layout seat",
    )
    for reply in replies.values():
        preflight.object_fields(reply, {"raw", "status"}, "Synthetic layout response")
        require(
            type(reply["status"]) is int
            and reply["status"] in {200, 401, 402}
            and isinstance(reply["raw"], str)
            and (reply["status"] != 200 or reply["raw"].strip()),
            "Malformed synthetic layout reply",
        )
    return replies


def session(output, queue, queue_pin, evidence):
    origin = queue["execution_origin"]
    name = APPROVAL if origin == "official_http" else FIXTURES
    if evidence is not None:
        path, pin = evidence
        preflight.separate(output, path)
    else:
        path = output / name
        metadata = json.loads((output / SESSION).read_bytes())
        pin = metadata["evidence_sha256"]
    if origin == "official_http":
        authorized_release(queue, queue_pin, path, pin)
        fixtures = None
    else:
        fixtures = fixture_evidence(path, pin, queue, queue_pin)
    expected = {
        "layout_queue_sha256": queue_pin,
        "execution_origin": origin,
        "evidence_sha256": pin,
    }
    if evidence is not None:
        ledger.export(output / name, checked(path, pin))
        save(output / SESSION, expected)
    else:
        require(
            metadata == expected,
            "Layout execution evidence differs from its sealed queue",
        )
    return fixtures


class Unconfirmed(RuntimeError):
    """The current physical intent is sealed without a confirmed reply."""


class Interrupted(RuntimeError):
    """An incomplete seat cannot claim a new request on resumption."""


class LayoutCalls:
    def __init__(
        self, output, task, arm, runtime, origin, issue, fixtures, *, replay_only=False
    ):
        self.root = output / "requests" / task
        self.task = task
        self.seat = task + "/" + arm
        self.arm = arm
        self.runtime = runtime
        self.origin = origin
        self.issue = issue
        self.fixtures = fixtures
        self.replay_only = replay_only
        self.events = []

    def ask(self, phase, body, seat, events):
        pilot, trans = self.runtime.pilot, self.runtime.transport

        def check(condition, message):
            if not condition:
                raise trans.EvidenceMismatch(message)

        def store(path, value):
            try:
                save(path, value)
            except ledger.EvidenceMismatch as exc:
                raise trans.EvidenceMismatch(str(exc)) from exc

        check(
            seat == self.seat
            and phase == PHASES.get(self.arm)
            and not self.events
            and body
            == self.runtime.calls.layout_body(body["messages"], self.runtime.transport),
            "Layout request is outside its frozen arm and transport contract",
        )
        start = pilot.time.perf_counter()
        key = self.runtime.calls.body_key(body, trans)
        folder = self.root / key
        owner = folder / "owner.json"
        if self.replay_only and not (folder / "calls" / "ledger.sqlite3").is_file():
            raise Interrupted
        if not owner.exists():
            store(owner, {"seat": seat, "phase": phase, "payload_sha256": key})
        marker = json.loads(owner.read_bytes())
        check(
            marker["phase"] == phase and marker["payload_sha256"] == key,
            "Invalid same-task receipt owner",
        )
        store(folder / "payload.json", body)
        if self.replay_only:
            (archived,) = trans.physical_ledger(folder)["records"]
            check(
                archived["stage"] == phase,
                "Interrupted layout receipt has an unrelated stage",
            )

            def issue(*_):
                raise Interrupted

        elif self.fixtures is None:
            issue = self.issue
        else:
            fixture = self.fixtures.get(seat)

            def issue(stage, _messages):
                receipt = trans.unknown_receipt(stage, trans.utc())
                require(fixture is not None, "Missing local layout fixture")
                receipt.update(
                    request_id="synthetic-" + digest([self.task, key]),
                    requested_model=trans.MODEL,
                    returned_model=trans.MODEL,
                    http_status=fixture["status"],
                    physical_attempts=1,
                    http_ms=0,
                    finish_reason="stop",
                )
                if fixture["status"] != 200:
                    raise trans.TransportUncertain(
                        "Synthetic transport failure", receipt
                    )
                return {"raw": fixture["raw"], "receipt": receipt}

        response = trans.make_caller(folder, issue, origin=self.origin)
        uncertain = False
        try:
            reply = response(phase, body["messages"])
        except trans.TransportUncertain:
            uncertain = True
        (row,) = trans.physical_ledger(folder)["records"]
        receipt = row["receipt"]
        check(
            row["origin"] == self.origin
            and row["messages_sha256"] == trans.sha(trans.wire(body["messages"])),
            "Layout receipt identity differs",
        )
        uncertain |= not (
            row["state"] == "completed"
            and receipt.get("http_status") == 200
            and receipt.get("physical_attempts") == 1
            and receipt.get("request_id")
            and receipt.get("returned_model") == trans.MODEL
            and receipt.get("requested_model") == trans.MODEL
            and receipt.get("http_ms") is not None
        )
        event = {
            "phase": phase,
            "payload_sha256": key,
            "messages_sha256": row["messages_sha256"],
            "seat": seat,
            "request_id": receipt.get("request_id"),
            "receipt_sha256": row["receipt_sha256"],
            "raw_sha256": row["raw_sha256"],
            "origin": "transport_unknown"
            if uncertain
            else "new"
            if marker["seat"] == seat
            else "batch_reuse",
            "new_physical_attempts": receipt.get("physical_attempts")
            if marker["seat"] == seat
            else 0,
            "usage": receipt.get("usage"),
            "http_ms": receipt.get("http_ms"),
            "finish_reason": receipt.get("finish_reason"),
            "access_ms": pilot.duration(start),
        }
        events.append(event)
        self.events.append(event)
        if uncertain:
            raise Unconfirmed
        if event["finish_reason"] != "stop":
            raise ValueError("Model output did not terminate normally")
        return reply["raw"]


def identity(shared, queue):
    return {
        **{
            field: shared[field]
            for field in (
                "task_id",
                "family_id",
                "size",
                "input_sha256",
                "plan_sha256",
                "content_sha256",
                "selected_source_sha256",
                "plan_audit_sha256",
            )
        },
        "renderer_sha256": queue["renderer_sha256"],
    }


def unknown(shared, queue, arm, status, events=()):
    return {
        **identity(shared, queue),
        "arm": arm,
        "status": status,
        "verdict": "unknown",
        "native_sha256": None,
        "layout_ms": None,
        "phase_calls": list(events),
    }


def verify_result(output, shared, queue, arm, result, trans):
    task = shared["task_id"]
    folder = output / "cases" / task / arm
    require(
        all(result.get(k) == value for k, value in identity(shared, queue).items())
        and result["arm"] == arm,
        "Layout result used a different shared Plan or evaluator",
    )
    native = folder / "native.jsonl"
    if result["verdict"] == "pass":
        checked(native, result["native_sha256"])
    else:
        require(
            result["native_sha256"] is None and not native.exists(),
            "Nonpassing layout has an unsealed native artifact",
        )
    for event in result["phase_calls"]:
        require(
            event["seat"] == task + "/" + arm and event["phase"] == PHASES.get(arm),
            "Receipt belongs to a different layout seat",
        )
        require(
            preflight.SHA.fullmatch(event["payload_sha256"]) is not None,
            "Invalid request fingerprint",
        )
        request = output / "requests" / task / event["payload_sha256"]
        require(request.resolve() == request, "Linked layout receipt")
        raw = (request / "payload.json").read_bytes()
        body = json.loads(raw)
        owner = json.loads((request / "owner.json").read_bytes())
        require(
            raw == encode(body)
            and preflight.sha256(raw[:-1]) == event["payload_sha256"],
            "Sealed layout request differs",
        )
        (row,) = trans.physical_ledger(request)["records"]
        receipt = row["receipt"]
        messages = checked(
            request / "calls" / event["phase"] / "messages.json",
            event["messages_sha256"],
        )
        require(
            row["origin"] == queue["execution_origin"]
            and row["stage"] == event["phase"]
            and row["messages_sha256"] == event["messages_sha256"]
            and json.loads(messages) == body["messages"]
            and row["receipt_sha256"] == event["receipt_sha256"]
            and row["raw_sha256"] == event["raw_sha256"]
            and receipt.get("request_id") == event["request_id"]
            and receipt.get("usage") == event["usage"]
            and receipt.get("http_ms") == event["http_ms"]
            and receipt.get("finish_reason") == event["finish_reason"]
            and owner["phase"] == event["phase"]
            and owner["payload_sha256"] == event["payload_sha256"]
            and owner["seat"].startswith(task + "/")
            and event["new_physical_attempts"]
            == (
                receipt.get("physical_attempts")
                if owner["seat"] == event["seat"]
                else 0
            )
            and (
                event["origin"] == "transport_unknown"
                or event["origin"]
                == ("new" if owner["seat"] == event["seat"] else "batch_reuse")
            ),
            "Layout result differs from its physical receipt",
        )


def merge_results(output, queue, cases, runtime, *, partial=False):
    roster, scoring_cases, seals = [], {}, []
    requests = {}
    for task, shared in cases.items():
        common = identity(shared, queue)
        roster.append(
            {
                name: common[name]
                for name in ("task_id", "family_id", "size", "input_sha256")
            }
        )
        arms = {}
        for arm in ARMS:
            result_path = output / "cases" / task / arm / "result.json"
            if not result_path.exists():
                require(partial, "Missing terminal layout seat")
                arms[arm] = unknown(shared, queue, arm, "not_executed")
                continue
            require(result_path.resolve() == result_path, "Linked layout result")
            raw = result_path.read_bytes()
            record = json.loads(raw)
            verify_result(output, shared, queue, arm, record, runtime.transport)
            for event in record["phase_calls"]:
                reply_id = event["request_id"]
                key = (task, event["payload_sha256"])
                require(
                    reply_id is None or requests.setdefault(reply_id, key) == key,
                    "Provider receipt was reused between unrelated layout requests",
                )
            arms[arm] = record
            seals.append(preflight.sha256(raw))
        scoring_cases[task] = {
            **common,
            "layout_ready": shared["layout_ready"],
            "arms": arms,
        }

    def read_native(task, arm):
        path = output / "cases" / task / arm / "native.jsonl"
        return path.read_bytes() if path.exists() else None

    return {
        **t06_layout_score.score(roster, scoring_cases, read_native=read_native),
        "execution_origin": queue["execution_origin"],
        "evidence_kind": queue["evidence_kind"],
    }, seals


def run(output, pin, *, release=None, fixtures=None):
    queue, cases, runtime = read_queue(output, pin)
    official = queue["execution_origin"] == "official_http"
    require(
        (release is not None and fixtures is None)
        if official
        else (fixtures is not None and release is None),
        "Official layouts need a signed release; rehearsal accepts only local fixture data",
    )
    completion = output / COMPLETE
    with ledger.seat_lock(output):
        fixture_rows = session(output, queue, pin, release if official else fixtures)
        if completion.is_file():
            return finish(output, queue, cases, runtime, pin)
        issue = (
            runtime.transport.make_deepseek_issue(env_var="FUSION_OFFICIAL_API_KEY")
            if official
            else None
        )
        runtime.pilot.stage._measure()
        shared_root = Path(queue["shared_root"])
        for task, arm in queue["assignments"]:
            shared = {
                **cases[task],
                "reason": cases[task].get("reason") or cases[task]["state"],
            }
            folder = output / "cases" / task
            result = folder / arm / "result.json"
            if result.exists():
                verify_result(
                    output,
                    shared,
                    queue,
                    arm,
                    json.loads(result.read_bytes()),
                    runtime.transport,
                )
                continue
            if not shared["layout_ready"]:
                save(result, unknown(shared, queue, arm, "upstream_unavailable"))
                continue
            for name, field in SHARED_FILES.items():
                if shared[field] is not None:
                    destination = folder / "shared" / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    ledger.export(
                        destination,
                        checked(
                            shared_root / "cases" / task / "shared" / name,
                            shared[field],
                        ),
                    )
            attempt = folder / arm / "attempt.json"
            recovering = attempt.exists()
            save(attempt, {"task_id": task, "arm": arm, "queue_sha256": pin})
            calls = LayoutCalls(
                output,
                task,
                arm,
                runtime,
                queue["execution_origin"],
                issue,
                fixture_rows,
                replay_only=recovering,
            )
            try:
                evaluator = (
                    recovering_evaluator(runtime.run_arm)
                    if recovering
                    else runtime.run_arm
                )
                record = evaluator(folder, shared, arm, calls)
            except Interrupted:
                require(
                    not (folder / arm / "native.jsonl").exists(),
                    "Interrupted layout has unsealed output; preserve it for custody verification",
                )
                record = unknown(shared, queue, arm, "not_executed")
                save(result, record)
            except Unconfirmed:
                save(
                    result,
                    unknown(shared, queue, arm, "transport_unknown", calls.events),
                )
                return {"state": "transport_unconfirmed", "layout_queue_sha256": pin}
            verify_result(output, shared, queue, arm, record, runtime.transport)
        return finish(output, queue, cases, runtime, pin)


def recovering_evaluator(evaluator):
    def put(path, value):
        if path.name == "result.json":
            value.update(
                layout_ms=None, observed_local_wall_ms=None, layout_processing_ms=None
            )
        evaluator.__globals__["put"](path, value)

    return FunctionType(
        evaluator.__code__,
        {**evaluator.__globals__, "put": put},
        argdefs=evaluator.__defaults__,
    )


def completion_record(queue, pin, report, seals):
    return {
        "schema": "t06-layout-complete-v1",
        "layout_queue_sha256": pin,
        "execution_origin": queue["execution_origin"],
        "seats": seals,
        "score_sha256": digest(report),
    }


def finish(output, queue, cases, runtime, pin):
    report, seals = merge_results(output, queue, cases, runtime)
    receipt = completion_record(queue, pin, report, seals)
    save(output / SCORE, report)
    save(output / COMPLETE, receipt)
    return {"state": "complete", "completion_sha256": digest(receipt), "score": report}


def inspect(output, pin):
    queue, cases, runtime = read_queue(output, pin)
    if (output / SESSION).exists():
        session(output, queue, pin, None)
    else:
        require(
            not (output / "cases").exists() and not (output / "requests").exists(),
            "Layout artifacts are missing execution provenance",
        )
    finished = (output / COMPLETE).is_file()
    report, seals = merge_results(output, queue, cases, runtime, partial=not finished)
    if not finished:
        return {"state": "partial", "sealed_seats": len(seals), "score": report}
    receipt = completion_record(queue, pin, report, seals)
    checked(output / SCORE, receipt["score_sha256"])
    checked(output / COMPLETE, digest(receipt))
    return {"state": "complete", "completion_sha256": digest(receipt), "score": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    for name in ("shared", "runner", "reference", "output"):
        prep.add_argument("--" + name, type=Path, required=True)
    prep.add_argument("--shared-sha256", required=True)
    for mode in ("execute", "rehearse", "inspect"):
        cmd = commands.add_parser(mode)
        cmd.add_argument("--output", type=Path, required=True)
        cmd.add_argument("--queue-sha256", required=True)
        if mode == "execute":
            cmd.add_argument("--release", type=Path, required=True)
            cmd.add_argument("--release-sha256", required=True)
            cmd.add_argument("--dispatch", action="store_true", required=True)
        if mode == "rehearse":
            cmd.add_argument("--fixtures", type=Path, required=True)
            cmd.add_argument("--fixtures-sha256", required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if args.command == "prepare":
        result = prepare(
            args.shared.resolve(),
            args.shared_sha256,
            args.runner.resolve(),
            args.reference.resolve(),
            output,
        )
    elif args.command == "execute":
        result = run(
            output,
            args.queue_sha256,
            release=(args.release.resolve(), args.release_sha256),
        )
    elif args.command == "rehearse":
        result = run(
            output,
            args.queue_sha256,
            fixtures=(args.fixtures.resolve(), args.fixtures_sha256),
        )
    else:
        result = inspect(output, args.queue_sha256)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
