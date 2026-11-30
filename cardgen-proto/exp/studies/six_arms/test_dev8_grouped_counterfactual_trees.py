import copy

import pytest
from six_arms import dev8_grouped_counterfactual_fallback as fallback
from six_arms import dev8_grouped_counterfactual_trees as family


@pytest.fixture
def card():
    return {
        "title": "Title",
        "items": [
            {"id": "p", "entity": "first", "role": "primary"},
            {"id": "s", "entity": "first", "role": "support"},
            {"id": "q", "entity": "second", "role": "primary"},
        ],
        "actions": [{"id": "a", "entity": "first"}],
    }


def test_all_policies_accounted_for_and_input_unchanged(card):
    snapshot = copy.deepcopy(card)
    candidates = family.enumerate_trees(card)
    keys = {family.encode_tree(c["tree"]) for c in candidates}
    assert len(keys) == len(candidates) > 1
    assert sum(c["policy_count"] for c in candidates) == 864
    for c in candidates:
        family.verify_structure(card, c["tree"])
    assert card == snapshot


def test_flattened_owner_rejected_even_when_order_is_unchanged(card):
    refs = [
        ("text", "title"),
        ("text", "p"),
        ("text", "s"),
        ("button", "a"),
        ("text", "q"),
    ]
    tree = {
        "root": family.box("column", [family.leaf(kind, ref) for kind, ref in refs])
    }
    with pytest.raises(ValueError, match="Separated records or reassigned action"):
        family.verify_structure(card, tree)


def test_collapses_redundant_policies_and_rejects_source_omission():
    card = {
        "title": "Title",
        "items": [{"id": "v", "entity": "e", "role": "primary"}],
        "actions": [],
    }
    candidates = family.enumerate_trees(card)
    assert {c["tree"]["root"]["kind"] for c in candidates} == {"row", "column"}
    assert sorted(c["policy_count"] for c in candidates) == [432, 432]
    with pytest.raises(ValueError, match="Lost, reordered or duplicated facts"):
        family.verify_structure(card, {"root": family.leaf("text", "title")})


def test_first_fit_preserves_old_card_then_stops_on_first_eligible_group():
    trace = [
        {"outcome": "requires_compact_font"},
        {"outcome": "passed", "id": 1},
        {"outcome": "passed", "id": 2},
    ]
    assert fallback.first_fit(True, trace) == ("original", 0, None)
    assert fallback.first_fit(False, trace) == ("grouped", 2, trace[1])
    assert fallback.first_fit(False, trace[:1]) == ("exhausted", 1, None)
