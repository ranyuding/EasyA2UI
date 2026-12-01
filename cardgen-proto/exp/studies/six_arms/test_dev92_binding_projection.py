import json
from pathlib import Path

import pytest


@pytest.fixture
def projection(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import dev92_binding_projection

    return dev92_binding_projection


def card(data, values):
    components = [
        {
            "id": "root",
            "component": "Column",
            "children": [str(i) for i in range(len(values))],
        }
    ]
    for i, (kind, field, value) in enumerate(values):
        components.append({"id": str(i), "component": kind, field: value})
    return b"\n".join(
        json.dumps({"version": "v0.9", k: {"surfaceId": "s", **v}}).encode()
        for k, v in (
            ("createSurface", {"catalogId": "ohos.a2ui.extended.catalog.form"}),
            ("updateComponents", {"root": "root", "components": components}),
            ("updateDataModel", {"path": "/", "value": data}),
        )
    )


def test_mixed_lookup_and_literal_plus_with_unaffected_controls(projection):
    raw = card(
        {"rows": [{"value": 3}], "other": 3},
        [
            ("Text", "content", "{{ 'a + b ' + ${/rows/0/value} + '!' }}"),
            ("Button", "label", {"path": "/other"}),
            ("Text", "content", "3"),
        ],
    )
    r = projection.inspect(raw)
    assert (r["source_paths"], r["rewritten_paths"], r["rewritten_controls"]) == (
        2,
        1,
        1,
    )
    assert (r["post_update_comparisons"], r["rewritten_control_targeted_updates"]) == (
        6,
        1,
    )
    assert (
        r["reference_set_mismatches"]
        == r["first_frame_value_mismatches"]
        == r["post_update_value_mismatches"]
        == r["wrong_change_pattern"]
        == 0
    )


def test_unconvertible_pointer_and_unsupported_expression(projection):
    raw = card(
        {"m": {"0": "old", "a/b": "v"}},
        [
            ("Text", "content", "{{ ${/m/0} + '!' }}"),
            ("Text", "content", {"path": "/m/a~1b"}),
            ("Text", "content", "{{ upper(${/m/0}) }}"),
        ],
    )
    r = projection.inspect(raw)
    assert r["rewritten_controls"] == 0
    assert r["unresolved_original_controls"] == 1
    assert r["source_paths"] == 2 and r["wrong_change_pattern"] == 0


def test_equal_initial_samples_do_not_hide_wrong_path(projection, monkeypatch):
    raw = card({"rows": [3, 3]}, [("Text", "content", "{{ 'old ' + ${/rows/0} }}")])
    normalize = projection.native_compatibility.normalize

    def faulty(*a, **kwargs):
        wire, c = normalize(*a, **kwargs)
        return wire.replace(b".rows[0]", b".rows[1]"), c

    monkeypatch.setattr(projection.native_compatibility, "normalize", faulty)
    r = projection.inspect(raw)
    assert r["first_frame_value_mismatches"] == 0
    assert (
        r["reference_set_mismatches"]
        == r["wrong_change_pattern"]
        == r["post_update_value_mismatches"]
        == 1
    )


def test_dot_projection_rejects_bad_steps_and_wrong_container(projection):
    for value in (
        "{{ $__dataModel.x[01] }}",
        "{{ $__dataModel.x + }}",
        "{{ $__dataModel.x() }}",
    ):
        with pytest.raises(ValueError):
            projection.dot_tokens(value)
    tokens = projection.dot_tokens("{{ $__dataModel.x[0] }}")
    assert projection.display(tokens, {"x": [True]}) == "true"
    with pytest.raises(TypeError):
        projection.display(tokens, {"x": {"0": True}})
