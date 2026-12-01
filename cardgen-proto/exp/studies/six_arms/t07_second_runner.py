"""Register and verify T07 second-model evidence against the archived DeepSeek wire."""

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from math import isfinite
from os.path import normcase
from pathlib import Path
from statistics import median

from dataset.audit_common import unique_object

from . import t07_second_provider as second
from .content_choice import transport as ledger

PHASE = {"L1": "one_shot", "L6": "content"}
BASELINE_KIND = "T07/official-deepseek-reference/v1"
REGISTRATION_KIND = "T07/second-family-offline-registration/v1"
DISPATCH_KIND = "T07/second-family-dispatch-authorization/v1"
PAIR_COUNTS = ("both", "L1_only", "L6_only", "neither", "missing")
JOB_KEYS = {
    "task",
    "arm",
    "folder",
    "source_sha256",
    "registry_sha256",
    "prompt_sha256",
}
SHA256 = re.compile(r"[0-9a-f]{64}")
PREFIX = "本次输入："
SEATS = 40


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique_object)


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_sha256(value):
    return ledger.sha(canonical(value))


def valid_digest(digest):
    return isinstance(digest, str) and SHA256.fullmatch(digest) is not None


def verified(path, expected):
    require(valid_digest(expected), f"Missing SHA-256 for {path.name}")
    raw = path.read_bytes()
    require(ledger.sha(raw) == expected, f"Registered bytes changed: {path.name}")
    return raw


def checked_messages(root, job):
    phase = PHASE[job["arm"]]
    path = root / job["folder"] / "calls" / phase / "messages.json"
    require(
        path.resolve() == path, "Linked request evidence is outside its assigned seat"
    )
    raw = verified(path, job["prompt_sha256"])
    messages = parse(raw)
    require(
        ledger.wire(messages) == raw, "Archive is not the registered transport encoding"
    )
    require(
        isinstance(messages, list) and len(messages) == 2,
        "Expected two initial messages",
    )
    system, user = messages
    require(
        system.get("role") == "system" and user.get("role") == "user",
        "Wrong prompt roles",
    )
    content = user.get("content")
    require(
        isinstance(content, str) and content.startswith(PREFIX),
        "Missing business input",
    )
    body = parse(content.removeprefix(PREFIX))
    require(
        isinstance(body, dict) and set(body) == {"source"}, "Unexpected input contract"
    )
    require(
        canonical_sha256(body["source"]) == job["source_sha256"],
        "Prompt business source differs",
    )
    return messages, body["source"]


def checked_prompt(root, job):
    messages, _ = checked_messages(root, job)
    return ledger.sha(ledger.wire(messages[1]))


def validate_job(job, seen):
    require(
        isinstance(job, dict) and set(job) == JOB_KEYS, "Unexpected frozen job fields"
    )
    task, arm = job["task"], job["arm"]
    require(isinstance(task, str) and bool(task), "Missing task identity")
    require(arm in PHASE and (task, arm) not in seen, "Unexpected or duplicate seat")
    require(
        job["folder"] == ledger.sha(task.encode()) + "/" + arm,
        "Wrong assigned seat folder",
    )
    require(valid_digest(job["registry_sha256"]), "Missing registry identity")
    seen.add((task, arm))


def build_registration(
    baseline_root, baseline_plan_sha256, provider_config, *, synthetic=False
):
    """Bind the second profile to all 40 verified requests, without copying prompts."""
    root = Path(baseline_root).resolve()
    provider = second.Provider.from_registration(provider_config)
    plan = parse(verified(root / "plan.json", baseline_plan_sha256))
    require(plan.get("kind") == BASELINE_KIND, "Unexpected reference protocol")
    scope = {
        key: plan.get(key)
        for key in ("input_manifest_sha256", "inputs_sha256", "formal_plan_sha256")
    }
    require(
        all(valid_digest(digest) for digest in scope.values()),
        "Incomplete reference locks",
    )
    jobs = plan.get("jobs")
    require(
        isinstance(jobs, list) and len(jobs) == SEATS, "Expected the original 40 seats"
    )
    seen, order = set(), Counter()
    for left, right in zip(jobs[::2], jobs[1::2], strict=True):
        validate_job(left, seen)
        validate_job(right, seen)
        require(
            left["task"] == right["task"] and left["arm"] != right["arm"],
            "Pair order changed",
        )
        require(
            left["registry_sha256"] == right["registry_sha256"], "Pair registry changed"
        )
        left_user = checked_prompt(root, left)
        right_user = checked_prompt(root, right)
        require(
            left_user == right_user,
            "L1 and L6 have different archived business messages",
        )
        order[left["arm"]] += 1
    require(order == {"L1": 10, "L6": 10}, "Original pair order is not balanced")
    require(
        len({job["prompt_sha256"] for job in jobs}) == SEATS, "Repeated prompt identity"
    )
    return {
        "schema": REGISTRATION_KIND,
        "baseline_plan_sha256": baseline_plan_sha256,
        "baseline_scope": scope,
        "paired_first": dict(order),
        "provider": asdict(provider),
        "wire_without_messages": {
            key: value
            for key, value in provider.payload([]).items()
            if key != "messages"
        },
        "provider_adapter_sha256": ledger.sha(Path(second.__file__).read_bytes()),
        "transport_ledger_sha256": ledger.sha(Path(ledger.__file__).read_bytes()),
        "runner_sha256": ledger.sha(Path(__file__).read_bytes()),
        "expected_origin": "injected_unknown" if synthetic else "official_http",
        "official_send_enabled": False,
        "jobs": jobs,
    }


def validate_exports(folder, row):
    stage = folder / "calls" / row["stage"]
    require(stage.resolve() == stage, "Linked ledger projection")
    verified(stage / "messages.json", row["messages_sha256"])
    expected = {
        key: row[key] for key in ("stage", "local_request_id", "messages_sha256")
    }
    intent = parse((stage / "intent.json").read_bytes())
    require(
        set(intent) == set(expected) | {"started_utc"}
        and all(intent[key] == value for key, value in expected.items())
        and isinstance(intent["started_utc"], str),
        "Intent export differs",
    )
    seal = parse((stage / "seal.json").read_bytes())
    require(
        seal
        == {
            **intent,
            **{key: row[key] for key in ("state", "raw_sha256", "receipt_sha256")},
        },
        "Seal export differs",
    )
    receipt = verified(stage / "call.json", row["receipt_sha256"])
    require(parse(receipt) == row["receipt"], "Receipt export differs")
    response = stage / "response.txt"
    if row["state"] == "completed":
        verified(response, row["raw_sha256"])
    else:
        require(
            row["raw_sha256"] is None and not response.exists(),
            "Failed seat has a reply",
        )


def validate_completed(receipt, profile):
    require(
        receipt.get("requested_model")
        == receipt.get("returned_model")
        == profile["model"]
        and receipt.get("provider_family") == profile["family"],
        "Provider response model or family differs from registration",
    )
    require(receipt.get("http_status") == 200, "Completed receipt lacks HTTP success")
    require(
        type(receipt.get("physical_attempts")) is int
        and receipt["physical_attempts"] == 1,
        "Expected exactly one attempt",
    )
    identifier = receipt.get("request_id")
    require(
        isinstance(identifier, str) and bool(identifier.strip()),
        "Missing provider response identity",
    )
    usage = receipt.get("usage")
    if usage is not None:
        require(
            second.standardized_usage(usage) is not None,
            "Recorded token usage does not reconcile",
        )


def check_inventory(root, jobs):
    if not root.exists():
        return
    expected = defaultdict(set)
    for job in jobs:
        folder, arm = job["folder"].split("/")
        expected[folder].add(arm)
    require(root.is_dir(), "Evidence root is not a directory")
    for directory in root.iterdir():
        if directory.name == ".seat.lock" and directory.is_file():
            continue
        require(
            directory.is_dir() and directory.name in expected,
            "Unregistered evidence folder",
        )
        require(directory.resolve() == directory, "Linked evidence folder")
        for seat in directory.iterdir():
            require(
                seat.is_dir() and seat.name in expected[directory.name],
                "Unregistered evidence seat",
            )


def _read_call(root, job, registration):
    folder = root / job["folder"]
    require(folder.resolve() == folder, "Linked evidence seat")
    call_root = folder / "calls"
    database = call_root / "ledger.sqlite3"
    require(database.resolve() == database, "Linked evidence ledger")
    phase = PHASE[job["arm"]]
    if call_root.is_dir():
        require(
            all(p.name == phase for p in call_root.iterdir() if p.is_dir()),
            "Unregistered call phase",
        )
    calls = ledger.physical_ledger(folder)["records"]
    if not calls:
        return None
    require(len(calls) == 1, "More than one recorded call for a seat")
    (row,) = calls
    require(
        row["stage"] == phase
        and row["messages_sha256"] == job["prompt_sha256"]
        and row["origin"] == registration["expected_origin"],
        "Stage, prompt, or transport origin differs from registration",
    )
    if row["state"] != "pending":
        validate_exports(folder, row)
        if row["state"] == "completed":
            validate_completed(row["receipt"], registration["provider"])
    return row


def _audit_run(artifact_root, registration):
    """Inspect local terminal and pending records. Transport success does not score a card."""
    root = Path(artifact_root).resolve()
    jobs = registration["jobs"]
    check_inventory(root, jobs)
    states, intent_ids, provider_ids, replies = Counter(), set(), set(), {}
    for job in jobs:
        row = _read_call(root, job, registration)
        if row is None:
            states["unstarted"] += 1
            continue
        replies[job["folder"]] = row
        local = row["local_request_id"]
        require(local not in intent_ids, "Repeated local request intent")
        intent_ids.add(local)
        receipt = row["receipt"]
        provider = receipt.get("request_id")
        if provider is not None:
            require(provider not in provider_ids, "Repeated provider response identity")
            provider_ids.add(provider)
        states[row["state"]] += 1
    return {
        "assigned": len(jobs),
        "recorded_intents": len(intent_ids),
        "verified_provider_replies": states["completed"],
        "missing_provider_replies": len(jobs) - states["completed"],
        "unique_provider_response_ids": len(provider_ids),
        "pending": states["pending"],
        "failed": states["failed"],
        "unstarted": states["unstarted"],
        "official_send_enabled": False,
    }, replies


def audit_run(artifact_root, registration):
    return _audit_run(artifact_root, registration)[0]


def separate(output, baseline):
    require(
        not output.is_relative_to(baseline) and not baseline.is_relative_to(output),
        "Use a separate second-family evidence root",
    )


def registration_bytes(registration):
    return canonical(registration) + b"\n"


def execution_root_sha256(path):
    return ledger.sha(normcase(str(path.resolve())).encode("utf-8"))


def verify_authorization(path, pin, registration, output):
    authorization = parse(verified(path, pin))
    require(
        isinstance(authorization, dict)
        and authorization
        == {
            "schema": DISPATCH_KIND,
            "approved_by": authorization.get("approved_by"),
            "provider_and_input_transfer_authorized": True,
            "registration_sha256": ledger.sha(registration_bytes(registration)),
            "execution_root_sha256": execution_root_sha256(output),
        }
        and isinstance(authorization["approved_by"], str)
        and bool(authorization["approved_by"].strip())
        and authorization["provider_and_input_transfer_authorized"] is True,
        "Missing separately pinned authorization for this provider, input and output",
    )


def execute_registered(
    baseline, output, registration, *, dispatch=False, authorization=None, issue=None
):
    """Make one attempt per newly reached seat, stopping on uncertain transport."""
    baseline, output = Path(baseline).resolve(), Path(output).resolve()
    separate(output, baseline)
    origin = registration["expected_origin"]
    require(
        build_registration(
            baseline,
            registration["baseline_plan_sha256"],
            registration["provider"],
            synthetic=origin == "injected_unknown",
        )
        == registration,
        "Queue or transport settings differ from the pinned registration",
    )
    if origin == "official_http":
        require(
            dispatch is True and authorization is not None and issue is None,
            "Official sending requires explicit independently authorized dispatch",
        )
        auth_file, auth_sha = authorization
        separate(Path(auth_file).resolve(), output)
        verify_authorization(auth_file, auth_sha, registration, output)
        issue = second.make_issue(
            second.Provider.from_registration(registration["provider"]), ledger
        )
    else:
        require(
            origin == "injected_unknown"
            and dispatch is False
            and authorization is None
            and callable(issue)
            and getattr(issue, "transport_origin", None) != "official_http",
            "A synthetic queue requires an injected local transport only",
        )
    # Verify every registered prompt before creating any new intent.
    prompts = {
        job["folder"]: checked_messages(baseline, job)[0]
        for job in registration["jobs"]
    }
    output.mkdir(parents=True, exist_ok=True)
    calls, stop = 0, None
    with ledger.seat_lock(output):
        _, previous = _audit_run(output, registration)
        ids = {
            row["receipt"]["request_id"]
            for row in previous.values()
            if row["receipt"].get("request_id") is not None
        }
        for job in registration["jobs"]:
            folder = job["folder"]
            if folder in previous:
                continue
            caller = ledger.make_caller(output / folder, issue, origin=origin)
            calls += 1
            try:
                caller(PHASE[job["arm"]], prompts[folder])
            except ledger.TransportUncertain:
                stop = "transport_unconfirmed"
                break
            row = _read_call(output, job, registration)
            identifier = row["receipt"]["request_id"]
            require(identifier not in ids, "Repeated provider response identity")
            ids.add(identifier)
        audit = audit_run(output, registration)
    return {
        **audit,
        "authorized_official_dispatch": origin == "official_http",
        "execution_origin": origin,
        "new_intents": calls,
        "stop_reason": stop,
    }


def _registry(job, source, registries):
    value = registries.get(job["task"])
    require(
        isinstance(value, dict)
        and canonical_sha256(value) == job["registry_sha256"]
        and canonical(value.get("data_model")) == canonical(source["sample_data"]),
        "Frozen scorer registry does not match the prompt and assigned seat",
    )
    return value


def _score_reply(evaluator, job, messages, source, registry, wire, receipt):
    called = False

    def reply(phase, actual_messages):
        nonlocal called
        require(
            not called
            and phase == PHASE[job["arm"]]
            and ledger.wire(actual_messages) == ledger.wire(messages),
            "Frozen evaluator requested another phase or another prompt",
        )
        called = True
        return {"raw": wire, "receipt": receipt}

    result = evaluator.execute_case(job["arm"], source, reply, registry_case=registry)
    model_stages = [
        stage for stage in result["stages"] if stage.get("receipt") is not None
    ]
    require(
        called
        and result["source_canonical_sha256"] == job["source_sha256"]
        and len(model_stages) == 1
        and model_stages[0]["stage"] == PHASE[job["arm"]]
        and model_stages[0]["receipt"] == receipt
        and model_stages[0]["raw_sha256"] == ledger.sha(wire),
        "Frozen evaluator did not consume the recorded response on the assigned input",
    )
    for key in ("first_native", "final_native"):
        artifact = result.get(key)
        if artifact is not None:
            require(
                ledger.sha(artifact["text"].encode("utf-8")) == artifact["sha256"],
                "Frozen evaluator returned inconsistent artifact bytes",
            )
    missing = result["status"] in {
        "callback_failed",
        "execution_error",
        "geometry_unknown",
    }
    artifact = result.get("first_native")
    first_failed = artifact is not None and bool(artifact["checks"]["errors"])
    direct = bool(
        artifact
        and not first_failed
        and (result.get("exit") or {}).get("status") == "no_change"
    )
    first = False if first_failed else None if missing else direct
    final = None if missing else result["status"] == "accepted"
    require(
        final is not True or result["final_native"] is not None,
        "Frozen evaluator did not produce the accepted checkpoint artifact",
    )
    return {"first": first, "final": final}


def _pairs(registration, results):
    paired, bounds = {}, {}
    for point in ("first", "final"):
        counts = Counter(dict.fromkeys(PAIR_COUNTS, 0))
        lo = hi = 0
        for left, right in zip(
            registration["jobs"][::2], registration["jobs"][1::2], strict=True
        ):
            flags = {
                job["arm"]: results.get(job["folder"], {}).get(point)
                for job in (left, right)
            }
            a, b = flags["L1"], flags["L6"]
            lo += (b is True) - (a is not False)
            hi += (b is not False) - (a is True)
            label = (
                "missing"
                if a is None or b is None
                else {
                    (True, True): "both",
                    (True, False): "L1_only",
                    (False, True): "L6_only",
                    (False, False): "neither",
                }[a, b]
            )
            counts[label] += 1
        paired[point] = dict(counts)
        bounds[point] = {"L6_minus_L1_count_bounds": [lo, hi]}
    return paired, bounds


def _reference_bounds(reference, registration):
    require(
        reference["schema"] == "extension20-deepseek-reference-v1"
        and reference["source_sha256"]["experiment_plan"]
        == registration["baseline_plan_sha256"],
        "DeepSeek summary is not for this frozen T07 request plan",
    )
    bounds = {}
    for point, counts in reference["paired_technical_acceptance"].items():
        require(
            point in {"first", "final"}
            and set(counts) == set(PAIR_COUNTS)
            and all(type(n) is int and n >= 0 for n in counts.values())
            and sum(counts.values()) == SEATS // 2,
            "Invalid published DeepSeek pair counts",
        )
        observed = counts["L6_only"] - counts["L1_only"]
        missing = counts["missing"]
        bounds[point] = {
            "L6_minus_L1_count_bounds": [observed - missing, observed + missing]
        }
    require(set(bounds) == {"first", "final"}, "Incomplete DeepSeek checkpoint counts")
    return bounds


def _receipt_resources(registration, replies):
    output = {}
    for arm in PHASE:
        receipt_rows = [
            replies[job["folder"]]
            for job in registration["jobs"]
            if job["arm"] == arm and job["folder"] in replies
        ]
        http = []
        usage = []
        for row in receipt_rows:
            receipt = row["receipt"]
            http_ms = receipt.get("http_ms")
            if type(http_ms) in (int, float) and isfinite(http_ms) and http_ms >= 0:
                http.append(http_ms)
            meters = second.standardized_usage(receipt.get("usage"))
            if row["state"] == "completed" and meters is not None:
                usage.append(meters)
        output[arm] = {
            "http_ms_median": median(http) if http else None,
            "http_ms_metered": len(http),
            "token_metered": len(usage),
            **{
                field: sum(values[field] for values in usage) if usage else None
                for field in second.METERS
            },
        }
    return output


def score_registered(
    baseline, output, registration, evaluator, registries, *, reference=None
):
    """Replay only sealed responses using the original L1/L6 technical evaluator."""
    baseline, output = Path(baseline).resolve(), Path(output).resolve()
    separate(output, baseline)
    require(
        isinstance(registries, dict)
        and registries.keys() == {job["task"] for job in registration["jobs"]},
        "Expected only the 20 registered T07 scoring registries",
    )
    ref = _reference_bounds(reference, registration) if reference is not None else None
    if registration["expected_origin"] == "official_http":
        require(
            ref is not None, "Official scoring requires the pinned DeepSeek summary"
        )
    audit, replies = _audit_run(output, registration)
    scores = {}
    for job in registration["jobs"]:
        messages, source = checked_messages(baseline, job)
        registry = _registry(job, source, registries)
        folder = job["folder"]
        row = replies.get(folder)
        if row is None or row["state"] != "completed":
            continue
        path = output / folder / "calls" / row["stage"] / "response.txt"
        wire = verified(path, row["raw_sha256"])
        scores[folder] = _score_reply(
            evaluator, job, messages, source, registry, wire, row["receipt"]
        )
    paired, bounds = _pairs(registration, scores)
    return {
        "schema": "extension20-second-family-technical-v1",
        "origin": registration["expected_origin"],
        "scored_seats": len(scores),
        "paired_technical_acceptance": paired,
        "pairs": bounds,
        "direction_comparison": second.compare_directions(
            {"pairs": ref}, {"pairs": bounds}
        )
        if ref is not None
        else None,
        "transport": audit,
        "receipt_resources": _receipt_resources(registration, replies),
    }


def frozen_evaluator(root, registration):
    """Reuse the evaluator and dependencies of the six-arm release T07 references."""
    from .matched_structure_repeats import load_batch

    expected = registration["baseline_scope"]["formal_plan_sha256"]
    raw = (root / "live/plan.json").read_bytes()
    require(
        expected in {ledger.sha(raw), canonical_sha256(parse(raw))},
        "Frozen technical evaluator plan differs from the T07 reference",
    )
    prep, plan_sha, _, _ = load_batch(root)
    require(
        expected in {ledger.sha(raw), plan_sha},
        "Loaded technical evaluator does not match the registered formal plan",
    )
    return prep.engine


def frozen_registries(path, registration):
    """Read registries directly from the independently pinned original input JSONL."""
    jobs = {job["task"]: job for job in registration["jobs"]}
    registries = {}
    for line in verified(
        path, registration["baseline_scope"]["inputs_sha256"]
    ).splitlines():
        row = parse(line)
        require(isinstance(row, dict), "Invalid frozen input row")
        task = row.get("task_id")
        registry = row.get("registry_case")
        require(
            isinstance(task, str)
            and task in jobs
            and task not in registries
            and row.get("source_sha256") == jobs[task]["source_sha256"]
            and isinstance(registry, dict)
            and canonical_sha256(registry) == jobs[task]["registry_sha256"],
            "Frozen input row differs from its registered T07 source or registry",
        )
        registries[task] = registry
    require(registries.keys() == jobs.keys(), "Incomplete frozen T07 input roster")
    return registries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("prepare", "check", "inspect", "execute", "score")
    )
    for arg in ("baseline-root", "provider-config", "registration"):
        parser.add_argument("--" + arg, type=Path, required=True)
    for arg in ("baseline-plan-sha256", "provider-config-sha256"):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--registration-sha256")
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--dispatch", action="store_true")
    parser.add_argument("--authorization", type=Path)
    parser.add_argument("--authorization-sha256")
    parser.add_argument("--scorer-formal-root", type=Path)
    parser.add_argument("--frozen-inputs", type=Path)
    parser.add_argument("--reference-summary", type=Path)
    parser.add_argument("--reference-summary-sha256")
    args = parser.parse_args()
    baseline, output = args.baseline_root.resolve(), args.registration.resolve()
    separate(output, baseline)
    config = parse(verified(args.provider_config, args.provider_config_sha256))
    registration = build_registration(
        baseline, args.baseline_plan_sha256, config, synthetic=args.synthetic
    )
    evidence = registration_bytes(registration)
    digest = ledger.sha(evidence)
    if args.command == "prepare":
        with output.open("xb") as out:
            out.write(evidence)
    else:
        require(
            verified(output, args.registration_sha256) == evidence,
            "Registration drifted",
        )
    summary = {
        "registration_sha256": digest,
        "assigned": len(registration["jobs"]),
        "official_send_enabled": False,
    }
    if args.command in {"inspect", "execute", "score"}:
        require(
            args.artifact_root is not None,
            "Provide the independent second-family evidence directory",
        )
        root = args.artifact_root.resolve()
        separate(root, baseline)
        if args.command == "inspect":
            summary.update(audit_run(root, registration))
        elif args.command == "execute":
            require(
                args.authorization is not None
                and args.authorization_sha256 is not None,
                "Provide the independently pinned dispatch authorization",
            )
            summary.update(
                execute_registered(
                    baseline,
                    root,
                    registration,
                    dispatch=args.dispatch,
                    authorization=(args.authorization, args.authorization_sha256),
                )
            )
        else:
            require(
                args.scorer_formal_root is not None
                and args.frozen_inputs is not None
                and args.reference_summary is not None
                and args.reference_summary_sha256 is not None,
                "Provide the frozen evaluator, original inputs JSONL and pinned baseline report",
            )
            summary = score_registered(
                baseline,
                root,
                registration,
                frozen_evaluator(args.scorer_formal_root.resolve(), registration),
                frozen_registries(args.frozen_inputs, registration),
                reference=parse(
                    verified(args.reference_summary, args.reference_summary_sha256)
                ),
            )
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
