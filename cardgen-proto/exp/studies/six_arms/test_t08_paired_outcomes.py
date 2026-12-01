import pytest
from six_arms import t08_paired_outcomes as study
from six_arms import t08_remaining_pairs as remaining
from six_arms import t08_transport_continuation as continuation


def row(
    task,
    arm,
    status,
    *,
    http_ms=20,
    live_ms=30,
    decoded=True,
    started="2026-12-01T06:00:00+00:00",
    completion=3,
):
    return {
        "task": task,
        "arm": arm,
        "provider_completed": True,
        "ledger": {
            "receipt": {
                "http_ms": http_ms,
                "started_utc": started,
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": completion,
                    "total_tokens": 10 + completion,
                    "prompt_cache_hit_tokens": 4,
                    "prompt_cache_miss_tokens": 6,
                },
            }
        },
        "format": {"format_decoded": decoded},
        "evaluation": {"status": status},
        "live_execution_ms": live_ms,
    }


def test_missing_bounds_keep_full_denominator_and_paired_clock_coverage():
    pairs = [
        {"task": task, "size": size, "arms": order}
        for task, size, order in (
            ("one", "2x2", study.ARMS),
            ("two", "2x2", study.ARMS[::-1]),
            ("three", "2x4", study.ARMS),
            ("four", "2x4", study.ARMS[::-1]),
        )
    ]
    rows = [
        row("one", "direct", "accepted"),
        row(
            "one",
            "controlled_text",
            "callback_failed",
            decoded=False,
            http_ms=18,
            live_ms=29,
            completion=1,
        ),
        row("two", "controlled_text", "accepted", started="2026-12-02T06:00:00+00:00"),
        row("three", "direct", "geometry_unknown"),
        row("three", "controlled_text", "stage_rejected", http_ms=None),
    ]
    result = study.summarize(
        pairs, rows, {"one": "a", "two": "b", "three": "b", "four": "c"}
    )
    block = result["all_assigned"]
    tech = block["technical"]
    assert block["families"] == 3
    assert (
        tech["total_assigned"],
        tech["complete_pairs"],
        tech["only_direct_pass"],
    ) == (4, 1, 1)
    assert tech["all_assigned_difference_bounds_controlled_minus_direct"] == [
        -0.75,
        0.25,
    ]
    assert tech["paired_cluster_percentile_ci95"] is None
    assert block["arms"]["direct"]["accepted_count_range"] == [1, 4]
    assert (
        block["arms"]["controlled_text"]["technical_status_counts"][
            "controlled_format_rejected"
        ]
        == 1
    )
    assert block["paired_measured_differences"]["http_ms"] == {
        "paired": 1,
        "median_controlled_minus_direct": -2,
        "controlled_lower": 1,
        "equal": 0,
        "controlled_higher": 0,
    }
    assert block["paired_measured_differences"]["live_execution_ms"]["paired"] == 2
    assert (
        block["paired_measured_differences"]["completion_tokens"][
            "median_controlled_minus_direct"
        ]
        == -1
    )
    assert (
        block["arms"]["controlled_text"]["list_price"][
            "metered_without_classified_clock"
        ]
        == 2
    )
    assert (
        result["strata"]["2x4/controlled_text_first"]["technical"]["pairs_with_missing"]
        == 1
    )


@pytest.mark.parametrize(
    ("start", "elapsed", "window"),
    [
        ("2026-12-01T05:59:59+00:00", 999, "off_peak"),
        ("2026-12-01T05:59:59+00:00", 1000, "cross_boundary"),
        ("2026-12-01T06:00:00+00:00", 1, "peak"),
        ("2026-12-01T06:00:00+00:00", -1, None),
        ("2026-12-01T06:00:00+00:00", float("inf"), None),
        ("2026-12-02T06:00:00+00:00", 1, None),
        ("2026-12-01T23:59:59+00:00", 1000, None),
        ("2026-12-01T06:00:00+08:00", 1, None),
    ],
)
def test_price_window_requires_verified_day_and_whole_interval(start, elapsed, window):
    assert study.tariff_window(start, elapsed) == window


def test_boundary_bounds_and_usage_reconciliation():
    sample = row(
        "one", "direct", "accepted", http_ms=1000, started="2026-12-01T05:59:59Z"
    )
    quote = study.list_price([study.observation(sample)])
    assert quote["estimate_priced_requests_only"] == {
        "lower_nanodollars": 2712,
        "upper_nanodollars": 5424,
    }
    sample["ledger"]["receipt"]["usage"]["total_tokens"] = 11
    with pytest.raises(ValueError, match="Token totals differ"):
        study.observation(sample)


@pytest.mark.parametrize("started", [1, 2])
def test_continuation_keeps_only_new_full_pairs_and_rejects_service_refusal(started):
    pairs = [{"task": task, "arms": study.ARMS} for task in ("a", "b", "c")]
    original = [
        {"task": "a", "arm": arm, "provider_completed": True}
        for arm in study.ARMS[:started]
    ]
    original[-1].update(
        provider_completed=False,
        ledger={
            "state": "failed",
            "raw_sha256": None,
            "receipt": {
                "error_class": "ConnectError",
                "transport_error_type": "TransportUncertain",
            },
        },
    )
    terminal = {"status": "stopped_provider_receipt"}
    assert continuation.untouched_pairs(pairs, original, terminal) == pairs[1:]
    assert remaining.ordered_remainder(pairs, original, terminal) == (1, True)
    original[-1]["ledger"]["receipt"]["http_status"] = 402
    with pytest.raises(ValueError, match="only a sealed connection error"):
        continuation.untouched_pairs(pairs, original, terminal)
    assert remaining.ordered_remainder(pairs, original, terminal) == (len(pairs), True)
