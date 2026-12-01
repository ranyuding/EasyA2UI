import json
from types import SimpleNamespace

import pytest
from six_arms import t08_formal_runner as study
from six_arms import t08_remaining_pairs as remaining
from six_arms.content_choice import transport
from six_arms.harness_v2 import model_stages as model


@pytest.fixture
def queue():
    def evaluate(arm, source, callback, *, registry_case):
        assert arm == "L1" and registry_case == {"fixture": True}
        step = {"stage": study.STAGE, "status": "callback_failed"}
        try:
            reply = callback(study.STAGE, source["prompts"]["direct"])
        except (transport.TransportUncertain, ValueError):
            pass
        else:
            step.update(
                status="completed",
                product=[json.loads(line) for line in reply["raw"].splitlines()],
            )
        return {
            "source_canonical_sha256": study.digest(study.canonical(source)),
            "status": "geometry_unknown"
            if step["status"] == "completed"
            else "callback_failed",
            "stages": [step],
            "first_native": None,
            "final_native": None,
            "exit": {"status": "not_reached"},
            "elapsed_ms": 1,
        }

    prep = SimpleNamespace(
        transport=transport,
        engine=SimpleNamespace(model=model, execute_case=evaluate),
        queue=SimpleNamespace(materialize=lambda *args: None),
    )
    tasks, pairs = {}, []
    for task in ("a", "b"):
        prompts = {
            arm: [{"role": "system", "content": arm}, {"role": "user", "content": task}]
            for arm in study.pilot.ARMS
        }
        tasks[task] = ({"prompts": prompts}, {"fixture": True}, prompts)
        pairs.append({"task": task, "size": "2x2", "arms": list(study.pilot.ARMS)})
    return prep, {"pairs": pairs}, tasks, {"schedule_sha256": "test"}


def test_retains_unknown_and_format_rejection_then_resumes_without_calls(
    tmp_path, queue
):
    called = []

    def issue(stage, messages):
        arm = messages[0]["content"]
        called.append((messages[1]["content"], arm))
        return {
            "raw": model._example_native(),
            "receipt": {
                "stage": stage,
                "http_status": 200,
                "physical_attempts": 1,
                "returned_model": study.pilot.PROFILE["model"],
                "request_id": str(len(called)),
                "http_ms": 10,
            },
        }

    report = study.run(*queue, tmp_path, issue, "synthetic")
    assert report["paired_decisions_by_size_and_order"] == {
        "2x2/direct_first": {"missing/fail": 2}
    }
    assert report["controlled_format_rejections"] == 2
    assert (
        report["status"],
        report["provider_intents"],
        report["model_requests_observed"],
    ) == ("complete", 4, 0)
    assert study.run(*queue, tmp_path, issue, "synthetic") == report
    assert called == [(task, arm) for task in ("a", "b") for arm in study.pilot.ARMS]

    result = tmp_path / "seats/a/direct/result.private.json"
    record = json.loads(result.read_bytes())
    record["result"]["evaluation"]["status"] = "accepted"
    result.write_bytes(transport.wire(record))
    with pytest.raises(ValueError, match="Seat identity"):
        study.run(*queue, tmp_path, issue, "synthetic")
    assert len(called) == 4


@pytest.mark.parametrize("stop", ["refusal", "pending"])
def test_transport_stop_preserves_prefix_and_never_issues_again(tmp_path, queue, stop):
    called = []

    def issue(stage, messages):
        called.append(messages)
        if stop == "pending":
            raise KeyboardInterrupt
        raise transport.TransportUncertain(
            "test", {"http_status": 401, "physical_attempts": 1}
        )

    if stop == "pending":
        with pytest.raises(KeyboardInterrupt):
            study.run(*queue, tmp_path, issue, "synthetic")
    report = study.run(*queue, tmp_path, issue, "synthetic")
    assert (
        report["status"],
        report["provider_intents"],
        report["model_requests_observed"],
    ) == ("stopped_provider_receipt", 1, 0)
    assert report["provider_stop"] == {
        "ledger_state": "pending" if stop == "pending" else "failed",
        "http_status": None if stop == "pending" else 401,
    }
    assert report["intents_with_unknown_attempt_count"] == int(stop == "pending")
    assert study.run(*queue, tmp_path, issue, "synthetic") == report
    assert len(called) == 1


def test_window_reconnect_never_replays_the_interrupted_pair(
    tmp_path, queue, monkeypatch
):
    prep, manifest, tasks, binding = queue
    manifest["cases"] = {
        task: {"source_canonical_sha256": study.digest(study.canonical(source))}
        for task, (source, _, _) in tasks.items()
    }
    monkeypatch.setattr(remaining, "WINDOW", 1)
    monkeypatch.setattr(remaining.outcomes, "LIVE", "synthetic")
    calls = []

    def issue(stage, messages):
        task, arm = messages[1]["content"], messages[0]["content"]
        calls.append((task, arm))
        if task == "a":
            raise transport.TransportUncertain(
                "fixture connect", {"error_class": "ConnectError"}
            )
        return {
            "raw": model._example_native(),
            "receipt": {
                "stage": stage,
                "http_status": 200,
                "physical_attempts": 1,
                "http_ms": 0,
                "returned_model": study.pilot.PROFILE["model"],
                "request_id": str(len(calls)),
            },
        }

    args = (prep, manifest, tasks, binding, tmp_path, manifest["pairs"])
    first = remaining.windows(*args, issue)
    assert len(first[0]) == 3 and len(first[1]) == 2
    assert remaining.windows(*args, issue) == remaining.windows(*args, None) == first
    assert calls == [("a", "direct"), ("b", "direct"), ("b", "controlled_text")]
