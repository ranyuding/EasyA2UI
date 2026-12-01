"""Check cache coverage and its integration with sealed execution reads."""

import json
from collections import Counter

import pytest
from six_arms.fair_confirmation import (
    cache_diagnostics,
    formal_execute,
    runner,
    test_formal_execute,
)

bundle = test_formal_execute.bundle
study = test_formal_execute.study


def _usage(prompt, hit, miss, **details):
    return dict(
        zip(cache_diagnostics.TOKEN_FIELDS, (prompt, hit, miss), strict=True), **details
    )


def _record(stage, usage, status=200):
    return {
        "stage": stage,
        "local_request_id": "private-request-id",
        "receipt": {
            "usage": usage,
            "http_status": status,
            "started_utc": "private-utc",
        },
    }


def test_metered_cache_is_weighted_and_unknown_is_distinct_from_zero():
    cache = cache_diagnostics.CacheDiagnostics("official_http")
    cache.record("L5", 2, [_record("content", _usage(100, 80, 20))])
    cache.record(
        "L5",
        5,
        [
            _record("content", _usage(10, 0, 10)),
            _record("structure", None, status=None),
        ],
    )
    cache.record(
        "L6",
        1,
        [
            _record("content", _usage(15, None, 5)),
            _record("geometry", _usage(100, 75, 20)),
        ],
    )
    cache.record("L1", 4, [])

    report = cache.report()
    assert report["official"] is True
    assert report["all"] == {
        "request_intents": 5,
        "provider_response_receipts": 4,
        "known_cache_usage": 2,
        "missing_cache_usage": 2,
        "inconsistent_cache_usage": 1,
        "known_prompt_tokens": 110,
        "known_prompt_cache_hit_tokens": 80,
        "known_prompt_cache_miss_tokens": 30,
        "token_weighted_hit_rate": 80 / 110,
    }
    assert report["by_arm"]["L5"]["token_weighted_hit_rate"] == 80 / 110
    assert report["by_arm_stage"]["L5"]["structure"]["token_weighted_hit_rate"] is None
    assert report["by_arm_case_position"]["L5"]["5"]["token_weighted_hit_rate"] == 0
    assert report["by_arm_case_position"]["L1"]["4"]["request_intents"] == 0
    assert "private-" not in json.dumps(report)


@pytest.mark.parametrize(
    ("usage", "status"),
    [
        (_usage(10, False, 10), 200),
        (_usage(10, 4, 6, prompt_tokens_details={"cached_tokens": 0}), 200),
        (_usage(10, 4, 6), 503),
        ("invalid", 200),
    ],
)
def test_invalid_cache_metering_does_not_enter_known_totals(usage, status):
    cache = cache_diagnostics.CacheDiagnostics("official_http")
    cache.record("L5", 1, [_record("content", usage, status=status)])
    assert cache.report()["all"]["inconsistent_cache_usage"] == 1
    assert cache.report()["all"]["known_prompt_tokens"] == 0


def test_cache_reads_each_verified_ledger_once_and_labels_rehearsal(study, monkeypatch):
    run, output, plan, _, issue = study

    def with_cache(stage, messages):
        response = issue(stage, messages)
        if stage == "one_shot":
            response["receipt"]["usage"].update(_usage(1, 1, 0))
        return response

    pins = {"run_sha256": run(issue=with_cache)["run_sha256"]}
    plan_sha256 = runner.digest(plan)
    default = formal_execute.read_completed(output, plan_sha256, **pins)

    ledger = formal_execute._ledger
    reads = Counter()

    def record_read(folder, origin):
        reads[folder] += 1
        return ledger(folder, origin)

    monkeypatch.setattr(formal_execute, "_ledger", record_read)
    execution, rows, report = formal_execute.read_completed(
        output, plan_sha256, **pins, include_cache=True
    )
    assert (execution, rows) == default
    assert len(reads) == len(rows)
    assert set(reads.values()) == {1}
    assert report["official"] is False
    assert report["transport_origin"] == "synthetic"
    assert report["by_arm"]["L1"]["token_weighted_hit_rate"] == 1
    total = report["all"]
    assert total["missing_cache_usage"] + total["known_cache_usage"] == len(rows)
    assert all(case not in json.dumps(report) for case, _ in rows)

    with pytest.raises(ValueError, match="externally supplied run digest"):
        formal_execute.read_completed(output, plan_sha256, include_cache=True)
    with pytest.raises(ValueError, match="externally supplied digest"):
        formal_execute.read_completed(
            output, plan_sha256, include_cache=True, run_sha256="0" * 64
        )
