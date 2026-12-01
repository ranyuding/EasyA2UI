import json

import pytest
from six_arms import t07_second_runner as runner
from six_arms.content_choice import transport as ledger

PROVIDER = {
    "family": "synthetic-family",
    "endpoint": "https://provider.invalid/v1/chat/completions",
    "model": "fixture-model-version-1",
    "credential_env": "T07_SYNTHETIC_ONLY_KEY",
    "token_limit_field": "max_tokens",
    "reasoning_mode": "no_reasoning_feature",
}
PHASE = {"L1": "one_shot", "L6": "content"}


def archive_prompt(root, job, messages):
    path = root / job["folder"] / "calls" / PHASE[job["arm"]] / "messages.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = ledger.wire(messages)
    path.write_bytes(raw)
    job["prompt_sha256"] = ledger.sha(raw)
    return path


def write_plan(root, plan):
    raw = ledger.wire(plan)
    (root / "plan.json").write_bytes(raw)
    return ledger.sha(raw)


def archived_messages(root, job):
    path = root / job["folder"] / "calls" / PHASE[job["arm"]] / "messages.json"
    return json.loads(path.read_bytes())


@pytest.fixture
def baseline(tmp_path):
    root = tmp_path / "reference"
    root.mkdir()
    plan = {
        "kind": "T07/official-deepseek-reference/v1",
        "runner_sha256": "a" * 64,
        "input_manifest_sha256": "b" * 64,
        "inputs_sha256": "c" * 64,
        "formal_plan_sha256": "d" * 64,
        "analysis_sha256": "e" * 64,
        "endpoint": ledger.API,
        "wire": {
            "model": ledger.MODEL,
            "temperature": 0,
            "thinking": {"type": "disabled"},
            "stream": False,
            "max_tokens": 8192,
        },
        "jobs": [],
    }
    for i in range(20):
        task = f"synthetic-task-{i:02d}"
        source = {
            "query": f"合成留存请求 {i:02d}",
            "size": "2x2" if i < 18 else "2x4",
        }
        arms = ("L1", "L6") if i % 2 == 0 else ("L6", "L1")
        for arm in arms:
            job = {
                "task": task,
                "arm": arm,
                "folder": f"{ledger.sha(task.encode())}/{arm}",
                "source_sha256": runner.canonical_sha256(source),
                "registry_sha256": runner.canonical_sha256({"synthetic_registry": i}),
            }
            messages = [
                {"role": "system", "content": f"synthetic phase {PHASE[arm]}"},
                {
                    "role": "user",
                    "content": "本次输入：" + ledger.wire({"source": source}).decode(),
                },
            ]
            archive_prompt(root, job, messages)
            plan["jobs"].append(job)
    return root, plan


def registration(root, plan):
    return runner.build_registration(
        root, write_plan(root, plan), PROVIDER, synthetic=True
    )


def issue_reply(stage, request_id, *, model=None):
    receipt = ledger.unknown_receipt(stage, ledger.utc())
    receipt.update(
        provider_family=PROVIDER["family"],
        requested_model=PROVIDER["model"],
        returned_model=model or PROVIDER["model"],
        request_id=request_id,
        http_status=200,
        physical_attempts=1,
    )
    return {"raw": "synthetic reply", "receipt": receipt}


def record_reply(root, baseline_root, job, request_id, *, model=None, origin=None):
    phase = PHASE[job["arm"]]
    prompt = archived_messages(baseline_root, job)
    caller = ledger.make_caller(
        root / job["folder"],
        lambda stage, _messages: issue_reply(stage, request_id, model=model),
        origin=origin,
    )
    return caller(phase, prompt)


def test_rebuilds_same_frozen_registration_and_empty_audit(baseline, tmp_path):
    root, plan = baseline
    registered = registration(root, plan)
    assert registered == registration(root, plan)
    assert registered["official_send_enabled"] is False
    output = tmp_path / "second"
    output.mkdir()
    state = runner.audit_run(output, registered)
    assert state["verified_provider_replies"] == state["recorded_intents"] == 0
    assert state["missing_provider_replies"] == state["unstarted"] == 40


def test_rejects_changed_baseline_plan_bytes(baseline):
    root, plan = baseline
    pinned = write_plan(root, plan)
    plan["jobs"].reverse()
    write_plan(root, plan)
    with pytest.raises(ValueError):
        runner.build_registration(root, pinned, PROVIDER, synthetic=True)


def test_rejects_tampered_prompt_on_rebuild(baseline):
    root, plan = baseline
    pinned = write_plan(root, plan)
    runner.build_registration(root, pinned, PROVIDER, synthetic=True)
    job = plan["jobs"][0]
    messages = archived_messages(root, job)
    messages[0]["content"] += " altered"
    archive_prompt(root, dict(job), messages)
    with pytest.raises(ValueError):
        runner.build_registration(root, pinned, PROVIDER, synthetic=True)


def test_rejects_matching_prompt_hash_with_wrong_inner_source(baseline):
    root, plan = baseline
    job = plan["jobs"][0]
    messages = archived_messages(root, job)
    changed_source = {"query": "different synthetic input", "size": "2x2"}
    messages[1]["content"] = (
        "本次输入：" + ledger.wire({"source": changed_source}).decode()
    )
    archive_prompt(root, job, messages)
    with pytest.raises(ValueError):
        registration(root, plan)


def test_rejects_comparing_arms_with_different_registry_hashes(baseline):
    root, plan = baseline
    plan["jobs"][1]["registry_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        registration(root, plan)


def test_second_provider_replies_are_bound_and_archived_without_a_repeat(
    baseline, tmp_path
):
    root, plan = baseline
    registered = registration(root, plan)
    output = tmp_path / "second"
    output.mkdir()
    job = plan["jobs"][0]
    reply = record_reply(output, root, job, "unique-synthetic-1")
    record_reply(output, root, plan["jobs"][1], "unique-synthetic-2")

    def unexpected_issue(*_):
        pytest.fail("An already sealed reply should not issue a new request")

    replay = ledger.make_caller(output / job["folder"], unexpected_issue)(
        PHASE[job["arm"]], archived_messages(root, job)
    )
    assert replay == reply
    state = runner.audit_run(output, registered)
    assert state["recorded_intents"] == state["verified_provider_replies"] == 2
    assert state["missing_provider_replies"] == state["unstarted"] == 38
    assert state["failed"] == state["pending"] == 0


@pytest.mark.parametrize(
    ("model", "origin"),
    [(ledger.MODEL, None), (None, "official_http")],
)
def test_rejects_wrong_model_or_official_origin_for_synthetic_registration(
    baseline, tmp_path, model, origin
):
    root, plan = baseline
    registered = registration(root, plan)
    output = tmp_path / "second"
    output.mkdir()
    record_reply(
        output, root, plan["jobs"][0], "invalid-synthetic", model=model, origin=origin
    )
    with pytest.raises(ValueError):
        runner.audit_run(output, registered)


def test_rejects_duplicate_provider_request_ids_across_two_seats(baseline, tmp_path):
    root, plan = baseline
    registered = registration(root, plan)
    output = tmp_path / "second"
    output.mkdir()
    for job in plan["jobs"][:2]:
        record_reply(output, root, job, "reused-synthetic-id")
    with pytest.raises(ValueError):
        runner.audit_run(output, registered)


def test_rejects_a_job_folder_outside_the_registration(baseline, tmp_path):
    root, plan = baseline
    registered = registration(root, plan)
    output = tmp_path / "second"
    (output / ("0" * 64) / "L1").mkdir(parents=True)
    with pytest.raises(ValueError):
        runner.audit_run(output, registered)


def test_rejects_unexpected_phase_directory_on_registered_seat(baseline, tmp_path):
    root, plan = baseline
    registered = registration(root, plan)
    output = tmp_path / "second"
    output.mkdir()
    job = plan["jobs"][0]
    record_reply(output, root, job, "unique-synthetic")
    (output / job["folder"] / "calls" / "geometry").mkdir()
    with pytest.raises(ValueError):
        runner.audit_run(output, registered)


def test_keeps_pending_and_failed_seats_separate_from_unstarted(baseline, tmp_path):
    root, plan = baseline
    registered = registration(root, plan)
    output = tmp_path / "second"
    output.mkdir()
    pending_job, failed_job = plan["jobs"][:2]

    def interrupt_before_reply(*_):
        raise KeyboardInterrupt

    def reject(stage, _):
        receipt = ledger.unknown_receipt(stage, ledger.utc())
        receipt.update(
            provider_family=PROVIDER["family"],
            requested_model=PROVIDER["model"],
            physical_attempts=1,
            http_status=401,
        )
        raise ledger.TransportUncertain("synthetic provider rejection", receipt)

    with pytest.raises(KeyboardInterrupt):
        ledger.make_caller(output / pending_job["folder"], interrupt_before_reply)(
            PHASE[pending_job["arm"]], archived_messages(root, pending_job)
        )
    with pytest.raises(ledger.TransportUncertain):
        ledger.make_caller(output / failed_job["folder"], reject)(
            PHASE[failed_job["arm"]], archived_messages(root, failed_job)
        )

    def unexpected_issue(*_):
        pytest.fail("A pending intent should not issue a new request")

    with pytest.raises(ledger.TransportUncertain):
        ledger.make_caller(output / pending_job["folder"], unexpected_issue)(
            PHASE[pending_job["arm"]], archived_messages(root, pending_job)
        )
    state = runner.audit_run(output, registered)
    assert state["verified_provider_replies"] == 0
    assert state["missing_provider_replies"] == 40
    assert state["pending"] == state["failed"] == 1
    assert state["recorded_intents"] == 2
    assert state["unstarted"] == 38
