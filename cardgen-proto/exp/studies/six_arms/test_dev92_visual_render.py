import json
from pathlib import Path

import pytest


@pytest.fixture
def render(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import dev92_visual_render

    return dev92_visual_render


def test_paint_preservation_blocks_style_injection(render):
    theme = {
        "width": 150,
        "fontColor": "#FF1F4799",
        "linearGradient": {
            "direction": "RightBottom",
            "colors": [["#FFCBDDFE", 0], ["#FFF1F6FE", 1]],
        },
    }
    assert render.projected_styles(theme, {"RightBottom"}) == theme
    with pytest.raises(render.web.Unsupported, match="unsafe_paint_color"):
        render.projected_styles(
            {**theme, "fontColor": '#331F4799" hidden="true'}, {"RightBottom"}
        )
    with pytest.raises(render.web.Unsupported, match="unsafe_gradient"):
        render.projected_styles(theme, {"Left"})


def test_reuses_binding_projection_and_exposes_button_identity(render):
    messages = [
        {"createSurface": {"surfaceId": "surface_card"}},
        {
            "updateComponents": {
                "surfaceId": "surface_card",
                "components": [
                    {
                        "id": "root",
                        "component": "Column",
                        "children": ["root_0", "root_1"],
                        "styles": {"width": 150, "height": 150},
                    },
                    {
                        "id": "root_0",
                        "component": "Text",
                        "content": {"path": "/data/value"},
                        "styles": {"fontSize": 14},
                    },
                    {
                        "id": "root_1",
                        "component": "Button",
                        "label": "Open",
                        "onClick": {"call": "open"},
                        "styles": {"backgroundColor": "#331F4799"},
                    },
                ],
            }
        },
        {
            "updateDataModel": {
                "surfaceId": "surface_card",
                "path": "/",
                "value": {"data": {"value": "<temperature>"}},
            }
        },
    ]
    html, expected = render.prepare(
        {"size": "2x2", "a2ui": "\n".join(map(json.dumps, messages)).encode()}
    )
    assert "&lt;temperature&gt;" in html[0]
    assert 'data-cid="g2" data-button="1"' in html[0]
    assert "rgba(31,71,153,0.2)" in html[0]
    assert expected == {
        "g1": {"role": "Text", "text": "<temperature>"},
        "g2": {"role": "Button", "text": "Open"},
    }
