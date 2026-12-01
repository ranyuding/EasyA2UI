"""Register and verify T07 second-model evidence against the archived DeepSeek wire."""

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

from dataset.audit_common import unique_object

from . import t07_second_provider as second
from .content_choice import transport as ledger

PHASE = {"L1": "one_shot", "L6": "content"}
BASELINE_KIND = "T07/official-deepseek-reference/v1"
REGISTRATION_KIND = "T07/second-family-offline-registration/v1"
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


def checked_prompt(root, job):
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
    return ledger.sha(ledger.wire(user))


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


def audit_run(artifact_root, registration):
    """Inspect local terminal and pending records. Transport success does not score a card."""
    root = Path(artifact_root).resolve()
    jobs = registration["jobs"]
    check_inventory(root, jobs)
    states, intent_ids, provider_ids = Counter(), set(), set()
    for job in jobs:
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
            states["unstarted"] += 1
            continue
        require(len(calls) == 1, "More than one recorded call for a seat")
        (row,) = calls
        require(
            row["stage"] == phase
            and row["messages_sha256"] == job["prompt_sha256"]
            and row["origin"] == registration["expected_origin"],
            "Stage, prompt, or transport origin differs from registration",
        )
        local = row["local_request_id"]
        require(local not in intent_ids, "Repeated local request intent")
        intent_ids.add(local)
        receipt = row["receipt"]
        provider = receipt.get("request_id")
        if provider is not None:
            require(provider not in provider_ids, "Repeated provider response identity")
            provider_ids.add(provider)
        status = row["state"]
        states[status] += 1
        if status == "pending":
            continue
        validate_exports(folder, row)
        if status == "completed":
            validate_completed(receipt, registration["provider"])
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
    }


def separate(output, baseline):
    require(
        not output.is_relative_to(baseline) and not baseline.is_relative_to(output),
        "Use a separate second-family evidence root",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "check", "inspect"))
    for arg in ("baseline-root", "provider-config", "registration"):
        parser.add_argument("--" + arg, type=Path, required=True)
    for arg in ("baseline-plan-sha256", "provider-config-sha256"):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--registration-sha256")
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--synthetic", action="store_true")
    args = parser.parse_args()
    baseline, output = args.baseline_root.resolve(), args.registration.resolve()
    separate(output, baseline)
    config = parse(verified(args.provider_config, args.provider_config_sha256))
    registration = build_registration(
        baseline, args.baseline_plan_sha256, config, synthetic=args.synthetic
    )
    evidence = canonical(registration) + b"\n"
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
    if args.command == "inspect":
        require(
            args.artifact_root is not None,
            "Provide the independent second-family evidence directory",
        )
        root = args.artifact_root.resolve()
        separate(root, baseline)
        summary.update(audit_run(root, registration))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
