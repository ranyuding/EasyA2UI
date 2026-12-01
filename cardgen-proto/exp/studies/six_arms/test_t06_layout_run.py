import json
import time
from types import SimpleNamespace

import pytest
from six_arms import t06_layout_run as layout
from six_arms import t06_shared_plan_run as shared
from six_arms.content_choice import transport


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(layout.encode(value))
    return layout.digest(value)


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    plan_root = tmp_path / "shared"
    output = tmp_path / "layout"
    cases = {}
    for index in range(20):
        task = f"task-{index:02}"
        folder = plan_root / "cases" / task / "shared"
        inputs = {
            field: write(folder / name, {"task": task})
            for name, field in layout.SHARED_FILES.items()
        }
        cases[task] = {
            "task_id": task,
            "family_id": f"family-{index:02}",
            "size": "2x2" if index < 10 else "2x4",
            "input_sha256": layout.digest(task),
            "plan_sha256": layout.digest([task, "plan"]),
            **inputs,
            "state": "strict",
            "layout_ready": True,
            "execution_origin": "synthetic",
        }
    data = {
        "queue": {"expected_origin": "synthetic"},
        "summary": {"execution_origin": "synthetic"},
        "cases": cases,
    }
    monkeypatch.setattr(shared, "verify", lambda *_: data)
    renderer = layout.digest("fixture renderer")

    def layout_body(messages, _):
        return {"messages": messages, "model": transport.MODEL}

    def body_key(body, _):
        return transport.sha(layout.preflight.canonical(body))

    def run_arm(folder, item, arm, cache):
        call_events = []
        if arm != "L6":
            phase = layout.PHASES[arm]
            body = layout_body(
                [{"role": "user", "content": item["task_id"] + phase}], transport
            )
            assert (
                cache.ask(phase, body, item["task_id"] + "/" + arm, call_events)
                == "fixture"
            )
        native = b"fixture layout\n"
        result = {
            **layout.identity(item, {"renderer_sha256": renderer}),
            "arm": arm,
            "status": "accepted",
            "verdict": "pass",
            "layout_ms": 1,
            "native_sha256": transport.sha(native),
            "phase_calls": call_events,
        }
        (folder / arm / "native.jsonl").write_bytes(native)
        layout.save(folder / arm / "result.json", result)
        return result

    pilot = SimpleNamespace(
        time=time, duration=lambda _: 0, stage=SimpleNamespace(_measure=lambda: None)
    )
    runtime = SimpleNamespace(
        run_arm=run_arm,
        renderer_sha256=renderer,
        pilot=pilot,
        calls=SimpleNamespace(layout_body=layout_body, body_key=body_key),
        transport=transport,
    )
    monkeypatch.setattr(layout, "load_evaluator", lambda *_: runtime)
    monkeypatch.setattr(
        transport,
        "make_deepseek_issue",
        lambda *_args, **_kwargs: pytest.fail("Rehearsal tried to access the provider"),
    )
    runner, reference = (tmp_path / "run.py", tmp_path / "reference.json")

    def start():
        receipt = layout.prepare(plan_root, "a" * 64, runner, reference, output)
        return receipt["layout_queue_sha256"]

    def fixtures(pin, *, fail=False):
        replies = {
            f"{task}/{arm}": {"status": 200, "raw": "fixture"}
            for task in cases
            for arm in layout.PHASES
        }
        if fail:
            replies["task-00/L5"] = {"status": 401, "raw": ""}
        path = tmp_path / "fixtures.json"
        return path, write(
            path,
            {
                "schema": "t06-layout-fixtures-v1",
                "layout_queue_sha256": pin,
                "replies": replies,
            },
        )

    return SimpleNamespace(start=start, output=output, fixtures=fixtures, data=data)


def test_rehearsal_seals_80_results_and_reuses_identical_pick_within_task(prepared):
    pin = prepared.start()
    fixtures = prepared.fixtures(pin)
    report = layout.run(prepared.output, pin, fixtures=fixtures)
    assert report["state"] == "complete"
    assert report["score"]["cohorts"]["all"]["arms"]["L6"]["pass"] == 20
    assert report["score"]["physical_layout_calls"]["distinct_new_receipts"] == 40
    assert (
        report["score"]["physical_layout_calls"]["events_by_origin"]["batch_reuse"]
        == 20
    )
    assert report["score"]["execution_origin"] == "synthetic"
    assert layout.run(prepared.output, pin, fixtures=fixtures) == report
    assert layout.inspect(prepared.output, pin) == report


def test_unconfirmed_seat_pauses_then_run_continues_without_reissuing(prepared):
    pin = prepared.start()
    fixtures = prepared.fixtures(pin, fail=True)
    stopped = layout.run(prepared.output, pin, fixtures=fixtures)
    assert stopped["state"] == "transport_unconfirmed"
    assert not (prepared.output / "cases/task-00/L5b").exists()
    partial = layout.inspect(prepared.output, pin)
    assert (partial["state"], partial["sealed_seats"]) == ("partial", 1)
    assert partial["score"]["primary"]["unknown_pairs"] == 20
    terminal = layout.run(prepared.output, pin, fixtures=fixtures)
    assert terminal["state"] == "complete"
    assert terminal["score"]["primary"]["unknown_pairs"] == 1
    assert (
        terminal["score"]["physical_layout_calls"]["unresolved_distinct_payloads"] == 1
    )
    result = json.loads((prepared.output / "cases/task-00/L5/result.json").read_bytes())
    assert result["status"] == "transport_unknown"
    result["phase_calls"][0]["raw_sha256"] = "a" * 64
    write(prepared.output / "cases/task-00/L5/result.json", result)
    with pytest.raises(ValueError, match="differs from its physical receipt"):
        layout.run(prepared.output, pin, fixtures=fixtures)


def test_official_layout_cannot_run_with_synthetic_fixtures_or_without_release(
    prepared,
):
    prepared.data["queue"]["expected_origin"] = "official_http"
    prepared.data["summary"]["execution_origin"] = "official_http"
    for row in prepared.data["cases"].values():
        row["execution_origin"] = "official_http"
    pin = prepared.start()
    with pytest.raises(ValueError, match="signed release"):
        layout.run(prepared.output, pin, fixtures=prepared.fixtures(pin))
    with pytest.raises(ValueError, match="signed release"):
        layout.run(prepared.output, pin)
    assert not (prepared.output / "cases").exists()


def test_stopped_shared_plan_preserves_the_complete_assigned_denominator(prepared):
    cases = list(prepared.data["cases"].values())
    for row in cases[1:]:
        row.update(
            layout_ready=False,
            state="not_started",
            plan_sha256=None,
            **dict.fromkeys(layout.SHARED_FILES.values()),
        )
    with pytest.raises(ValueError, match="still open"):
        prepared.start()
    cases[1]["state"] = "transport_unconfirmed"
    pin = prepared.start()
    score = layout.run(prepared.output, pin, fixtures=prepared.fixtures(pin))["score"]
    assert score["primary"]["assigned"] == 20
    assert score["primary"]["unknown_pairs"] == 19
    assert score["physical_layout_calls"]["distinct_new_receipts"] == 2
