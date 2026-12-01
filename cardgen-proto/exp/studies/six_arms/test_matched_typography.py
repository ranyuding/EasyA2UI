import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from six_arms.harness_v2 import model_stages as model
from six_arms.matched_typography import (
    model_messages,
    parse_model,
    solve_program,
    typography,
)


def test_prescribed_typography_and_explicit_infeasibility():
    engine = SimpleNamespace(model=model)
    fonts = typography(model._EXAMPLE_GEOMETRY)
    args = (
        model._EXAMPLE_SOURCE,
        model._EXAMPLE_CONTENT,
        model._EXAMPLE_STRUCTURE,
        fonts,
    )
    raw = json.dumps(model._EXAMPLE_GEOMETRY)
    assert parse_model(engine, raw, *args) == model._EXAMPLE_GEOMETRY
    assert parse_model(engine, '{"infeasible":true}', *args) is None
    changed = deepcopy(model._EXAMPLE_GEOMETRY)
    changed["root"]["children"][1]["style"]["lineHeight"] = 1.3
    with pytest.raises(ValueError, match="violates prescribed typography"):
        parse_model(engine, json.dumps(changed), *args)


def test_new_prompt_uses_shared_content_without_historical_boxes():
    fonts = typography(model._EXAMPLE_GEOMETRY)
    _, user = model_messages(
        model, "2x2", model._EXAMPLE_CONTENT, model._EXAMPLE_STRUCTURE, fonts
    )
    payload = json.loads(user["content"].removeprefix("本次输入："))
    assert payload["source"] == {"size": "2x2"}
    assert payload["content"] == model._EXAMPLE_CONTENT
    assert payload["tree"] == model._EXAMPLE_STRUCTURE
    assert list(payload["fixedTypographyByRef"]["title"].values()) == list(
        fonts["title"]
    )


def _font_style(node, entries, compact):
    return 14, 400


def _geometry_fixture(structure, content):
    leaf = {"kind": "text", "ref": "value"}
    size, weight = _font_style(leaf, content, False)
    node = leaf  # Use the same assignment context as the production recipe.
    line_height = 1.3
    return {
        "root": {
            **node,
            "style": {
                "fontSize": size,
                "fontWeight": weight,
                "lineHeight": line_height,
            },
        }
    }


def test_program_sets_all_three_prescribed_values_without_mutating_stock_code():
    engine = SimpleNamespace(
        program=SimpleNamespace(program_geometry=_geometry_fixture)
    )
    fixed = {"value": (16, 700, 1.4)}
    assert typography(solve_program(engine, {}, {}, fixed)) == fixed
    assert typography(_geometry_fixture({}, {})) == {"value": (14, 400, 1.3)}
