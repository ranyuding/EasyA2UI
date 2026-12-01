"""Prepare 20 isolated T06 shared Plan requests with the frozen DEV92 planner."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType

import httpx
from dataset.audit_common import pointer

from . import t06_preflight as preflight
from .harness_v2.frozen_calls import wire as messages_wire

PLANNER_SHA256 = "07e7d1abf2989d21a6a33b8cc2b3b93248d0c2dc78b1253f18ebfa2dcdefbc5b"
REFERENCE = "development92-four-layout-v1"
MANIFEST = "plan_intake.private.json"
DEVELOPMENT_MANIFEST_SHA256 = (
    "141276011f096fbf7ce6cd5a220603fda2ddfb18dc5b9464eab89c93f1fd05df"
)
CONTROL_TABLE = (
    Path(__file__).resolve().parents[4]
    / "paper/out/tables/t06_plan_intake_control.json"
)


def load_planner(path):
    raw = path.read_bytes()
    if preflight.sha256(raw) != PLANNER_SHA256:
        raise ValueError("Frozen DEV92 Plan adapter digest mismatch")
    adapter = ModuleType("t06_frozen_dev92_plan")
    adapter.__file__ = str(path)
    # Use the checked source bytes directly, bypassing any cached bytecode.
    exec(compile(raw, str(path), "exec"), adapter.__dict__)  # noqa: S102
    old, source_for = adapter.load_frozen()
    return adapter, old, source_for


def business_content(request):
    raw = dict(request.get("content", request))
    original = request.get("utterance", {}).get("original") or request.get(
        "originalQuery"
    )
    if original:
        raw.setdefault("originalQuery", original)
    raw.setdefault("candidateDataBindings", [])
    # DEV92 used canonicalized request keys for new seats. Preserve list order.
    return json.loads(preflight.canonical(raw))


def check_source(source, raw, sample_tree, values):
    events = raw.get("candidateEventCandidates", [])
    if (
        set(source["candidate_paths"]) != preflight.declared_paths(raw)
        or len(source["candidate_paths"]) != len(set(source["candidate_paths"]))
        or [action["id"] for action in source["candidate_actions"]]
        != [f"a{index}" for index in range(1, len(events) + 1)]
        or preflight.canonical(
            [action["handler"] for action in source["candidate_actions"]]
        )
        != preflight.canonical([event["action"] for event in events])
        or preflight.canonical(source["sample_data"])
        != preflight.canonical(sample_tree)
        or any(
            preflight.canonical(pointer(sample_tree, path))
            != preflight.canonical(value)
            for path, value in values.items()
        )
    ):
        raise ValueError("Frozen source differs from the declared T06 input")


def prepare_case(input_root, row, evidence_kind, adapter, old, source_for):
    case = input_root / "cases" / row["case_id"]
    if case.resolve() != case:
        raise ValueError("Linked case directory")
    preflight.inventory(case, preflight.CASE_FILES)
    request, snapshot, actions = (
        preflight.verified_json(case / f"{kind}.json", row[f"{kind}_sha256"])
        for kind in ("request", "snapshot", "actions")
    )
    observed = preflight.checked_samples(request, snapshot, actions, row, evidence_kind)
    if any(row[key] != value for key, value in observed.items()):
        raise ValueError("T06 source differs from the rechecked registration")

    raw = business_content(request)
    display = preflight.declared_paths(raw)
    action_paths = set(actions["parameters"])
    handler_paths = {
        path
        for event in raw.get("candidateEventCandidates", [])
        for path in adapter.declared_handler_paths(event["action"])
    }
    if handler_paths != action_paths:
        raise ValueError("Action bindings differ from the frozen DEV92 Plan contract")
    values = {
        path: preflight.sample_value(snapshot["sample_data"], path)
        for path in sorted(display | action_paths)
    }
    if any(not isinstance(value, (str, int, float, bool)) for value in values.values()):
        raise ValueError("Frozen DEV92 Plan requires scalar candidate samples")
    sample_tree = adapter.make_tree(values)
    source = source_for(raw, sample_tree)
    check_source(source, raw, sample_tree, values)
    planner_input, body = adapter.make_payload(old, raw, source)
    expected_fields = [
        {"id": f"d{index}", "path": path, "value": values[path], "has_sample": True}
        for index, path in enumerate(source["candidate_paths"], 1)
    ]
    if preflight.canonical(planner_input["fields"]) != preflight.canonical(
        expected_fields
    ):
        raise ValueError("Prepared Plan fields differ from the sealed snapshot")
    if (
        preflight.canonical(planner_input["actions"])
        != preflight.canonical(source["candidate_actions"])
        or body["messages"][0] != {"role": "system", "content": old.prompt()}
        or body["messages"][1]["role"] != "user"
        or preflight.canonical(json.loads(body["messages"][1]["content"]))
        != preflight.canonical(planner_input)
    ):
        raise ValueError("Prepared Plan messages differ from the frozen planner input")

    objects = {
        "source.json": source,
        "planner_input.json": planner_input,
        "request.json": body,
    }
    files = {
        name: preflight.canonical(value) + b"\n" for name, value in objects.items()
    }
    digests = {name: preflight.sha256(data) for name, data in files.items()}
    payload = files["request.json"][:-1]
    # The archived executor reloads this canonical file before passing json= to HTTPX.
    transport_body = json.loads(payload)
    serialized = httpx.Request("POST", old.API, json=transport_body).content
    return files, {
        "task_id": row["case_id"],
        "family_id": row["family_id"],
        "size": row["size"],
        "raw_sha256": row["request_sha256"],
        "snapshot_sha256": row["snapshot_sha256"],
        "actions_sha256": row["actions_sha256"],
        "source_sha256": digests["source.json"],
        "source_coverage": "complete" if values else "none",
        "display_coverage": "complete" if display else "none",
        "payload_sha256": preflight.sha256(payload),
        "messages_sha256": preflight.sha256(messages_wire(transport_body["messages"])),
        "http_json_body_sha256": preflight.sha256(serialized),
        "files": digests,
    }


def prepare(
    input_root,
    answers_root,
    controls_root,
    history_file,
    registration,
    frozen_planner,
    output,
    *,
    intake_sha256,
    history_sha256,
    registration_sha256,
):
    (
        input_root,
        answers_root,
        controls_root,
        history_file,
        registration,
        frozen_planner,
        output,
    ) = (
        Path(path).resolve()
        for path in (
            input_root,
            answers_root,
            controls_root,
            history_file,
            registration,
            frozen_planner,
            output,
        )
    )
    preflight.separate(
        input_root, answers_root, controls_root, history_file, registration, output
    )
    preflight.separate(frozen_planner, input_root, answers_root, output)
    if output.exists():
        raise FileExistsError("T06 Plan output must be a new private directory")
    registered = preflight.build_registration(
        input_root,
        answers_root,
        controls_root,
        history_file,
        intake_sha256=intake_sha256,
        history_sha256=history_sha256,
    )
    sealed = preflight.canonical(registered) + b"\n"
    if (
        preflight.sha256(sealed) != registration_sha256
        or registration.read_bytes() != sealed
    ):
        raise ValueError("Current inputs differ from the approved T06 registration")
    if not any(
        item["role"] == "shared_plan" and item["sha256"] == PLANNER_SHA256
        for item in registered["controls"]
    ):
        raise ValueError(
            "T06 shared_plan controls do not lock the frozen DEV92 adapter"
        )
    adapter, old, source_for = load_planner(frozen_planner)
    staged = [
        prepare_case(
            input_root, row, registered["evidence_kind"], adapter, old, source_for
        )
        for row in registered["cases"]
    ]
    cases = [row for _, row in staged]
    receipt = {
        "schema": "t06-plan-intake-v1",
        "development_reference": REFERENCE,
        "evidence_kind": registered["evidence_kind"],
        "eligible_for_real_run": registered["eligible_for_real_run"],
        "official_send_enabled": False,
        "provider_intents": 0,
        "historical_replies_reused": 0,
        "assigned": registered["assigned"],
        "design": registered["design"],
        "intake_sha256": intake_sha256,
        "history_sha256": history_sha256,
        "registration_sha256": registration_sha256,
        "controls_sha256": preflight.sha256(
            preflight.canonical(registered["controls"])
        ),
        "frozen_plan": {
            "adapter_sha256": PLANNER_SHA256,
            "planner_sha256": adapter.OLD_CODE,
            "source_builder_sha256": adapter.TRIAL_CODE,
            "commercial_rules_sha256": adapter.RULE,
            "system_prompt_sha256": adapter.PROMPT,
        },
    }
    manifest = preflight.canonical({**receipt, "cases": cases}) + b"\n"
    output.mkdir()
    for files, row in staged:
        folder = output / "cases" / row["task_id"]
        folder.mkdir(parents=True)
        for name, data in files.items():
            with (folder / name).open("xb") as handle:
                handle.write(data)
    # This file is the completion marker. A partial directory must never be reused.
    with (output / MANIFEST).open("xb") as handle:
        handle.write(manifest)
    return {**receipt, "manifest_sha256": preflight.sha256(manifest)}


def verify_development(inputs, frozen_planner):
    manifest = preflight.verified_json(
        inputs / "manifest.private.json", DEVELOPMENT_MANIFEST_SHA256
    )
    adapter, old, source_for = load_planner(frozen_planner)
    sizes, excluded = Counter(), Counter()
    with TemporaryDirectory(prefix="t06-plan-control-") as directory:
        root = Path(directory)
        slot = root / "cases" / "control"
        slot.mkdir(parents=True)
        for entry in manifest["cases"]:
            if entry["reuse"]:
                excluded["historical_request_reuse"] += 1
                continue
            if entry["source_coverage"] != "complete":
                excluded["incomplete_sample_values"] += 1
                continue
            frozen = inputs / "cases" / entry["task_id"]
            source = preflight.verified_json(
                frozen / "source.json", entry["files"]["source.json"]
            )
            request = {"content": source["request"]}
            snapshot = {
                "source_kind": "synthetic",
                "captured_at_utc": "2026-12-01T08:00:00Z",
                "capture_ref": "archived-dev92-control",
                "sample_data": source["sample_data"],
            }
            action_paths = {
                path
                for action in source["candidate_actions"]
                for path in adapter.declared_handler_paths(action["handler"])
            }
            actions = {
                "parameters": {
                    path: preflight.sample_value(source["sample_data"], path)
                    for path in sorted(action_paths)
                }
            }
            row = {"case_id": "control", "family_id": "control"}
            for kind, obj in (
                ("request", request),
                ("snapshot", snapshot),
                ("actions", actions),
            ):
                if kind != "request":
                    obj["request_sha256"] = row["request_sha256"]
                if kind == "actions":
                    obj["snapshot_sha256"] = row["snapshot_sha256"]
                raw = preflight.canonical(obj) + b"\n"
                (slot / f"{kind}.json").write_bytes(raw)
                row[f"{kind}_sha256"] = preflight.sha256(raw)
            row.update(
                preflight.checked_samples(request, snapshot, actions, row, "synthetic")
            )
            files, receipt = prepare_case(
                root, row, "synthetic", adapter, old, source_for
            )
            for name, data in files.items():
                original = (frozen / name).read_bytes()
                if (
                    preflight.sha256(original) != entry["files"][name]
                    or original != data
                ):
                    raise ValueError(
                        "Rebuilt Plan input differs from the archived DEV92 file"
                    )
            if receipt["payload_sha256"] != entry["payload_sha256"]:
                raise ValueError(
                    "Rebuilt Plan body differs from the archived DEV92 body"
                )
            sizes[entry["size"]] += 1
    return {
        "schema": "t06-plan-input-development-control-v1",
        "scope": "Already exposed DEV92 inputs with complete sample coverage and without historic request reuse. The T06 adapter rebuilt three private input files and verified their exact archived bytes and the canonical request body. No held-out subjects or model responses were used.",
        "development_manifest_sha256": DEVELOPMENT_MANIFEST_SHA256,
        "frozen_adapter_sha256": PLANNER_SHA256,
        "considered_development_cases": len(manifest["cases"]),
        "excluded": dict(excluded),
        "byte_identical_cases": sum(sizes.values()),
        "byte_identical_by_size": dict(sorted(sizes.items())),
        "new_provider_requests": 0,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    parser = commands.add_parser("prepare")
    for name in (
        "input_root",
        "answers_root",
        "controls_root",
        "history_file",
        "registration",
        "frozen_planner",
        "output",
        "intake_sha256",
        "history_sha256",
        "registration_sha256",
    ):
        parser.add_argument("--" + name.replace("_", "-"), required=True)
    control = commands.add_parser("verify-development")
    control.add_argument("--inputs", type=Path, required=True)
    control.add_argument("--frozen-planner", type=Path, required=True)
    control.add_argument("--emit-aggregate", action="store_true")
    args = vars(cli.parse_args())
    if args.pop("command") == "prepare":
        print(json.dumps(prepare(**args), ensure_ascii=False))
        return
    emit = args.pop("emit_aggregate")
    report = verify_development(**args)
    if emit:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report == json.loads(CONTROL_TABLE.read_bytes()):
        print("Verified exact DEV92 Plan intake replay.")
    else:
        raise ValueError("T06 development control differs from the published counts")


if __name__ == "__main__":
    main()
