"""Exercise per-path text and button value mutations with synthetic A2UI."""

import json

import pytest
from six_arms.formal_binding_value_mutations import evaluate
from six_arms.formal_binding_value_replay import alternate_text_state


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


@pytest.mark.parametrize(
    ("reported", "other_has_binding", "expected"),
    [
        ("电量 7", True, "full_text_at_other_bound_control"),
        ("电量 7", False, "full_text_at_unattributed_control"),
        ("7", True, "sample_only_at_other_bound_control"),
        ("17", True, "no_exact_text_in_crop"),
    ],
)
def test_alternate_text_requires_an_exact_match_and_checks_its_owner(
    reported, other_has_binding, expected
):
    path, other = "/data/target", "/data/other"
    carrier = text("missing", "{{ '电量 ' + ${/data/target} }}")
    visible = {
        "type": "Text",
        "visible": "true",
        "bounds": "[1,1][40,15]",
        "opacity": "1",
    }
    inventory = {
        "other": [{**visible, "text": reported}],
        "outside": [{**visible, "text": "电量 7", "bounds": "[150,1][190,15]"}],
        "hidden": [{**visible, "text": "电量 7", "opacity": "0"}],
        "duplicate": [{**visible, "text": "电量 7"}] * 2,
        "button": [{**visible, "text": "电量 7", "type": "Button"}],
    }
    state = alternate_text_state(
        path,
        [carrier],
        {"other": {other}} if other_has_binding else {},
        inventory,
        (0, 0, 150, 150),
        {"data": {"target": 7, "other": reported}},
        {path: 7, other: reported},
        {"other"},
    )
    assert state == expected
