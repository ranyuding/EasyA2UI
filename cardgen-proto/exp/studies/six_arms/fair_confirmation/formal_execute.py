"""Execute a pinned confirmation queue and read its sealed private outcomes."""

import json
import os
from pathlib import Path

from ..content_choice import transport
from ..t06_preflight import separate, unique_object
from . import cache_diagnostics, cohort, formal_prepare, runner

EXECUTION_SCHEMA = "six-arm-confirmation-execution-v1"


def _canonical(path):
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError("Linked or noncanonical execution path")
    return path


def _read(path):
    return json.loads(_canonical(path).read_bytes(), object_pairs_hook=unique_object)


def _write(path, value):
    transport.export(_canonical(path), transport.wire(value))


def _dir(path):
    path = _canonical(path)
    path.mkdir(exist_ok=True)
    return path


def _load_execution(output, plan_sha256):
    execution = _read(output / "execution.json")
    plan = execution["plan"]
    if (
        execution["schema"] != EXECUTION_SCHEMA
        or runner.digest(plan) != plan_sha256
        or execution["plan_sha256"] != plan_sha256
    ):
        raise ValueError("Execution does not match the pinned plan")
    purposes = {"rehearsal": "synthetic", "confirmation": "official_http"}
    origin = execution["transport_origin"]
    supported = {
        "synthetic": {"mode": "synthetic_rehearsal"},
        "official_http": {
            "mode": "official_http",
            "api": transport.API,
            "model": transport.MODEL,
            "temperature": 0,
            "thinking": False,
            "max_tokens": 8192,
            "workers": 1,
            "max_attempts_per_stage": 1,
        },
    }
    if (
        origin not in supported
        or origin != purposes.get(plan["purpose"])
        or plan["provider"] != supported[origin]
    ):
        raise ValueError("Execution transport differs from the release purpose")
    roster = plan["roster"]
    if any(not cohort._identifier(case) for case in roster):
        raise ValueError("Unsafe case identifier in the execution plan")
    expected = {(case, arm) for case in roster for arm in runner.ARMS}
    if (
        not expected
        or len(plan["queue"]) != len(expected)
        or {tuple(seat) for seat in plan["queue"]} != expected
    ):
        raise ValueError("Execution plan must register one seat per case and arm")
    for existing in _canonical(output / "seats").iterdir():
        case_dir = _canonical(existing)
        if case_dir.name not in roster or not case_dir.is_dir():
            raise ValueError("Unregistered entry in the execution seats")
        for arm_dir in case_dir.iterdir():
            if _canonical(arm_dir).name not in runner.ARMS or not arm_dir.is_dir():
                raise ValueError("Unregistered arm in the execution seats")
    return execution


def _identity(execution, case, arm):
    return {
        "plan_sha256": execution["plan_sha256"],
        "case": case,
        "arm": arm,
        "source_sha256": execution["plan"]["roster"][case]["source_sha256"],
        "transport_origin": execution["transport_origin"],
    }


def _ledger(folder, origin):
    calls = _canonical(folder / "calls")
    _canonical(calls / "ledger.sqlite3")
    ledger = transport.physical_ledger(folder)
    for item in ledger["records"]:
        if item["origin"] != origin:
            raise ValueError("Seat contains transport evidence from a different origin")
        if item["stage"] not in ("one_shot", *runner.STAGES):
            raise ValueError("Unregistered stage in the transport ledger")
        path = _canonical(calls / item["stage"])
        projections = {
            "messages.json": item["messages_sha256"],
            "response.txt": item["raw_sha256"],
            "call.json": item["receipt_sha256"],
        }
        for name, digest in projections.items():
            artifact = _canonical(path / name)
            if artifact.exists() and transport.sha(artifact.read_bytes()) != digest:
                raise ValueError(
                    "Projected transport bytes differ from the sealed ledger"
                )
    return ledger


def _reply(raw, receipt, origin):
    model = receipt["returned_model"]
    if origin == "official_http" and (
        model != transport.MODEL
        or receipt["requested_model"] != transport.MODEL
        or receipt["http_status"] != 200
        or receipt["physical_attempts"] != 1
    ):
        raise ValueError(
            "Reply does not match the registered provider and request count"
        )
    # The ledger preserves raw usage. Missing counters do not invalidate a
    # received answer or become an observed zero.
    usage = receipt.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    counts = [
        value if type(value) is int and value >= 0 else None
        for value in (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    ]
    return runner.ModelReply(
        raw,
        model,
        receipt["request_id"],
        *counts,
    )


def _receipt_fields(item, origin):
    if item["state"] != "completed":
        return {}
    try:
        reply = _reply("", item["receipt"], origin)
    except (KeyError, TypeError, ValueError):
        return {}
    return reply.receipt_fields()


def _interrupted(identity, ledger):
    return {
        "arm": identity["arm"],
        "source_sha256": identity["source_sha256"],
        "status": "execution_interrupted",
        "timing_status": "interrupted",
        "generation_ms": None,
        "common_exit_ms": None,
        "first_native": None,
        "final_native": None,
        "first_technical": None,
        "final_technical": None,
        "stages": [
            {
                "stage": item["stage"],
                "model_intents": 1,
                **_receipt_fields(item, identity["transport_origin"]),
            }
            for item in ledger["records"]
        ],
    }


def _seat_seal(identity, attempt, result, ledger, result_sha256):
    if any(attempt.get(key) != value for key, value in identity.items()):
        raise ValueError("Attempt does not match the registered seat")
    for key in ("arm", "source_sha256"):
        if result[key] != identity[key]:
            raise ValueError("Outcome source or arm differs from the registered seat")
    observed = [row for row in result["stages"] if row["model_intents"]]
    if [row["stage"] for row in observed] != [
        record["stage"] for record in ledger["records"]
    ]:
        raise ValueError("Outcome model intents differ from the transport ledger")
    receipt_keys = ("model", "provider_receipt", "input_tokens", "output_tokens")
    for row, item in zip(observed, ledger["records"], strict=True):
        recorded = {key: row[key] for key in receipt_keys if key in row}
        if recorded != _receipt_fields(item, identity["transport_origin"]):
            raise ValueError(
                "Outcome provider receipt differs from the transport ledger"
            )
        if "wire_sha256" in row and row["wire_sha256"] != item["raw_sha256"]:
            raise ValueError("Outcome response bytes differ from the transport ledger")
    return {
        "schema": "six-arm-confirmation-seat-seal-v1",
        "execution": runner.digest(identity),
        "attempt_sha256": runner.digest(attempt),
        "result_sha256": result_sha256,
        "ledger_sha256": runner.digest(ledger),
    }


def _recorded_seat(folder, identity, *, recover=False):
    attempt = _read(folder / "attempt.json")
    ledger = _ledger(folder, identity["transport_origin"])
    result_path = folder / "result.json"
    seal_path = folder / "seal.json"
    if not result_path.exists() and recover and not seal_path.exists():
        result = _interrupted(identity, ledger)
        _write(result_path, result)
    result_bytes = _canonical(result_path).read_bytes()
    result = json.loads(result_bytes, object_pairs_hook=unique_object)
    seal = _seat_seal(identity, attempt, result, ledger, transport.sha(result_bytes))
    if not seal_path.exists() and recover:
        _write(seal_path, seal)
    elif _read(seal_path) != seal:
        raise ValueError("Seat result or ledger differs from its execution seal")
    return result, runner.digest(seal), ledger


def _execute_seat(engine, folder, identity, source, issue):
    caller = transport.make_caller(folder, issue, origin=identity["transport_origin"])

    def callback(arm, stage, messages):
        if arm != identity["arm"]:
            raise RuntimeError("Attempted to dispatch a different registered arm")
        try:
            response = caller(stage, messages)
            return _reply(
                response["raw"], response["receipt"], identity["transport_origin"]
            )
        except transport.EvidenceMismatch as exc:
            raise RuntimeError("Cannot verify the transport ledger") from exc
        except (transport.TransportUncertain, KeyError, TypeError, ValueError):
            raise runner.TransportUnconfirmed from None

    result = runner.execute_case(engine, identity["arm"], source, callback)
    _write(folder / "result.json", {**result, "timing_status": "continuous"})


def _complete(execution, seals):
    return {
        "schema": "six-arm-confirmation-complete-v1",
        "execution_sha256": runner.digest(execution),
        "seat_seals": seals,
    }


def read_completed(output, plan_sha256, *, run_sha256=None, include_cache=False):
    """Verify sealed outcomes and optionally tally cache usage from the same ledgers."""
    if include_cache and run_sha256 is None:
        raise ValueError("Cache diagnostics require the externally supplied run digest")
    output = _canonical(output)
    execution = _load_execution(output, plan_sha256)
    rows, seals = [], []
    cache = (
        cache_diagnostics.CacheDiagnostics(execution["transport_origin"])
        if include_cache
        else None
    )
    positions = {}
    for case, arm in execution["plan"]["queue"]:
        if cache is not None:
            positions[case] = positions.get(case, 0) + 1
        folder = _canonical(output / "seats" / case / arm)
        if (folder / "seal.json").exists():
            result, digest, ledger = _recorded_seat(
                folder, _identity(execution, case, arm)
            )
            rows.append((case, result))
            seals.append(digest)
            if cache is not None:
                cache.record(arm, positions[case], ledger["records"])
    completion = output / "complete.json"
    if run_sha256 is not None or completion.exists():
        expected = _complete(execution, seals)
        if (
            len(rows) != len(execution["plan"]["queue"])
            or _read(completion) != expected
        ):
            raise ValueError("Completed seats differ from the run manifest")
        if run_sha256 is not None and runner.digest(expected) != run_sha256:
            raise ValueError(
                "Completed run differs from the externally supplied digest"
            )
    if cache is not None:
        return execution, rows, cache.report()
    return execution, rows


def run_registered(
    engine,
    input_root,
    history_file,
    release_file,
    output,
    *,
    release_sha256,
    plan_sha256,
    answers_root,
    rehearsal=False,
    issue=None,
    dispatch=False,
):
    """Advance only pinned, unattempted seats. A previous interruption stays unknown."""
    if type(rehearsal) is not bool or type(dispatch) is not bool:
        raise TypeError("Execution permissions must be booleans")
    if rehearsal:
        if (
            dispatch
            or not callable(issue)
            or getattr(issue, "transport_origin", None) == "official_http"
        ):
            raise ValueError("Rehearsal requires only a local fixture transport")
        origin = "synthetic"
    else:
        if not dispatch or issue is not None:
            raise ValueError(
                "Confirmation requires explicit official-provider dispatch"
            )
        origin = "official_http"
    input_root, history_file, release_file, output, answers_root = map(
        _canonical, (input_root, history_file, release_file, output, answers_root)
    )
    separate(input_root, history_file, release_file, output, answers_root)
    separate(output, Path(__file__).resolve().parents[5])
    plan, sources = formal_prepare.load_registered_queue(
        engine,
        input_root,
        history_file,
        release_file,
        release_sha256=release_sha256,
        plan_sha256=plan_sha256,
        rehearsal=rehearsal,
    )
    if not rehearsal and plan[
        "execution_root_sha256"
    ] != formal_prepare.execution_root_signature(output):
        raise ValueError("Execution output differs from the custodian's pinned root")
    execution = {
        "schema": EXECUTION_SCHEMA,
        "plan_sha256": plan_sha256,
        "plan": plan,
        "transport_origin": origin,
    }
    output.mkdir(parents=True, exist_ok=True)
    _canonical(output / ".seat.lock")
    with transport.seat_lock(output):
        if any(
            _canonical(item).name
            not in {".seat.lock", "execution.json", "complete.json", "seats"}
            for item in output.iterdir()
        ):
            raise ValueError("Unregistered entry in the private execution output")
        _write(output / "execution.json", execution)
        seats_path = _dir(output / "seats")
        if (output / "complete.json").exists():
            read_completed(output, plan_sha256)
            complete = _read(output / "complete.json")
            return {
                "seats": len(plan["queue"]),
                "stop_reason": None,
                "run_sha256": runner.digest(complete),
            }
        _load_execution(output, plan_sha256)
        if not rehearsal:
            if not os.environ.get("DEEPSEEK_API_KEY"):
                raise RuntimeError("The registered official credential is unavailable")
            issue = transport.make_deepseek_issue()
        seals = []
        stop_reason = None
        for case, arm in plan["queue"]:
            identity = _identity(execution, case, arm)
            folder = _dir(_dir(seats_path / case) / arm)
            attempt = folder / "attempt.json"
            fresh = not attempt.exists()
            if fresh:
                if any(folder.iterdir()):
                    raise ValueError("Seat has evidence without a registered attempt")
                source = sources[case]
                if runner.digest(source) != identity["source_sha256"]:
                    raise ValueError(
                        "Runner source no longer matches the registered seat"
                    )
                _write(attempt, {**identity, "started_utc": transport.utc()})
                _execute_seat(engine, folder, identity, source, issue)
            result, digest, _ = _recorded_seat(folder, identity, recover=True)
            seals.append(digest)
            if (
                fresh
                and result["status"] == "transport_unconfirmed"
                and len(seals) < len(plan["queue"])
            ):
                stop_reason = "transport_unconfirmed"
                break
        run_sha = None
        if len(seals) == len(plan["queue"]):
            complete = _complete(execution, seals)
            _write(output / "complete.json", complete)
            run_sha = runner.digest(complete)
    return {"seats": len(seals), "stop_reason": stop_reason, "run_sha256": run_sha}
