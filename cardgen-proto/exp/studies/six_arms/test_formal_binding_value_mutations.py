"""Exercise per-path text and button value mutations with synthetic A2UI."""

import json

import pytest
from six_arms.formal_binding_value_mutations import evaluate


def wire(data, *leaves):
    surface = "synthetic"
    root = {"id": "root", "component": "Row", "children": [c["id"] for c in leaves]}
    messages = [
        {"createSurface": {"surfaceId": surface}},
        {
            "updateComponents": {
                "surfaceId": surface,
                "root": "root",
                "components": [root, *leaves],
            }
        },
        {"updateDataModel": {"surfaceId": surface, "path": "/", "value": data}},
    ]
    return "\n".join(json.dumps(m, ensure_ascii=False) for m in messages).encode()


def text(node_id, content):
    return {"id": node_id, "component": "Text", "content": content}


def test_direct_and_shared_expression_update_only_their_exact_carriers():
    left, right = "/data/left", "/data/right"
    raw = wire(
        {"data": {"left": 7, "right": 7}},
        text("left", {"path": left}),
        text("right", {"path": right}),
        text("static", "7"),
        {
            "id": "summary",
            "component": "Button",
            "label": "{{ '合计' + ${/data/left} + ' / ' + ${/data/right} }}",
        },
    )
    samples = {left: 7, right: 7}
    expected = {left: "exact_change", right: "exact_change"}
    assert evaluate(raw, samples, [left, right]) == expected
    assert evaluate(raw, samples, [right, left]) == expected
    assert samples == {left: 7, right: 7}


@pytest.mark.parametrize(("source", "seed"), [(True, 1), (1, True)])
def test_booleans_and_equal_numbers_do_not_match_the_seed(source, seed):
    path = "/data/level"
    raw = wire({"data": {"level": source}}, text("level", {"path": path}))
    assert evaluate(raw, {path: seed}, [path]) == {path: "seed_mismatch"}


def test_escaped_nested_keys_and_nonzero_list_index():
    path = "/data/a~1b/1/~01"
    raw = wire(
        {"data": {"a/b": [{"~1": "项目1"}, {"~1": "项目2"}]}},
        text("project", {"path": path}),
    )
    assert evaluate(raw, {path: "项目2"}, [path]) == {path: "exact_change"}


def test_unsupported_text_carrier_prevents_positive_mutation_results():
    supported, opaque = "/data/left", "/data/right"
    raw = wire(
        {"data": {"left": 7, "right": 8}},
        text("direct", {"path": supported}),
        text("formula", "{{ ${/data/right} * 2 }}"),
    )
    assert evaluate(raw, {supported: 7, opaque: 8}, [supported, opaque]) == {
        supported: "unresolved_graph",
        opaque: "unresolved_graph",
    }


def test_data_value_without_a_display_reference_is_not_referenced():
    path = "/data/level"
    raw = wire({"data": {"level": 7}}, text("sample", "7"), text("path", path))
    assert evaluate(raw, {path: 7}, [path]) == {path: "not_referenced"}


def test_non_scalar_seed_does_not_prove_a_value_update():
    path = "/data/range"
    raw = wire({"data": {"range": [7, 8]}}, text("range", {"path": path}))
    assert evaluate(raw, {path: [7, 8]}, [path]) == {path: "non_scalar"}
