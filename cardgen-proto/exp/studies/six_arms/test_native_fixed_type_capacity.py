from math import inf
from types import SimpleNamespace

import pytest
from six_arms.native_fixed_type_capacity import (
    height_lower_bound,
    minimum_reference_lines,
)

FONT = SimpleNamespace(getlength=lambda text: len(text) * 4)
ORACLE = SimpleNamespace(_font=lambda size, bold: FONT)


def displayed(node, data):
    return data[node["id"]]


def container(ident, kind, children, *, pad=0, gap=0, width=30):
    return {
        "id": ident,
        "component": kind,
        "children": children,
        "itemMargin": gap,
        "styles": {"padding": pad, "width": width, "height": 150},
    }


def leaf(ident, kind="Text", *, max_lines=1):
    return {
        "id": ident,
        "component": kind,
        "styles": {"fontSize": 10, "maxLines": max_lines, "height": 90},
    }


def frame(nodes, data):
    return [
        {},
        {"updateComponents": {"components": nodes}},
        {"updateDataModel": {"value": data}},
    ]


def test_minimum_lines_counts_explicit_empty_lines_and_width_failure():
    assert minimum_reference_lines("abcde\n\na", FONT, 7) == 4
    assert minimum_reference_lines("a", FONT, 4.5) == inf


def test_cap_scenarios_keep_typography_and_ignore_assigned_height():
    nodes = [
        container("root", "Column", ["row", "c"], pad=3, gap=4),
        container("row", "Row", ["a", "b"], pad=2, gap=5),
        leaf("a"),
        leaf("b", "Button"),
        leaf("c"),
    ]
    messages = frame(nodes, {"a": "ab", "b": "open", "c": "abc"})
    assert height_lower_bound(messages, ORACLE, displayed) == 46
    assert (
        height_lower_bound(messages, ORACLE, displayed, padding_cap=0, gap_cap=0) == 32
    )
    assert height_lower_bound(messages, ORACLE, displayed, gap_cap=2) == 44
    with pytest.raises(ValueError, match="spacing caps"):
        height_lower_bound(messages, ORACLE, displayed, gap_cap=-1)


def test_row_bound_relaxes_width_sharing_without_making_button_wrap():
    root = container("root", "Row", ["a", "b"], width=9)
    nodes = [root, leaf("a"), leaf("b", "Button")]
    assert (
        height_lower_bound(frame(nodes, {"a": "abcd", "b": "abcde"}), ORACLE, displayed)
        == 16
    )
    assert (
        height_lower_bound(
            frame(nodes, {"a": "abcd", "b": "abcdef"}), ORACLE, displayed
        )
        == inf
    )
