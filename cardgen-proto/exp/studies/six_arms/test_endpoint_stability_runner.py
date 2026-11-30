from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import endpoint_stability_runner

    return endpoint_stability_runner


def ledger(*rows):
    return SimpleNamespace(
        WIRE={"model": "deepseek-flash"},
        trans=SimpleNamespace(physical_ledger=lambda folder: {"records": rows}),
    )


def row(state="completed", origin="official_http", **receipt):
    return {
        "state": state,
        "origin": origin,
        "stage": "content",
        "local_request_id": "one",
        "receipt": receipt,
    }


def test_simulated_plan_and_missing_custodian_reference_cannot_run(runner):
    with pytest.raises(ValueError, match="Synthetic"):
        runner.require_live("synthetic_dry_run", "p8", "p8")
    for expected, provided in [(None, None), ("p8", None), ("p8", "another receipt")]:
        with pytest.raises(ValueError, match="authenticated"):
            runner.require_live("custodian_schedule_only", expected, provided)
    runner.require_live("custodian_schedule_only", "p8", "p8")


@pytest.mark.parametrize(
    "entry,reason",
    [
        (row("pending"), "delivery unknown"),
        (row(origin="synthetic"), "Non-official"),
        (row("failed", http_status=401), "service refusal"),
        (row("failed", http_status=402), "service refusal"),
        (
            row(http_status=200, request_id="id", returned_model="other"),
            "model identity",
        ),
        (row(http_status=200, returned_model="deepseek-flash"), "model identity"),
    ],
)
def test_restart_rejects_unresolved_or_foreign_service_history(
    runner, tmp_path, entry, reason
):
    with pytest.raises(ValueError, match=reason):
        runner.ledger_check(ledger(entry), tmp_path, False, defaultdict(set))


def test_stage_directory_with_lost_ledger_cannot_be_reissued(runner, tmp_path):
    (tmp_path / "calls/content").mkdir(parents=True)
    with pytest.raises(ValueError, match="unregistered stage"):
        runner.ledger_check(ledger(), tmp_path, False, defaultdict(set))


def test_check_cold_start_does_not_materialize_a_seat(runner, tmp_path):
    job = {"task": "one", "arm": "L4", "rep": 1}
    status, _ = runner.inventory(
        tmp_path, ledger(), {"order": [job], "total_seats": 1}, {}, {}
    )
    assert not status and not list(tmp_path.iterdir())


def test_unpublished_start_can_resume_without_deleting_temp(runner, tmp_path):
    job = {"task": "one", "arm": "L4", "rep": 1}
    spec = {"order": [job], "total_seats": 1}
    folder = runner.folder_for(tmp_path, job)
    folder.mkdir(parents=True)
    scratch = folder / (".started.json." + "c" * 32 + ".tmp")
    scratch.write_bytes(b'{"partia')
    status, _ = runner.inventory(tmp_path, ledger(), spec, {}, {})
    assert not status and scratch.read_bytes() == b'{"partia'
    (folder / "started.json").write_bytes(runner.canonical({"job": job}))
    status, _ = runner.inventory(tmp_path, ledger(), spec, {}, {})
    assert not status and scratch.read_bytes() == b'{"partia'


@pytest.mark.parametrize(
    "name,is_dir",
    [
        ("calls", True),
        ("final_native.a2ui.jsonl", False),
        (".started.json.bad.tmp", False),
        (".started.json." + "e" * 32 + ".tmp", True),
    ],
)
def test_start_temp_cannot_hide_other_seat_evidence(runner, tmp_path, name, is_dir):
    job = {"task": "one", "arm": "L4", "rep": 1}
    folder = runner.folder_for(tmp_path, job)
    folder.mkdir(parents=True)
    (folder / (".started.json." + "c" * 32 + ".tmp")).touch()
    extra = folder / name
    if is_dir:
        extra.mkdir()
    else:
        extra.touch()
    with pytest.raises(ValueError, match="no frozen start identity"):
        runner.inventory(tmp_path, ledger(), {"order": [job], "total_seats": 1}, {}, {})
    assert extra.exists()


def test_verified_synthetic_schedule_can_be_inspected_but_never_dispatches(
    runner, tmp_path, monkeypatch
):
    mode = "synthetic_dry_run"
    spec = {
        "evidence_mode": mode,
        "metadata_source": {},
        "order": [],
        "total_seats": 720,
    }
    (tmp_path / "plan.json").write_bytes(runner.canonical({"specification": spec}))
    monkeypatch.setattr(
        runner, "verify", lambda *args: {"evidence_mode": mode, "selected": []}
    )
    monkeypatch.setattr(runner, "load_runtime", lambda path: (ledger(), {}))
    monkeypatch.setattr(
        runner,
        "_run_remaining",
        lambda *args: pytest.fail("Attempted official dispatch"),
    )
    args = (
        tmp_path,
        "plan",
        "freeze",
        tmp_path,
        tmp_path,
        Path(runner.__file__),
        tmp_path,
    )
    assert runner.dispatch(*args)["new_model_requests"] == 0
    with pytest.raises(ValueError, match="Synthetic"):
        runner.dispatch(*args, live=True, p8="some-p8")
    assert [p.name for p in tmp_path.iterdir()] == ["plan.json"]


def test_terminal_marker_cannot_hide_an_unstarted_or_unbound_draw(runner, tmp_path):
    job = {"task": "one", "arm": "L4", "rep": 1}
    spec = {"order": [job], "total_seats": 1}
    frozen = {"plan_sha256": "plan", "execution_freeze_sha256": "freeze"}
    (tmp_path / "complete.json").write_bytes(
        runner.canonical({**frozen, "terminal_seats": 1})
    )
    with pytest.raises(ValueError, match="completion receipt"):
        runner.inventory(tmp_path, ledger(), spec, {}, frozen)
    folder = runner.folder_for(tmp_path, job)
    folder.mkdir(parents=True)
    (folder / "started.json").write_bytes(
        runner.canonical({"job": job, **frozen, "execution_freeze_sha256": "other"})
    )
    with pytest.raises(ValueError, match="another freeze"):
        runner.inventory(tmp_path, ledger(), spec, {}, frozen)


def test_one_provider_reply_cannot_fill_two_draws(runner, tmp_path):
    ids = defaultdict(set)
    receipt = {
        "http_status": 200,
        "returned_model": "deepseek-flash",
        "request_id": "one-response",
    }
    first = row(**receipt)
    second = {**row(**receipt), "local_request_id": "another-intent"}
    runner.ledger_check(ledger(first), tmp_path, False, ids)
    with pytest.raises(ValueError, match="reused"):
        runner.ledger_check(ledger(second), tmp_path, False, ids)
