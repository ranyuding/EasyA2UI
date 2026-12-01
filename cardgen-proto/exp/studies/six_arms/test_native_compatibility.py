import json
from pathlib import Path

import pytest


@pytest.fixture
def compat(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import native_compatibility

    return native_compatibility


def card():
    style = {
        "alignItems": "start",
        "justifyContent": "start",
        "width": 100,
        "height": 100,
    }
    c = [
        {"id": "root", "component": "Column", "children": ["r", "s"], "styles": style},
        {"id": "r", "component": "Row", "children": ["t"], "styles": style.copy()},
        {
            "id": "s",
            "component": "Row",
            "children": ["u"],
            "styles": {**style, "alignItems": "end"},
        },
        {
            "id": "t",
            "component": "Text",
            "content": "{{ 'Count ' + ${/data/items/0/value} + ' units' }}",
            "styles": {"textAlign": "start"},
        },
        {
            "id": "u",
            "component": "Text",
            "content": {"path": "/data/items/0/value"},
            "styles": {"textAlign": "start"},
        },
    ]
    return [
        {"version": "v0.9", k: {"surfaceId": "fixture", **v}}
        for k, v in (
            ("createSurface", {"catalogId": "ohos.a2ui.extended.catalog.form"}),
            ("updateComponents", {"root": "root", "components": c}),
            (
                "updateDataModel",
                {"path": "/", "value": {"data": {"items": [{"value": 42}]}}},
            ),
        )
    ]


def test_only_row_cross_axis_and_explicit_control(compat):
    original = card()
    wire = b"\n".join(json.dumps(x).encode() for x in original)
    for condition, expected in (
        ("intent", ("top", "bottom")),
        ("host_default", ("center", "center")),
    ):
        raw, changes = compat.normalize(wire, row_alignment=condition)
        after = [json.loads(line) for line in raw.splitlines()]
        assert changes == {"row_alignment": 2}
        old = card()
        for i, align in enumerate(expected, 1):
            old[1]["updateComponents"]["components"][i]["styles"]["alignItems"] = align
        assert after == old
    assert compat.normalize(wire) == (wire, {})


def test_binding_uses_property_or_index_matching_the_data(compat):
    original = card()
    wire = b"\n".join(json.dumps(x).encode() for x in original)
    raw, changes = compat.normalize(wire, dot_bindings=True)
    assert changes == {"dot_binding": 1}
    original[1]["updateComponents"]["components"][3]["content"] = (
        "{{ 'Count ' + $__dataModel.data.items[0].value + ' units' }}"
    )
    assert [json.loads(line) for line in raw.splitlines()] == original
    assert compat.dot_reference("/data/0", {"data": {"0": "key"}}) is None
    assert (
        compat.dot_reference("/data/00", {"data": ["not the canonical index"]}) is None
    )
    assert (
        compat.dot_reference("/data/a~1b", {"data": {"a/b": "unrepresentable"}}) is None
    )
    assert compat.dot_reference("/data/missing", {"data": {}}) is None


def test_preserves_unknown_and_non_concat_expressions(compat):
    model = {"data": {"value": 42}}
    for value in (
        "{{ ${/data/value} }}",
        "{{ ${/data/value} + 1 }}",
        "{{ ${/data/value} + ${/data/value} }}",
        "{{ 'header' + ${/data/missing} }}",
        "{{ $__dataModel.data.value + ' items' }}",
    ):
        assert compat.dot_expression(value, model) == value


def test_joined_paths_only_convert_separated_text_samples_when_enabled(compat):
    model = {"data": {"first": "周四", "rows": [{"second": "多云"}], "true": "真"}}
    value = "{{ ${/data/first} + ' · ' + ${/data/rows/0/second} }}"
    assert compat.dot_expression(value, model) == value
    assert compat.dot_expression(value, model, allow_joined_paths=True) == (
        "{{ $__dataModel.data.first + ' · ' + $__dataModel.data.rows[0].second }}"
    )
    for unsupported in (
        "{{ ${/data/first} + ${/data/rows/0/second} }}",
        "{{ ${/data/first} + '' + ${/data/rows/0/second} }}",
        "{{ ${/data/first} + ' · ' + ${/data/rows/1/second} }}",
        "{{ ${/data/first} - ${/data/rows/0/second} }}",
        "{{ ${/data/first} + ' {x} ' + ${/data/rows/0/second} }}",
        "{{ ${/data/true} + ' · ' + ${/data/rows/0/second} }}",
        '{{ ${/data/first} + "it\'s " + ${/data/rows/0/second} }}',
    ):
        assert (
            compat.dot_expression(unsupported, model, allow_joined_paths=True)
            == unsupported
        )
    model["data"]["first"] = 4
    assert compat.dot_expression(value, model, allow_joined_paths=True) == value
