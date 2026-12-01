from six_arms.fair_confirmation import timing_diagnostics


def test_conditional_and_early_timing_preserve_the_assigned_and_observed_denominators():
    def seat(case, arm, generation, *, passed=None, stage=None, continuous=True):
        return case, {
            "arm": arm,
            "generation_ms": generation,
            "common_exit_ms": 3 if stage is None else None,
            "final_delivery": passed,
            "timing_status": "continuous" if continuous else "incomplete",
            "status": "contract_rejected" if stage else "accepted",
            "failed_stage": stage,
        }

    roster = {case: {} for case in ("opaque1", "opaque2", "opaque3", "opaque4")}
    report = timing_diagnostics.summarize(
        roster,
        [
            seat("opaque1", "L4", 15, passed=True),
            seat("opaque1", "L5", 10, passed=True),
            seat("opaque2", "L4", 14, passed=True),
            seat("opaque2", "L5", 7, passed=True, continuous=False),
            seat("opaque3", "L4", 1, passed=False, stage="geometry"),
            seat("opaque4", "L4", 9),
        ],
    )
    l4 = report["by_arm"]["L4"]
    assert l4["assigned"] == 4
    assert [v["eligible"] for v in l4["terminal_by_final_delivery"].values()] == [
        2,
        1,
        1,
    ]
    assert l4["early_terminal_by_stage"]["geometry"]["p50_ms"] == 1
    l5 = report["by_arm"]["L5"]["terminal_by_final_delivery"]
    assert l5["pass"]["eligible"] == 2 and l5["pass"]["observed"] == 1
    contrast = report["paired_both_delivered_right_minus_left_ms"]["L5-L4"]
    assert contrast["eligible"] == 2 and contrast["observed"] == 1
    assert contrast["p50_ms"] == -5
    assert "opaque" not in repr(report)
