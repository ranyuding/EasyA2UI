from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def search(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import dev_width_search

    return dev_width_search


def test_width_frontier_keeps_layout_tradeoff_and_order(search):
    left = search.Box(25, 40, "text", "left")
    right = search.Box(70, 50, "text", "right")
    boxes = search.ordered_boxes([(left,), (right,)], 130, 110)
    assert [(b.width, b.height, b.kind) for b in boxes] == [
        (70, 94, "column"),
        (99, 50, "row"),
    ]
    assert all(b.children == (left, right) for b in boxes)
    assert search.ordered_boxes([(left,), (right,)], 90, 60) == ()


def test_geometry_keeps_title_and_preserves_grouped_action(search, monkeypatch):
    from six_arms.portable_layout_menus import nodes, stage

    content = {
        "size": "2x2",
        "title": "Title",
        "items": [
            {"id": "value", "text": "42", "role": "primary", "entity": "A"},
            {"id": "tag", "text": "Status", "role": "support", "entity": "B"},
        ],
        "actions": [{"id": "enter", "label": "Open", "entity": "A"}],
    }
    sizes = {"title": (40, 18), "value": (45, 28), "tag": (25, 21), "enter": (45, 30)}
    monkeypatch.setattr(
        search.bounds,
        "leaf_boxes",
        lambda _stage, n, *_: [
            (sizes[n["ref"]][0] * search.bounds.Q, sizes[n["ref"]][1])
        ],
    )
    heights = {12: 18, 14: 21, 20: 28}
    monkeypatch.setattr(
        stage,
        "_measure",
        lambda: SimpleNamespace(
            text=lambda _value, _width, size, **_: SimpleNamespace(
                height=heights[size], lines=1
            )
        ),
    )
    geometries = list(search.candidates(stage, content))
    assert geometries
    for geometry in geometries:
        root = geometry["root"]
        assert (root["style"]["width"], root["style"]["height"]) == (150, 150)
        assert root["children"][0]["ref"] == "title"
        assert root["children"][0]["style"]["width"] == 130
        assert search.leaf_sequence(root) == [
            ("text", "title"),
            ("text", "value"),
            ("button", "enter"),
            ("text", "tag"),
        ]
        assert any(
            n["kind"] == "column"
            and search.leaf_sequence(n) == [("text", "value"), ("button", "enter")]
            for n in nodes(root)
        )
        assert [n["style"]["fontSize"] for n in nodes(root) if "ref" in n] == [
            12,
            20,
            14,
            14,
        ]
