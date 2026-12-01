"""Exercise sealed Plan preparation without a provider or blind answers."""

import json
from types import SimpleNamespace

import httpx
import pytest
from dataset.audit_common import bindings, pointer
from six_arms import t06_plan_intake as study
from six_arms import t06_preflight as preflight
from six_arms import test_t06_preflight as intake_fixture
from six_arms.test_t06_preflight import (
    BOUND_ID,
    case_documents,
    replace_first_case,
    write_json,
)

package = intake_fixture.package


@pytest.fixture
def sealed(package, monkeypatch):
    adapter_file = package[2] / "shared_plan.json"
    monkeypatch.setattr(
        study, "PLANNER_SHA256", preflight.sha256(adapter_file.read_bytes())
    )

    def seal(name="plan-a", approved=True):
        inputs, answers, controls, history, history_sha, intake = package
        if not approved:
            shared = next(
                row for row in intake["controls"] if row["role"] == "shared_plan"
            )
            shared["sha256"] = write_json(adapter_file, {"different": "planner"})
        intake_sha = write_json(inputs / "intake.json", intake)
        registered = preflight.build_registration(
            inputs,
            answers,
            controls,
            history,
            intake_sha256=intake_sha,
            history_sha256=history_sha,
        )
        seal_file = inputs.parent / "registration.private.json"
        seal_file.write_bytes(preflight.canonical(registered) + b"\n")
        return {
            "input_root": inputs,
            "answers_root": answers,
            "controls_root": controls,
            "history_file": history,
            "registration": seal_file,
            "frozen_planner": adapter_file,
            "output": inputs.parent / name,
            "intake_sha256": intake_sha,
            "history_sha256": history_sha,
            "registration_sha256": preflight.sha256(seal_file.read_bytes()),
        }

    return seal


@pytest.fixture
def local_planner(monkeypatch):
    # The frozen private dependency is not required for portable tests.
    def tree(values):
        leaves = {path.rsplit("/", 1)[-1]: value for path, value in values.items()}
        return {"data": {"events": [leaves]}} if leaves else {}

    def source_for(raw, sample_tree):
        return {
            "sample_data": sample_tree,
            "candidate_paths": sorted(preflight.declared_paths(raw)),
            "candidate_actions": [
                {"id": f"a{index}", "handler": candidate["action"]}
                for index, candidate in enumerate(
                    raw.get("candidateEventCandidates", []), 1
                )
            ],
        }

    def make_payload(old, raw, source):
        data = {
            "request": {
                key: raw[key]
                for key in ("size", "userQuery", "originalQuery")
                if key in raw
            },
            "fields": [
                {
                    "id": f"d{index}",
                    "path": path,
                    "value": pointer(source["sample_data"], path),
                    "has_sample": True,
                }
                for index, path in enumerate(source["candidate_paths"], 1)
            ],
            "actions": source["candidate_actions"],
            "data_capabilities": raw["candidateDataBindings"],
        }
        return data, {
            "messages": [
                {"role": "system", "content": old.prompt()},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ]
        }

    adapter = SimpleNamespace(
        declared_handler_paths=lambda event: (path for _, path in bindings(event)),
        make_tree=tree,
        make_payload=make_payload,
        OLD_CODE="old",
        TRIAL_CODE="builder",
        RULE="rules",
        PROMPT="prompt",
    )
    old = SimpleNamespace(API="https://synthetic.invalid", prompt=lambda: "合成 Plan")
    monkeypatch.setattr(study, "load_planner", lambda _: (adapter, old, source_for))


def test_prepares_all_20_same_source_only_without_provider_or_answers(
    package,
    sealed,
    local_planner,
    monkeypatch,
):
    request, snapshot, actions = case_documents(0)
    request["utterance"] = {"original": "原始请求与样值的绑定"}
    snapshot["sample_data"]["data"]["events"][0]["outside"] = "not_declared"
    replace_first_case(package, request, snapshot, actions)
    args = sealed()
    (args["answers_root"] / "blind.txt").write_text("unread", encoding="utf-8")

    def forbid_http_client(*args, **kwargs):
        raise AssertionError("Plan preparation must not construct a transport")

    path_type = type(args["answers_root"])
    original_open = path_type.open

    def forbid_answers(path, *args, **kwargs):
        assert not path.is_relative_to(package[1])
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(httpx, "Client", forbid_http_client)
    monkeypatch.setattr(path_type, "open", forbid_answers)
    receipt = study.prepare(**args)
    manifest_raw = (args["output"] / study.MANIFEST).read_bytes()
    manifest = json.loads(manifest_raw)
    assert (
        receipt["assigned"] == 20
        and not receipt["eligible_for_real_run"]
        and not receipt["official_send_enabled"]
        and receipt["provider_intents"] == receipt["historical_replies_reused"] == 0
        and receipt["manifest_sha256"] == preflight.sha256(manifest_raw)
    )
    assert len({row["messages_sha256"] for row in manifest["cases"]}) == 20
    row = manifest["cases"][0]
    location = args["output"] / "cases" / row["task_id"]
    source = json.loads((location / "source.json").read_bytes())
    wire = json.loads((location / "planner_input.json").read_bytes())
    assert source["sample_data"] == {"data": {"events": [{"id": 0, "title": "活动0"}]}}
    assert source["candidate_paths"] == ["/data/events/0/title"]
    assert (
        wire["actions"][0]["handler"]
        == request["content"]["candidateEventCandidates"][0]["action"]
    )
    assert wire["request"]["originalQuery"] == request["utterance"]["original"]
    assert wire["request"]["userQuery"] == request["content"]["userQuery"]
    assert row["snapshot_sha256"] == package[-1]["cases"][0]["snapshot_sha256"]
    payload = (location / "request.json").read_bytes()
    expected_transport = httpx.Request(
        "POST",
        "https://synthetic.invalid",
        json=json.loads(payload),
    ).content
    assert row["payload_sha256"] == preflight.sha256(payload[:-1])
    assert row["http_json_body_sha256"] == preflight.sha256(expected_transport)
    exact_post_read_messages = json.dumps(
        json.loads(payload)["messages"],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    assert row["messages_sha256"] == preflight.sha256(exact_post_read_messages)
    assert {
        name: preflight.sha256((location / name).read_bytes()) for name in row["files"]
    } == row["files"]
    assert (
        study.prepare(**{**args, "output": args["output"].with_name("plan-b")})
        == receipt
    )
    with pytest.raises(FileExistsError):
        study.prepare(**args)


@pytest.mark.parametrize(
    "key", ["intake_sha256", "history_sha256", "registration_sha256"]
)
def test_requires_all_confirmed_digests(sealed, local_planner, key):
    args = sealed()
    with pytest.raises(ValueError, match="mismatch|approved T06 registration"):
        study.prepare(**{**args, key: "0" * 64})
    assert not args["output"].exists()


def test_rejects_unapproved_frozen_adapter(sealed, local_planner):
    args = sealed(approved=False)
    with pytest.raises(ValueError, match="shared_plan"):
        study.prepare(**args)
    assert not args["output"].exists()


def test_rejects_source_revision_before_import(tmp_path):
    different = tmp_path / "planner.py"
    different.write_bytes(b'raise AssertionError("must not execute")')
    with pytest.raises(ValueError, match="adapter digest"):
        study.load_planner(different)


def test_passes_only_bound_arguments_with_no_display_capability(
    package, sealed, local_planner
):
    request, snapshot, actions = case_documents(0)
    del request["content"]["candidateDataBindings"]
    replace_first_case(package, request, snapshot, actions)
    args = sealed()
    study.prepare(**args)
    case = args["output"] / "cases" / "t06-00"
    source = json.loads((case / "source.json").read_bytes())
    data = json.loads((case / "planner_input.json").read_bytes())
    assert source["sample_data"] == {"data": {"events": [{"id": 0}]}}
    assert data["data_capabilities"] == data["fields"] == []
    assert data["actions"][0]["handler"]["args"]["id"]["path"] == BOUND_ID
