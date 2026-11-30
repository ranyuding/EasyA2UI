import json
from itertools import product
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import adjacent_continuous

    return adjacent_continuous


def test_undefined_test_keeps_four_holm_slots(study):
    a, b, c, d = study.SECONDARY
    assert study.PRIMARY not in study.SECONDARY
    assert study.adjust_four({a: 0.01, b: None, c: 0.03, d: 0.04}) == pytest.approx(
        {a: 0.04, b: None, c: 0.09, d: 0.09}
    )
    with pytest.raises(ValueError, match="four"):
        study.adjust_four({a: 0.01, c: 0.03, d: 0.04})


def test_measurable_zero_is_distinct_from_missing_and_family_counts_differ(study):
    families = {"first": "siblings", "second": "siblings", "third": "singleton"}
    values = {
        (t, a): {"value": 0 if a != "L3" else None}
        for t, a in product(families, study.ARMS)
    }
    values["first", "L6"]["value"] = 3
    values["second", "L6"]["value"] = -3
    rows = study.summarize_metric(families, values, "value", 1)
    missing, zero, opposed = rows["L3-L2"], rows["L5-L4"], rows["L6-L5"]
    assert (missing["measured_pairs"], missing["unmeasured_pairs"]) == (0, 3)
    assert missing["cluster_bootstrap_ci95"] is None
    assert zero["measured_pairs"] == 3 and zero["cluster_bootstrap_ci95"] == [0, 0]
    assert zero["query_signed_rank"]["p"] is None
    assert opposed["query_signed_rank"]["nonzero"] == 2
    assert opposed["measured_families"] == 2
    assert opposed["family_median_signed_rank"] == {
        "nonzero": 0,
        "p": None,
        "holm_p_four_secondary": None,
    }


def test_frozen_anchor_pairs_match_all_existing_interval_and_rank_evidence(study):
    metrics = json.loads(study.PUBLISHED.read_bytes())["metrics"]
    resources = json.loads(study.TABLE.read_bytes())["cohorts"]["all_assigned"]
    a2 = json.loads(study.TABLE.with_name("formal_web_geometry.json").read_bytes())[
        "paired"
    ]
    for stage, panels in metrics.items():
        for metric, pairs in panels.items():
            assert set(pairs) == set(study.PAIRS)
            for pair in (study.PRIMARY, "L6-L5"):
                name = pair.replace("-", "_minus_")
                raw = (resources if stage == "terminal" else a2[stage])[name][metric]
                result = pairs[pair]
                assert result["measured_pairs"] == raw["known_task_pairs"]
                assert result["unmeasured_pairs"] == raw["missing_task_pairs"]
                assert (
                    result["median_paired_difference"]
                    == raw["paired_median_difference"]
                )
                assert (
                    result["cluster_bootstrap_ci95"]
                    == raw["task_weighted_cluster_bootstrap_ci95"]
                )
                for test in ("query_signed_rank", "family_median_signed_rank"):
                    assert result[test]["p"] == raw[test]["p_two_sided"]
                    assert result[test]["nonzero"] == raw[test]["nonzero"]
                    if pair == study.PRIMARY:
                        assert result[test]["holm_p_four_secondary"] is None
