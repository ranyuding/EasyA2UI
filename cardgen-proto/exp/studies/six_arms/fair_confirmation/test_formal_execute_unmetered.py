"""Verify the official queue with a local provider fixture and incomplete usage."""

import json

import pytest
from six_arms.content_choice import transport
from six_arms.fair_confirmation import (
    formal_execute,
    resource_costs,
    runner,
    test_formal_prepare,
)
from six_arms.fair_confirmation.test_cohort import write_json
from six_arms.fair_confirmation.test_formal_prepare import prepare, release
from six_arms.fair_confirmation.test_runner import fixture_callback
from six_arms.portable_layout_engine import load_engine
from six_arms.portable_layout_smoke import samples

bundle = test_formal_prepare.bundle
COMPLETE_USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


def provider_receipt(stage, sequence, **overrides):
    return {
        "stage": stage,
        "http_status": 200,
        "physical_attempts": 1,
        "requested_model": transport.MODEL,
        "returned_model": transport.MODEL,
        "request_id": f"fixture-{sequence}",
        "usage": COMPLETE_USAGE,
        **overrides,
    }


@pytest.fixture
def official_queue(bundle, tmp_path, monkeypatch):
    engine = load_engine(native_alignment=True)
    fixtures = {}
    bundle.intake["evidence_kind"] = "actual_capture"
    for row, (source, content) in zip(bundle.rows, samples(engine), strict=True):
        folder = bundle.root / "cases" / row["case_id"]
        request_sha = write_json(
            folder / "request.json", {"content": source["request"]}
        )
        snapshot = json.loads((folder / "snapshot.json").read_bytes())
        snapshot_sha = write_json(
            folder / "snapshot.json",
            {
                **snapshot,
                "source_kind": "actual_capture",
                "request_sha256": request_sha,
                "sample_data": source["sample_data"],
            },
        )
        row.update(
            request_sha256=request_sha,
            snapshot_sha256=snapshot_sha,
            actions_sha256=write_json(
                folder / "actions.json",
                {
                    "request_sha256": request_sha,
                    "snapshot_sha256": snapshot_sha,
                    "parameters": {},
                },
            ),
        )
        fixtures[source["size"]] = fixture_callback(engine, source, content)
    bundle.engine = engine
    release_sha = release(bundle, "confirmation")
    prepared, plan = prepare(bundle, release_sha)
    output = bundle.release_file.parent / "official-run"
    answers = tmp_path / "answers"
    answers.mkdir()
    calls = []

    def run(fixture_receipt):
        def issue(stage, messages):
            payload = json.loads(messages[-1]["content"].removeprefix("本次输入："))
            reply = fixtures[payload["source"]["size"]]("fixture", stage, messages)
            calls.append(stage)
            return {
                "raw": reply.text,
                "receipt": fixture_receipt(stage, len(calls)),
            }

        monkeypatch.setenv("DEEPSEEK_API_KEY", "test-fixture")
        monkeypatch.setattr(transport, "make_deepseek_issue", lambda: issue)
        return formal_execute.run_registered(
            engine,
            bundle.root,
            bundle.history_file,
            bundle.release_file,
            output,
            release_sha256=release_sha,
            plan_sha256=prepared["plan_sha256"],
            answers_root=answers,
            dispatch=True,
        )

    return run, output, plan, prepared["plan_sha256"], calls


def test_valid_unmetered_replies_continue_through_the_full_six_arm_queue(
    official_queue,
):
    run, output, plan, plan_sha, calls = official_queue
    partial = {"prompt_tokens": 10, "completion_tokens": "not a measured count"}

    def metered_or_unknown(stage, number):
        if number == 1:
            return provider_receipt(stage, number, usage=None)
        if number == 2:
            return provider_receipt(stage, number, usage=partial)
        return provider_receipt(stage, number)

    finished = run(metered_or_unknown)
    assert finished["stop_reason"] is None
    assert finished["seats"] == len(plan["queue"]) == 12
    assert len(calls) == 32
    assert run(metered_or_unknown) == finished
    assert len(calls) == 32

    _, outcomes = formal_execute.read_completed(
        output, plan_sha, run_sha256=finished["run_sha256"]
    )
    assert all(outcome["final_technical"] is True for _, outcome in outcomes)
    stage_rows = {
        stage["provider_receipt"]: stage
        for _, outcome in outcomes
        for stage in outcome["stages"]
        if stage["model_intents"]
    }
    assert "input_tokens" not in stage_rows["fixture-1"]
    assert "output_tokens" not in stage_rows["fixture-1"]
    assert stage_rows["fixture-2"]["input_tokens"] == 10
    assert "output_tokens" not in stage_rows["fixture-2"]

    records = {
        (case, arm): transport.physical_ledger(output / "seats" / case / arm)["records"]
        for case, arm in plan["queue"]
    }
    raw_receipts = {
        record["receipt"]["request_id"]: record
        for stages in records.values()
        for record in stages
    }
    assert raw_receipts["fixture-1"]["receipt"]["usage"] is None
    assert raw_receipts["fixture-2"]["receipt"]["usage"] == partial
    for key in ("fixture-1", "fixture-2"):
        assert stage_rows[key]["wire_sha256"] == raw_receipts[key]["raw_sha256"]
    costs = resource_costs.summarize(plan["roster"], records, "official_http")
    arms = costs["by_arm"].values()
    assert sum(arm["unpriced_intents"] for arm in arms) == 2
    assert sum(arm.get("missing_usage", 0) for arm in arms) == 1
    assert sum(arm.get("inconsistent_usage", 0) for arm in arms) == 1
    for arm in arms:
        lower, upper = arm["uniform_tariff_nanodollars"]["off_peak"]
        assert lower >= 0
        assert (upper is None) == bool(arm["unpriced_intents"])


@pytest.mark.parametrize(
    "status", [401, 402, None], ids=["unauthorized", "payment", "unknown"]
)
def test_unconfirmed_transport_stops_without_resending(official_queue, status):
    run, output, plan, plan_sha, calls = official_queue

    def stop(stage, number):
        receipt = provider_receipt(
            stage,
            number,
            http_status=status,
            physical_attempts=None if status is None else 1,
            usage=None,
        )
        raise transport.TransportUncertain("synthetic interruption", receipt)

    stopped = run(stop)
    assert stopped == {
        "seats": 1,
        "stop_reason": "transport_unconfirmed",
        "run_sha256": None,
    }
    assert len(calls) == 1

    finished = run(provider_receipt)
    assert finished["seats"] == len(plan["queue"]) and finished["stop_reason"] is None
    _, outcomes = formal_execute.read_completed(
        output, plan_sha, run_sha256=finished["run_sha256"]
    )
    assert outcomes[0][1]["status"] == "transport_unconfirmed"
    assert all(outcome["final_technical"] is True for _, outcome in outcomes[1:])
    first_case, first_arm = plan["queue"][0]
    original = transport.physical_ledger(output / "seats" / first_case / first_arm)[
        "records"
    ]
    assert len(original) == 1
    assert original[0]["receipt"]["http_status"] == status
    assert original[0]["raw_sha256"] is None


@pytest.mark.parametrize(
    "override",
    [
        {"requested_model": "not-registered"},
        {"returned_model": "not-registered"},
        {"request_id": None},
        {"request_id": " "},
        {"physical_attempts": 2},
    ],
)
def test_missing_usage_cannot_bypass_official_response_identity(override):
    receipt = provider_receipt("content", 1, usage=None, **override)
    with pytest.raises((ValueError, TypeError)):
        formal_execute._reply("synthetic reply", receipt, "official_http")


def test_valid_provider_identity_does_not_make_unmetered_malformed_output_legal():
    engine = load_engine(native_alignment=True)
    source, _ = next(samples(engine))
    receipt = provider_receipt("one_shot", 1, usage=None)
    malformed = formal_execute._reply("[]", receipt, "official_http")
    outcome = runner.execute_case(engine, "L1", source, lambda *_: malformed)
    assert outcome["status"] == "stage_rejected"
    assert outcome["final_technical"] is False
    assert outcome["stages"][0]["wire_sha256"] == transport.sha(b"[]")
