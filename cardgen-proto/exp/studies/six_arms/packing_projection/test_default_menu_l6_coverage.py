from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms.packing_projection import default_menu_l6_coverage

    return default_menu_l6_coverage


def test_fallback_only_on_empty_menu_does_not_replace_an_unreadable_winner(audit):
    rows = [
        ("2x2", 2, 2, False, True, None),
        ("2x2", 1, 0, None, True, False),
        ("2x4", 0, 0, None, True, True),
        ("2x4", 0, 0, None, False, None),
    ]
    actual = audit.summarize(audit.histogram(rows))
    assert actual["original_menu_pass"] == 1
    assert actual["original_menu_readable"] == 0
    assert actual["additional_l6_after_empty"] == 2
    assert actual["additional_after_zero_admitted"] == 1
    assert (actual["combined_technical_pass"], actual["combined_readable"]) == (3, 1)
    with pytest.raises(ValueError, match="fallback"):
        audit.summarize(audit.histogram([("2x2", 1, 1, False, True, True)]))


def test_published_development_cohorts_remain_separate(audit):
    table = audit.read(audit.TABLE)
    audit.verify(table)
    ten = table["summary"]["original_development_ten"]["all"]
    eight = table["summary"]["transfer_eight"]["all"]
    assert (ten["original_menu_empty"], ten["additional_l6_after_empty"]) == (5, 1)
    assert (ten["combined_technical_pass"], ten["combined_readable"]) == (6, 5)
    assert (eight["original_menu_empty"], eight["additional_l6_after_empty"]) == (7, 0)
    assert (eight["combined_technical_pass"], eight["combined_readable"]) == (1, 1)
    assert table["rescued_original_ten_leaf_sizes_fp"] == [[12, 14, 20]]
