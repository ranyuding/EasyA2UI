from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import dev92_catalog_summary

    return dev92_catalog_summary


def sample():
    roster = [
        {"task_id": str(n), "size": size, "family_id": "f", "input_sha256": str(n) * 64}
        for n, size in enumerate(("2x2", "2x4", "2x4"), 1)
    ]
    old = [
        {
            "task_id": row["task_id"],
            "input_sha256": row["input_sha256"],
            "plan_sha256": "a" * 64,
            "arm": arm,
            "verdict": "pass",
            "artifact_sha256": "b" * 64,
            "layout_ms": 20,
        }
        for row in roster
        for arm in ("L5", "L5b", "L5c", "L6")
    ]
    return roster, old, deepcopy(old)


def pick(task, arm, events):
    return {
        "task_id": task,
        "arm": arm,
        "menu_count": 3,
        "distinct_feasible_count": 1 if arm == "L5c" else None,
        "phase_calls": events,
    }


def event(origin, req, payload, **overrides):
    return {
        "origin": origin,
        "request_id": req,
        "payload_sha256": payload * 64,
        "usage": {"total_tokens": 44},
        "http_ms": 8,
        **overrides,
    }


def test_observation_transitions_head_to_head_and_time(study):
    roster, old, new = sample()
    old[1].update(verdict="fail", artifact_sha256=None)
    new[2].update(layout_ms=10)
    new[6].update(verdict="fail", artifact_sha256=None)
    new[10].update(verdict="unknown", artifact_sha256=None, layout_ms=None)
    new[5].update(artifact_sha256="e" * 64)
    report = study.summarize(roster, old, new, [pick("1", "L5b", [])])
    all_cases = report["cohorts"]["all"]
    assert all_cases["assigned"] == 3
    assert all_cases["arms"]["old"]["L5b"]["pass"] == 2
    assert all_cases["arms"]["new"]["L5b"]["pass"] == 3
    assert report["cohorts"]["2x4"]["arms"]["new"]["L5c"]["unknown"] == 1
    paired = all_cases["L5c_minus_L5b"]["new"]
    assert (paired["n_known"], paired["n_unknown"]) == (2, 1)
    assert paired["paired_table"] == {
        "both_pass": 1,
        "both_fail": 0,
        "left_only": 1,
        "right_only": 0,
    }
    assert paired["both_pass_paired_layout_ms"]["median"] == -10
    assert paired["paired_layout_ms"] == {
        "observed": 2,
        "missing": 1,
        "median": -5,
        "p95_nearest_rank": 0,
    }
    lc = report["all_seat_transitions"]["L5c"]
    assert lc["old_to_new"]["pass"] == {"pass": 1, "fail": 1, "unknown": 1}
    assert lc["both_pass_identical_artifact"] == 1
    b = report["changed_selectors"]["L5b"]
    assert b["changed_seats"]["old_to_new"]["fail"]["pass"] == 1
    assert b["other_seats"]["both_pass_changed_artifact"] == 1
    assert b["distinct_feasible_counts"] is None
    assert b["menu_size_counts"] == {"3": 1}


def test_receipts_are_unique_while_explicit_unknown_stays_unknown(study):
    roster, old, new = sample()
    req = event("new", "r1", "f")
    unresolved = event("sealed_transport_unknown", None, "d", usage=None, http_ms=None)
    b = pick("2", "L5b", [req, event("historical", "r2", "a"), unresolved])
    c = pick(
        "2",
        "L5c",
        [
            {**req, "origin": "batch_reuse"},
            event("new", "r3", "f", usage=None, http_ms=None),
            unresolved,
        ],
    )
    report = study.summarize(roster, old, new, [b, c])
    calls = report["calls_on_changed_selectors"]
    assert calls["distinct_receipts_all"] == 3
    assert calls["distinct_new_receipts"] == 2
    assert calls["distinct_reused_receipts_excluding_new"] == 1
    assert calls["unresolved_distinct_payloads"] == 1
    assert calls["events_by_origin"]["sealed_transport_unknown"] == 2
    assert calls["new_receipt_tokens_observed_sum"] == 44
    assert calls["new_receipt_tokens_missing"] == 1
    assert calls["new_receipt_http_ms"] == {
        "observed": 1,
        "missing": 1,
        "median": 8,
        "p95_nearest_rank": 8,
    }
    assert report["changed_selectors"]["L5c"]["distinct_feasible_counts"] == {"1": 1}


def test_no_new_calls_and_missing_cost(study):
    roster, old, new = sample()
    new[0].update(tokens=0, layout_ms=0)
    report = study.summarize(roster, old, new, [])
    assert report["calls_on_changed_selectors"]["distinct_receipts_all"] == 0
    arm = report["cohorts"]["all"]["arms"]["new"]["L5"]
    assert arm["total_tokens"] == {"observed": 1, "sum": 0}
    assert arm["layout_ms"]["p95_nearest_rank"] == 20
    assert study.timing(list(range(1, 21)))["p95_nearest_rank"] == 19


def test_rejects_mismatched_source_and_missing_seat(study):
    roster, old, new = sample()
    with pytest.raises(ValueError, match="every assigned"):
        study.summarize(roster, old, new[:-1], [])
    for row in new:
        row["plan_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="changed a shared plan"):
        study.summarize(roster, old, new, [])


def test_rejects_invalid_selection_or_conflicting_receipt(study):
    roster, old, new = sample()
    c = pick("1", "L5c", [])
    with pytest.raises(ValueError, match="trial-fit count"):
        study.summarize(roster, old, new, [{**c, "distinct_feasible_count": 4}])
    with pytest.raises(ValueError, match="duplicate"):
        study.summarize(roster, old, new, [c, c])
    req = event("new", "r1", "9")
    with pytest.raises(ValueError, match="different payloads"):
        study.physical_calls([req, event("batch_reuse", "r1", "8")])
    with pytest.raises(ValueError, match="same selector receipt"):
        study.physical_calls([req, {**req, "usage": {"total_tokens": 45}}])
