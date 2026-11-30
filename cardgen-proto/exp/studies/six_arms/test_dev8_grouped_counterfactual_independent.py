from six_arms import dev8_grouped_counterfactual_independent as search
from six_arms import dev8_grouped_counterfactual_trees as family


def test_reduced_shapes_cover_legal_local_trees_in_frozen_order():
    assert search.shapes((0, 1)) == (("row", (0, 1)), ("column", (0, 1)))
    assert len(set(search.shapes((0, 1, 2)))) == 6
    assert len(set(search.shapes((0, 1, 2, 3)))) == 22


def test_separate_entity_choices_preserve_action_owner_and_side_title():
    content = {
        "title": "title",
        "items": [
            {"role": "primary", "id": "p", "entity": "first"},
            {"role": "support", "id": "s", "entity": "second"},
        ],
        "actions": [{"id": "a", "entity": "first"}, {"id": "b", "entity": "second"}],
    }
    outer, inner = search.menus(content)
    trees = list(search.proposals(content))
    assert [len(options) for options in inner] == [2, 2]
    assert len({family.encode_tree(tree) for tree in trees}) == 4 * len(outer)
    for tree in trees:
        family.verify_structure(content, tree)
        root = tree["root"]
        assert not (
            root["kind"] == "column" and root["children"][0].get("ref") == "title"
        )
