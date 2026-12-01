from copy import deepcopy
from pathlib import Path

import pytest
from portable_layout_smoke import smoke_fonts
from wide_direct_action import LAYOUT_ID, extend_menu, stage


def content():
    return {
        "size": "2x4",
        "title": "Reservoir",
        "items": [
            {
                "id": "level",
                "text": "13",
                "entity": "reservoir",
                "role": "metric",
                "path": "/sample/level",
            }
        ],
        "actions": [{"id": "details", "label": "Settings", "entity": "settings"}],
    }


@pytest.mark.parametrize("shared_owner", [True, False])
@pytest.mark.parametrize("width", [300, 320])
def test_wide_action_reuses_tree_and_emits_original_binding_and_handler(
    monkeypatch, shared_owner, width
):
    plan = content()
    if shared_owner:
        plan["actions"][0]["entity"] = plan["items"][0]["entity"]
    original = deepcopy(plan)
    (option,) = extend_menu([], plan)
    assert option["id"] == LAYOUT_ID
    assert option["tree"] == stage.program_route(plan)
    title, value, action = [slot["tree"] for slot in option["slots"]]
    expected_body = (
        [{"kind": "column", "children": [value, action]}]
        if shared_owner
        else [value, action]
    )
    assert option["tree"]["root"]["children"] == [title, *expected_body]
    measure_path = Path(__file__).with_name("reference_text_measure.py")
    monkeypatch.setattr(stage, "MEASURE_FILE", measure_path)
    measure = stage._module("measure", measure_path).TextMeasure(*smoke_fonts())
    monkeypatch.setattr(stage, "_measure", lambda: measure)
    viewport_plan = {**plan, "size": {"width_vp": width, "height_vp": 150}}
    geometry = stage.program_geometry(option["tree"], viewport_plan)
    handler = {"call": "openPanel", "args": {"name": "reservoir"}}
    context = {
        "sample_data": {"sample": {"level": 13}},
        "action_handlers": {"details": handler},
    }
    _, components, frame = stage.program_emit(
        stage.program_theme(geometry, viewport_plan), viewport_plan, context
    )
    widgets = components["updateComponents"]["components"]
    assert widgets[0]["styles"]["width"] == width
    texts = [node for node in widgets if node["component"] == "Text"]
    (button,) = [node for node in widgets if node["component"] == "Button"]
    assert [node["content"] for node in texts] == [
        "Reservoir",
        {"path": "/sample/level"},
    ]
    assert (button["label"], button["onClick"]) == ("Settings", [handler])
    assert frame["updateDataModel"]["value"] == context["sample_data"]
    entries, _ = stage._index(plan)
    for node, ref in zip([*texts, button], [title, value, action], strict=True):
        assert node["styles"]["fontSize"] == stage._font_style(ref, entries, False)[0]
    assert plan == original


@pytest.mark.parametrize(
    "change",
    ["small", "blank_title", "another_value", "support", "no_action", "two_actions"],
)
def test_other_content_uses_original_menu(change):
    plan = content()
    if change == "small":
        plan["size"] = "2x2"
    elif change == "blank_title":
        plan["title"] = " "
    elif change == "another_value":
        plan["items"].append({**plan["items"][0], "id": "another"})
    elif change == "support":
        plan["items"][0]["role"] = "support"
    elif change == "no_action":
        plan["actions"].clear()
    else:
        plan["actions"].append({**plan["actions"][0], "id": "another"})
    menu = [{"id": "existing", "tree": {"root": {"kind": "text", "ref": "title"}}}]
    assert extend_menu(menu, plan) is menu


def test_existing_option_order_and_equivalent_tree_are_preserved():
    plan = content()
    original = [{"id": "existing", "tree": {"root": {"kind": "text", "ref": "title"}}}]
    expanded = extend_menu(original, plan)
    assert [row["id"] for row in expanded] == ["existing", LAYOUT_ID]
    assert expanded[0] is original[0] and len(original) == 1
    assert extend_menu(expanded, plan) is expanded
    equivalent = [{**expanded[-1], "id": "original-layout"}]
    assert extend_menu(equivalent, plan) is equivalent
