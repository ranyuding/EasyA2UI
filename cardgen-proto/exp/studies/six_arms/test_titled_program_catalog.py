from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import titled_program_catalog

    return titled_program_catalog


def plan(size):
    return {
        "size": size,
        "title": "Status",
        "items": [
            {"id": "p", "text": "60", "role": "primary", "entity": "record"},
            {"id": "q", "text": "4", "role": "support", "entity": "record"},
            {"id": "r", "text": "8", "role": "support", "entity": "record"},
        ],
        "actions": [{"id": "go", "label": "Open", "entity": "record"}],
    }


def test_square_packing_keeps_title_order_and_owned_action(catalog):
    data = plan("2x2")
    source = {"size": "2x2"}
    original = deepcopy(data)
    base = catalog.menus.stage.program_route(data)
    existing = [{"id": "existing", "tree": base}]
    options = catalog.extend_menu(existing, data, source)
    assert options[0] is existing[0]
    assert len(options) > 1
    assert any(
        node["kind"] == "row"
        and catalog.menus.leaf_sequence(node) == [("text", "q"), ("text", "r")]
        for o in options
        for node in catalog.menus.nodes(o["tree"]["root"])
    )
    for option in options:
        root = option["tree"]["root"]
        assert root["children"][0] == {"kind": "text", "ref": "title"}
        assert catalog.menus.leaf_sequence(root) == catalog.menus.leaf_sequence(
            base["root"]
        )
        assert any(
            {ref for _, ref in catalog.menus.leaf_sequence(body)}
            == {"p", "q", "r", "go"}
            for body in root["children"][1:]
        )
    assert catalog.extend_menu(options, data, source) == options
    assert data == original and len(existing) == 1


def test_wide_single_value_and_mismatched_owner(catalog):
    data = plan("2x4")
    data["items"] = data["items"][:1]
    data["actions"] = []
    source = {"size": "2x4"}
    options = catalog.extend_menu([], data, source)
    assert len(options) == 1
    assert options[0]["tree"] == catalog.menus.stage.program_route(data)
    # A named action cannot be attached to the only visible, unrelated record.
    data["actions"] = [{"id": "unrelated", "label": "Other", "entity": "other"}]
    assert catalog.extend_menu([], data, source) == []
    with pytest.raises(ValueError, match="sizes differ"):
        catalog.extend_menu([], data, {"size": "2x2"})


def test_id_conflict_never_replaces_baseline(catalog):
    data = plan("2x2")
    source = {"size": "2x2"}
    options = catalog.extend_menu([], data, source)
    existing = [{"id": options[0]["id"], "tree": options[1]["tree"]}]
    with pytest.raises(ValueError, match="Conflicting"):
        catalog.extend_menu(existing, data, source)
