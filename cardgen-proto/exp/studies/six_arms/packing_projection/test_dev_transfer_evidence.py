from pathlib import Path

import pytest


@pytest.fixture
def metrics(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms.packing_projection import dev_transfer_evidence

    return dev_transfer_evidence


def test_menu_routes_distinguish_singleton_and_empty(metrics):
    def make(menu, feasible, pick):
        return {
            "L5b": {"eligible": menu, "call": {} if menu else None, "pass": False},
            "L5c": {"offered": feasible, "call": {} if pick else None, "pass": False},
        }

    routes = metrics.menu_route(
        [make(["x"], [], False), make(["x", "y"], ["y"], False), make([], [], False)]
    )
    assert [
        (v["initial_candidates"], v["feasible_candidates"], v["L5b_logical_calls"])
        for v in routes
    ] == [(0, 0, 0), (1, 0, 1), (2, 1, 1)]


def test_missing_diagnostics_and_overlapping_reasons(metrics):
    def row(errors):
        return {
            "L5b": {"pass": False},
            "L5c": {
                "pass": False,
                "eligible": ["K"],
                "offered": [],
                "checks": {"K": [{"passed": False, "errors": e} for e in errors]},
            },
        }

    result = metrics.joint_failure_causes(
        [
            row(
                [
                    ["A: vertical layout requires at least 4vp"],
                    [
                        "B: PillButton.label must contain at most 6 characters",
                        "unknown",
                    ],
                ]
            ),
            row([[]]),
            {"L5b": {"pass": False}, "L5c": {"pass": False, "eligible": []}},
        ]
    )
    assert result["both_failed"] == 3 and result["empty_initial_menu"] == 1
    assert (
        result["nonempty_cases_with_vertical_overflow"]
        == result["nonempty_cases_with_button_label_limit"]
        == 1
    )
    assert (
        result["nonempty_cases_with_unclassified_error"]
        == result["nonempty_cases_without_diagnostic"]
        == 1
    )


def test_paired_clock_and_unknown_invoice(metrics):
    assert metrics.clock([-5.8, 2631.8])["median"] == 1313
    assert metrics.clock([])["median"] is None
    with pytest.raises(ValueError):
        metrics.metering(
            {
                "prompt_tokens": 10,
                "completion_tokens": 1,
                "total_tokens": 10,
                "prompt_cache_hit_tokens": 4,
                "prompt_cache_miss_tokens": 6,
                "prompt_tokens_details": {"cached_tokens": 4},
            }
        )
