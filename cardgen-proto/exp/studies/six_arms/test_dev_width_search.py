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


def test_fixed_tree_sizes_every_child_without_regrouping(search, monkeypatch):
    from six_arms import dev_fixed_tree_fit as fixed
    from six_arms.portable_layout_menus import stage

    content = {
        "size": "2x2",
        "title": "",
        "items": [
            {"id": ref, "text": ref, "role": "support", "entity": "same"}
            for ref in ("a", "b", "c")
        ],
        "actions": [],
    }
    tree = {
        "root": {
            "kind": "row",
            "children": [{"kind": "text", "ref": ref} for ref in ("a", "b", "c")],
        }
    }
    monkeypatch.setattr(
        search.bounds, "leaf_boxes", lambda *_: [(20 * search.bounds.Q, 18)]
    )
    monkeypatch.setattr(
        stage,
        "_measure",
        lambda: SimpleNamespace(
            text=lambda *_args, **_opts: SimpleNamespace(height=18, lines=1)
        ),
    )
    results = list(fixed.candidates(stage, [tree], content))
    assert len(results) == 3
    assert all(
        index == 0 and fixed.topology(result["root"]) == fixed.topology(tree["root"])
        for index, result in results
    )
    assert [
        [n["style"]["width"] for n in result["root"]["children"]]
        for _, result in results
    ] == [[40, 41, 41], [82, 20, 20], [20, 20, 82]]


@pytest.mark.parametrize(
    ("spare_width", "expected_widths"),
    [("balanced", [73, 53]), ("left", [101, 25]), ("right", [45, 81])],
)
def test_geometry_distributes_width_and_preserves_grouped_action(
    search, monkeypatch, spare_width, expected_widths
):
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
    geometries = list(search.candidates(stage, content, spare_width=spare_width))
    assert geometries
    (row,) = (
        g["root"]["children"][1]
        for g in geometries
        if g["root"]["children"][1]["kind"] == "row"
    )
    assert [child["style"]["width"] for child in row["children"]] == expected_widths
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
