from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest


def digest(data):
    return sha256(data).hexdigest()


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import t06_layout_score

    return t06_layout_score


@pytest.fixture
def batch(study):
    roster, cases = [], {}
    for i in range(20):
        task = f"q{i}"
        subject = {
            "task_id": task,
            "family_id": f"family-{i // 2}",
            "size": "2x2" if i < 10 else "2x4",
            "input_sha256": digest(task.encode()),
        }
        roster.append(subject)
        common = {
            **subject,
            **{k: digest((task + k).encode()) for k in study.PROJECTED},
            "renderer_sha256": "a" * 64,
        }
        arms = {
            arm: {
                **common,
                "arm": arm,
                "verdict": "unknown",
                "status": "not_executed",
                "phase_calls": [],
                "native_sha256": None,
                "layout_ms": None,
            }
            for arm in study.development.ARMS
        }
        cases[task] = {**common, "layout_ready": True, "arms": arms}
    return roster, cases


def event(origin, *, phase="pick"):
    return {
        "phase": phase,
        "origin": origin,
        "request_id": "id",
        "payload_sha256": "b" * 64,
        "messages_sha256": "c" * 64,
        "receipt_sha256": "d" * 64,
        "raw_sha256": "e" * 64,
        "usage": {"total_tokens": 13},
        "http_ms": 12,
    }


def test_independent_native_bytes_and_logical_vs_physical_usage(study, batch):
    roster, cases = batch
    arms = cases["q0"]["arms"]
    native = {("q0", arm): arm.encode() for arm in ("L5b", "L5c", "L6")}
    for arm in ("L5b", "L5c", "L6"):
        arms[arm].update(
            status="accepted",
            verdict="pass",
            layout_ms=3,
            native_sha256=digest(native["q0", arm]),
        )
    arms["L5b"]["phase_calls"] = [event("new")]
    arms["L5c"]["phase_calls"] = [event("batch_reuse")]
    # The common planner ran earlier and is not part of any measured arm.
    cases["q0"]["plan_phase_calls"] = [event("new", phase="plan")]
    arms["L5"].update(status="rejected", verdict="fail", layout_ms=5)
    score = study.score(roster, cases, read_native=lambda t, a: native.get((t, a)))
    assert score["primary"] == {
        "assigned": 20,
        "known_pairs": 1,
        "unknown_pairs": 19,
        "L6_only": 1,
        "L5_only": 0,
        "observed_net_on_known_pairs": 1,
        "net_on_all_assigned": None,
        "net_bounds_on_all_assigned": [-18, 20],
    }
    assert score["cohorts"]["all"]["families"] == 10
    assert score["cohorts"]["2x4"]["assigned"] == 10
    assert score["layout_timing_ms"]["L6"] == {
        "observed": 1,
        "missing": 19,
        "median": 3,
        "p95_nearest_rank": 3,
    }
    for arm in ("L5b", "L5c"):
        assert score["cohorts"]["all"]["arms"][arm]["total_tokens"] == {
            "observed": 1,
            "sum": 13,
        }
    usage = score["physical_layout_calls"]
    assert usage["distinct_new_receipts"] == 1
    assert usage["new_total_tokens_if_fully_metered"] == 13


def test_unknown_inputs_and_unconfirmed_request_never_become_a_failure_or_zero_tokens(
    study, batch
):
    roster, cases = batch
    cases["q0"]["layout_ready"] = False
    for seat in cases["q0"]["arms"].values():
        seat["status"] = "upstream_unavailable"
    for arm, attempts in (("L5b", None), ("L5c", 0)):
        call = event("transport_unknown")
        call.update(
            request_id=None, raw_sha256=None, usage=None, new_physical_attempts=attempts
        )
        cases["q1"]["arms"][arm].update(status="transport_unknown", phase_calls=[call])
    score = study.score(roster, cases, read_native=lambda *_: None)
    assert score["primary"]["net_bounds_on_all_assigned"] == [-20, 20]
    usage = score["physical_layout_calls"]
    assert usage["unresolved_distinct_payloads"] == 1
    assert usage["unresolved_physical_attempt_counts_missing"] == 1
    assert usage["new_total_tokens_if_fully_metered"] is None
    assert score["cohorts"]["all"]["arms"]["L5b"]["total_tokens"] == {
        "observed": 0,
        "sum": None,
    }
    for arm in ("L5b", "L5c"):
        call = cases["q1"]["arms"][arm]["phase_calls"][0]
        call.update(
            request_id="partial-id",
            usage={"total_tokens": 4},
            new_physical_attempts=int(arm == "L5b"),
        )
    usage = study.score(roster, cases, read_native=lambda *_: None)[
        "physical_layout_calls"
    ]
    assert usage["unresolved_known_physical_attempts"] == 1
    assert (
        usage["unresolved_tokens_observed_sum"]
        == usage["new_total_tokens_if_fully_metered"]
        == 4
    )
    assert usage["distinct_new_receipts"] == 0


def test_rejects_lost_seats_changed_inputs_and_spurious_acceptance(study, batch):
    roster, cases = batch
    for field in study.PROJECTED:
        changed = deepcopy(cases)
        changed["q5"]["arms"]["L6"][field] = "f" * 64
        with pytest.raises(ValueError):
            study.score(roster, changed, read_native=lambda *_: None)
    missing = deepcopy(cases)
    del missing["q9"]["arms"]["L5"]
    with pytest.raises(ValueError):
        study.score(roster, missing, read_native=lambda *_: None)
    seat = cases["q8"]["arms"]["L6"]
    seat.update(status="accepted", verdict="pass", native_sha256=digest(b"original"))
    with pytest.raises(ValueError):
        study.score(
            roster,
            cases,
            read_native=lambda t, a: b"changed" if (t, a) == ("q8", "L6") else None,
        )


def test_rejects_ambiguous_or_orphan_receipts(study):
    new = event("new")
    reused = event("batch_reuse")
    with pytest.raises(ValueError):
        study.layout_usage([reused])
    with pytest.raises(ValueError):
        study.layout_usage([new, {**reused, "receipt_sha256": "f" * 64}])
    with pytest.raises(ValueError):
        study.layout_usage([new, {**new, "request_id": "different-id"}])
