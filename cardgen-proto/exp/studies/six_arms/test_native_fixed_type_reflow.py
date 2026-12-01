from math import ceil
from types import SimpleNamespace

from six_arms.native_fixed_type_reflow import candidates, with_spacing


def test_native_reflow_preserves_font_binding_button_and_canvas():
    def measured(text, width, size, *, max_lines, bold, line_height):
        if width <= 4:
            raise ValueError("No glyph width")
        lines = ceil(len(text) / (width - 4))
        if lines > max_lines:
            raise ValueError("Exceeds its maximum line count")
        return SimpleNamespace(lines=lines, height=ceil(size * line_height * lines + 2))

    raw = [
        {},
        {
            "updateComponents": {
                "components": [
                    {
                        "id": "root",
                        "component": "Column",
                        "children": ["name", "go"],
                        "itemMargin": 8,
                        "styles": {"width": 48, "height": 57, "padding": 6},
                    },
                    {
                        "id": "name",
                        "component": "Text",
                        "content": {"path": "/data/name"},
                        "styles": {
                            "width": 15,
                            "height": 12,
                            "fontSize": 12,
                            "fontWeight": 700,
                            "lineHeight": 1.35,
                            "maxLines": 1,
                        },
                    },
                    {
                        "id": "go",
                        "component": "Button",
                        "label": "open",
                        "styles": {
                            "width": 15,
                            "height": 30,
                            "fontSize": 12,
                            "fontWeight": 500,
                            "lineHeight": 1.35,
                            "maxLines": 1,
                        },
                        "onClick": [{"call": "example"}],
                    },
                ]
            }
        },
        {"updateDataModel": {"value": {"data": {"name": "A"}}}},
    ]
    program = SimpleNamespace(
        render_text=lambda n, d: n.get("label", d["data"]["name"])
    )
    oracle = SimpleNamespace(text=measured)
    assert not list(candidates(raw, program, oracle))
    compact = with_spacing(raw, padding_cap=3, gap_cap=2)
    result = next(candidates(compact, program, oracle))
    root, name, button = result[1]["updateComponents"]["components"]
    assert root == compact[1]["updateComponents"]["components"][0]
    assert root["styles"] == {"width": 48, "height": 57, "padding": 3}
    assert name["content"] == {"path": "/data/name"}
    assert name["styles"]["fontSize"] == 12
    assert name["styles"]["lineHeight"] == 1.35
    assert button["onClick"] == [{"call": "example"}]
    assert button["styles"]["height"] >= 30
    assert result[2] == raw[2]
