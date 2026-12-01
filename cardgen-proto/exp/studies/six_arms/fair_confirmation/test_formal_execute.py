"""Exercise the pinned formal queue against a local, unsampled transport."""

from pathlib import Path

import pytest
from six_arms.fair_confirmation import formal_execute, runner, test_formal_prepare
from six_arms.fair_confirmation.test_formal_prepare import prepare, release

bundle = test_formal_prepare.bundle


@pytest.fixture
def study(bundle, tmp_path, monkeypatch):
    release_pin = release(bundle, "rehearsal")
    receipt, plan = prepare(bundle, release_pin)
    output = tmp_path / "results"
    answers = tmp_path / "answers"
    answers.mkdir()
    (answers / "private.json").write_text("answer-sentinel", encoding="utf-8")
    settings = {
        "release_sha256": release_pin,
        "plan_sha256": receipt["plan_sha256"],
        "answers_root": answers,
        "rehearsal": True,
    }
    calls = []

    def issue(stage, messages):
        assert "answer-sentinel" not in str(messages)
        calls.append((stage, messages))
        return {
            "raw": "synthetic reply",
            "receipt": {
                "stage": stage,
                "returned_model": "fixture",
                "request_id": str(len(calls)),
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        }

    def execute_case(engine, arm, source, callback):
        stage = "one_shot" if arm == "L1" else "content"
        row = {"stage": stage, "model_intents": 1}
        try:
            reply = callback(arm, stage, [{"role": "user", "content": source["query"]}])
        except runner.TransportUnconfirmed:
            status, endpoint = "transport_unconfirmed", None
        else:
            row.update(
                model=reply.model,
                provider_receipt=reply.provider_receipt,
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
            )
            status, endpoint = "accepted", True
        return {
            "arm": arm,
            "source_sha256": runner.digest(source),
            "status": status,
            "generation_ms": 5.0,
            "first_technical": endpoint,
            "final_technical": endpoint,
            "stages": [row],
        }

    monkeypatch.setattr(runner, "execute_case", execute_case)

    def run(**overrides):
        values = {"issue": issue, **settings, **overrides}
        result_root = values.pop("output", output)
        return formal_execute.run_registered(
            bundle.engine,
            bundle.root,
            bundle.history_file,
            bundle.release_file,
            result_root,
            **values,
        )

    return run, output, plan, calls, issue


def test_sealed_rehearsal_reloads_without_work_or_private_answers(study):
    run, output, plan, calls, _ = study
    receipt = run()
    assert receipt["seats"] == len(plan["queue"]) == len(calls)
    assert receipt["stop_reason"] is None
    execution, rows = formal_execute.read_completed(
        output, runner.digest(plan), run_sha256=receipt["run_sha256"]
    )
    assert execution["plan"] == plan
    assert [(case, row["arm"]) for case, row in rows] == [
        tuple(seat) for seat in plan["queue"]
    ]
    assert all(row["timing_status"] == "continuous" for _, row in rows)
    assert run() == receipt
    assert len(calls) == len(plan["queue"])
    with pytest.raises(ValueError, match="externally supplied digest"):
        formal_execute.read_completed(output, runner.digest(plan), run_sha256="0" * 64)


@pytest.mark.parametrize("reply_committed", [False, True])
def test_interruption_never_redispatches_a_stage(study, monkeypatch, reply_committed):
    run, output, plan, calls, issue = study
    if reply_committed:
        original = runner.execute_case

        def crash_after_reply(*args):
            original(*args)
            raise KeyboardInterrupt

        with monkeypatch.context() as patch:
            patch.setattr(runner, "execute_case", crash_after_reply)
            with pytest.raises(KeyboardInterrupt):
                run()
    else:

        def crash_before_reply(*args):
            issue(*args)
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run(issue=crash_before_reply)
    assert len(calls) == 1
    receipt = run()
    assert len(calls) == len(plan["queue"])
    _, rows = formal_execute.read_completed(
        output, runner.digest(plan), run_sha256=receipt["run_sha256"]
    )
    interrupted = rows[0][1]
    assert interrupted["status"] == "execution_interrupted"
    assert interrupted["generation_ms"] is interrupted["final_technical"] is None
    assert ("provider_receipt" in interrupted["stages"][0]) is reply_committed
    assert all(row["status"] == "accepted" for _, row in rows[1:])


def test_uncertain_transport_stops_then_leaves_only_fresh_seats(study):
    run, output, plan, calls, issue = study

    def no_reply(*args):
        issue(*args)
        raise TimeoutError

    receipt = run(issue=no_reply)
    assert receipt == {
        "seats": 1,
        "stop_reason": "transport_unconfirmed",
        "run_sha256": None,
    }
    assert len(formal_execute.read_completed(output, runner.digest(plan))[1]) == 1
    assert run()["seats"] == len(plan["queue"]) == len(calls)


def test_read_rejects_mutated_response_projection(study):
    run, output, plan, _, _ = study
    receipt = run()
    response = next(output.rglob("response.txt"))
    response.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Projected transport bytes"):
        formal_execute.read_completed(
            output, runner.digest(plan), run_sha256=receipt["run_sha256"]
        )


def test_read_rejects_byte_rewrite_of_equivalent_result(study):
    run, output, plan, _, _ = study
    receipt = run()
    result = next(output.rglob("result.json"))
    result.write_bytes(result.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="differs from its execution seal"):
        formal_execute.read_completed(
            output, runner.digest(plan), run_sha256=receipt["run_sha256"]
        )


def test_ending_before_seal_recovers_original_duration(study, monkeypatch):
    run, output, plan, calls, _ = study

    def crash_before_seal(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(formal_execute, "_recorded_seat", crash_before_seal)
        with pytest.raises(KeyboardInterrupt):
            run()
    assert len(calls) == 1
    receipt = run()
    _, rows = formal_execute.read_completed(
        output, runner.digest(plan), run_sha256=receipt["run_sha256"]
    )
    assert len(calls) == len(plan["queue"])
    assert rows[0][1]["generation_ms"] == 5.0
    assert rows[0][1]["timing_status"] == "continuous"


def test_rehearsal_cannot_dispatch_or_overlap_sealed_areas(study, bundle):
    run, output, _, calls, issue = study
    with pytest.raises(ValueError, match="local fixture"):
        run(dispatch=True)
    issue.transport_origin = "official_http"
    with pytest.raises(ValueError, match="local fixture"):
        run()
    issue.transport_origin = "synthetic"
    with pytest.raises(ValueError, match="must be separate"):
        run(output=bundle.root / "overlap")
    with pytest.raises(ValueError, match="must be separate"):
        run(answers_root=Path(output) / "overlap")
    with pytest.raises(ValueError, match="No eligible queue"):
        run(rehearsal=False, issue=None, dispatch=True)
    assert not calls and not output.exists()
