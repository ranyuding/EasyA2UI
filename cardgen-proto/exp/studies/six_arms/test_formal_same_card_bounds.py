import copy
import json
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import formal_same_card_bounds

    return formal_same_card_bounds


def bin_row(a, b, matched, captures=(True, True), count=1):
    return {
        "states": [a, b],
        "captures": list(captures),
        "matching_card": matched,
        "tasks": count,
    }


def test_matching_unknowns_only_remove_net_uncertainty(study):
    rows = [
        bin_row("unknown", "unknown", True, count=2),
        bin_row("fail", "fail", True),
        bin_row("fail", "unknown", False, captures=(True, False)),
        bin_row("unknown", "unknown", False),
    ]
    result = study.summarize(rows)
    assert result["unrestricted_net_bounds"] == [-4, 3]
    assert result["net_bounds_if_equal"] == [-2, 1]
    assert result["net_unresolved_tasks_if_equal"] == 2
    assert result["requests_with_captured_unknown"] == 3
    assert result["variable_net_only_right_can_pass"] == 1
    assert result["variable_net_both_unknown"] == 1
    assert result["capture_positions"] == 9
    assert result["all_captured_visual_units"] == 6
    assert result["unknown_delivery_visual_units"] == 4
    assert result["unknown_positions_without_capture"] == 1
    assert result["captured_unknown_positions_on_variable_net_tasks"] == 2
    with pytest.raises(ValueError, match="contradicts"):
        study.summarize([bin_row("pass", "fail", True)])
    with pytest.raises(ValueError, match="Invalid"):
        study.summarize([bin_row("unknown", "unknown", True, (True, False))])


def test_published_bins_reproduce_and_keep_the_historical_denominators(study):
    table = json.loads(study.TABLE.read_bytes())
    study.verify_public(table)
    a = table["cohorts"]["219/after_common_repair"]
    q = a["L5-L6"]["direct"]["summary"]
    assert (q["matching_cards"], q["unknown_captured_positions"]) == (28, 242)
    assert q["net_bounds_if_equal"] == [-81, 114]
    assert q["requests_with_captured_unknown"] == 142
    assert (
        q["variable_net_only_left_can_pass"],
        q["variable_net_only_right_can_pass"],
        q["variable_net_both_unknown"],
    ) == (37, 4, 77)
    assert (q["all_captured_visual_units"], q["unknown_delivery_visual_units"]) == (
        237,
        218,
    )
    assert (
        q["net_unresolved_tasks_if_equal"],
        q["captured_unknown_positions_on_variable_net_tasks"],
    ) == (118, 194)
    assert a["L5-L4"]["direct"]["summary"]["matching_cards"] == 0
    bad = copy.deepcopy(table)
    row = bad["cohorts"]["219/after_common_repair"]["L5-L6"]["direct"]
    row["bins"][0]["tasks"] += 1
    row["summary"] = study.summarize(row["bins"])
    with pytest.raises(ValueError):
        study.verify_public(bad)
