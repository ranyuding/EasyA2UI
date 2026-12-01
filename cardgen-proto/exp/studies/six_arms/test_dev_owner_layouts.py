from six_arms import dev92_readability, dev_owner_layouts
from six_arms.harness_v2 import program_stages as stage
from six_arms.portable_layout_menus import leaf_sequence


def test_wide_owner_bands_preserve_title_and_action_scope():
    content = {
        "size": "2x4",
        "title": "概览",
        "items": [
            {"id": ref, "text": ref, "role": "support", "entity": owner}
            for ref, owner in [("a", "甲"), ("b", "甲"), ("c", "乙"), ("d", "丙")]
        ],
        "actions": [{"id": "open", "label": "查看", "entity": "乙"}],
    }
    options = list(dev_owner_layouts.candidates(stage, content))
    original = leaf_sequence(stage.program_route(content)["root"])
    assert options
    assert all(leaf_sequence(tree["root"]) == original for tree in options)
    for option in options:
        root = option["root"]
        assert root["children"][0]["ref"] == "title"
        pending = [root]
        while pending:
            node = pending.pop()
            children = node.get("children", [])
            if {child.get("ref") for child in children} >= {"open"}:
                assert [child["ref"] for child in children] == ["c", "open"]
            pending.extend(children)
    content["items"][3]["entity"] = "甲"
    assert not list(dev_owner_layouts.candidates(stage, content))


def test_measured_ranking_distinguishes_wrapping_from_numeric_splits():
    original = dev92_readability.leaf_profile(
        "到期 04-01",
        [[c, [0 if i < 6 else 10]] for i, c in enumerate("到期 04-01")],
        [(3, 8)],
    )
    intact = dev92_readability.leaf_profile(
        "到期 04-01",
        [[c, [0 if i < 3 else 10]] for i, c in enumerate("到期 04-01")],
        [(3, 8)],
    )
    assert original == (1, 0, 1)
    assert intact == (0, 0, 1)
    assert dev92_readability.dominates({"date": intact}, {"date": original})
    assert not dev92_readability.dominates(
        {"date": intact, "weekday": (0, 1, 2)}, {"date": original, "weekday": (0, 0, 0)}
    )
    assert dev92_readability.leaf_profile("一", [["一", []]], []) is None
