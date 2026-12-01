from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import four_layout_development

    return four_layout_development


@pytest.fixture
def roster():
    return [
        {"task_id": "one", "family_id": "a", "size": "2x2", "input_sha256": "1" * 64},
        {"task_id": "two", "family_id": "b", "size": "2x4", "input_sha256": "2" * 64},
    ]


def seat(subject, arm, verdict, **edits):
    return {
        "task_id": subject["task_id"],
        "input_sha256": subject["input_sha256"],
        "plan_sha256": "a" * 64,
        "arm": arm,
        "verdict": verdict,
        "reason_code": "technical",
        "artifact_sha256": "b" * 64 if verdict == "pass" else None,
        **edits,
    }


def test_distinguishes_model_only_pass_from_missing(study, roster):
    one, two = roster
    observations = [
        seat(one, "L5", "pass", layout_ms=46, model_calls=1, total_tokens=123),
        seat(one, "L6", "fail", layout_ms=9, model_calls=0, total_tokens=0),
        seat(two, "L5", "fail"),
    ]
    summary = study.summarize(roster, observations)["cohorts"]
    whole = summary["all"]
    assert whole["arms"]["L6"]["model_calls"] == {"observed": 1, "sum": 0}
    assert whole["arms"]["L5b"]["unknown"] == 2
    assert whole["L6_coverage_relative_to_L5"] == "observed_program_gap"
    assert whole["pairs"]["L6_minus_L5"]["effect_bounds"] == [-0.5, 0]
    assert summary["2x4"]["L6_coverage_relative_to_L5"] == "unknown_pairs_remain"


def test_zero_net_can_still_have_uncovered_model_success(study, roster):
    one, two = roster
    observations = [
        seat(one, "L5", "pass"),
        seat(one, "L6", "fail"),
        seat(two, "L5", "fail"),
        seat(two, "L6", "pass"),
    ]
    summary = study.summarize(roster, observations)["cohorts"]["all"]
    assert summary["pairs"]["L6_minus_L5"]["effect"] == 0
    assert summary["L6_coverage_relative_to_L5"] == "observed_program_gap"
    observations[1] = seat(one, "L6", "pass")
    assert (
        study.summarize(roster, observations)["cohorts"]["all"][
            "L6_coverage_relative_to_L5"
        ]
        == "covers_model_successes_on_this_cohort"
    )


def test_rejects_changed_request_or_plan_and_success_without_bytes(study, roster):
    one = roster[0]
    original = seat(one, "L5", "pass")
    for invalid in (
        seat(one, "L6", "pass", plan_sha256="c" * 64),
        seat(one, "L6", "pass", input_sha256="d" * 64),
        seat(one, "L6", "pass", artifact_sha256=None),
        original,
    ):
        with pytest.raises(ValueError):
            study.summarize(roster, [original, invalid])
