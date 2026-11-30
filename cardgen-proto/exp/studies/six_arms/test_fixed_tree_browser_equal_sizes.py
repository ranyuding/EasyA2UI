import json

import pytest
from six_arms.fixed_tree_browser_equal_sizes import equalize


def card(title_size, value_size, width, event="open"):
    nodes = [
        {
            "id": "title",
            "component": "Text",
            "text": "T",
            "styles": {"fontSize": title_size, "width": width},
        },
        {
            "id": "value",
            "component": "Text",
            "text": {"path": "/v"},
            "styles": {"fontSize": value_size},
        },
        {
            "id": "action",
            "component": "Button",
            "onClick": event,
            "styles": {"fontSize": width},
        },
    ]
    return b"\n".join(
        json.dumps(p).encode()
        for p in (
            {"createSurface": {}},
            {"updateComponents": {"components": nodes}},
            {"updateDataModel": {"value": {"v": "123"}}},
        )
    )


def test_each_side_only_enlarges_the_smaller_corresponding_text():
    raws = [card(30, 12, 50), card(20, 14, 80)]
    changed, counts, n = equalize(raws)
    assert (counts, n) == ([1, 1], 2)
    for raw, width in zip(changed, [50, 80], strict=True):
        assert [
            n["styles"]
            for n in json.loads(raw.splitlines()[1])["updateComponents"]["components"]
        ] == [{"fontSize": 30, "width": width}, {"fontSize": 14}, {"fontSize": width}]
    identical, counts, _ = equalize([raws[0], raws[0]])
    assert identical == [raws[0], raws[0]] and counts == [0, 0]


def test_missing_size_and_different_action_are_rejected():
    with pytest.raises(ValueError, match="fontSize"):
        equalize([card(None, 14, 80), card(30, 15, 50)])
    with pytest.raises(ValueError, match="actions"):
        equalize([card(30, 14, 80), card(30, 15, 50, "dial")])
