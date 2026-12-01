import json
from types import SimpleNamespace

import pytest
from six_arms.fixed_font_reflow import fonts_by_ref, solve_with_fixed_sizes


def _font_style(node, entries, compact):
    return (10 if compact else 20), 400


def _sample_solver(tree, content):
    return [(_font_style(tree, content, compact)) for compact in (False, True)]


def test_normal_and_compact_share_fixed_font_without_changing_baseline():
    harness = SimpleNamespace(program=SimpleNamespace(program_geometry=_sample_solver))
    nodes = {"ref": "text"}
    assert solve_with_fixed_sizes(harness, nodes, {}, {"text": (18, 700, 1.3)}) == [
        (18, 700),
        (18, 700),
    ]
    assert _sample_solver(nodes, {}) == [(20, 400), (10, 400)]


def test_leaf_typography_uses_recursive_ids_and_order():
    tree = {
        "root": {
            "kind": "column",
            "children": [
                {"kind": "text", "ref": "third"},
                {"kind": "button", "ref": "first"},
            ],
        }
    }
    records = [
        {"id": "root", "component": "Column", "children": ["root_0", "root_1"]},
        {
            "id": "root_1",
            "component": "Button",
            "styles": {"fontSize": 14, "fontWeight": 500, "lineHeight": 1.3},
        },
        {
            "id": "root_0",
            "component": "Text",
            "styles": {"fontSize": 18, "fontWeight": 700, "lineHeight": 1.3},
        },
    ]

    def native():
        return (
            "{}\n" + json.dumps({"updateComponents": {"components": records}}) + "\n{}"
        )

    assert fonts_by_ref(tree, native()) == {
        "third": (18, 700, 1.3),
        "first": (14, 500, 1.3),
    }
    records[0]["children"].reverse()
    with pytest.raises(ValueError, match="Native children differ"):
        fonts_by_ref(tree, native())
