"""Guard against classifying labeled or distinct forecasts as an identity failure."""

from copy import deepcopy

import pytest
from six_arms.emit_fidelity import graph
from six_arms.formal_city_identity import anonymous_columns


@pytest.fixture
def columns():
    nodes = [
        {"id": "root", "component": "Column", "children": ["heading", "pair"]},
        {"id": "heading", "component": "Text", "content": "双城天气"},
        {"id": "pair", "component": "Row", "children": ["columnA", "columnB"]},
        {"id": "columnA", "component": "Column", "children": ["a"]},
        {"id": "columnB", "component": "Column", "children": ["b"]},
        {
            "id": "a",
            "component": "Text",
            "content": {"path": "/data/cityA/temperature"},
        },
        {
            "id": "b",
            "component": "Text",
            "content": {"path": "/data/cityB/temperature"},
        },
    ]
    texts = {"heading": "双城天气", "a": "29℃", "b": "29℃"}
    return (
        nodes,
        texts,
        ("/data/cityA/", "/data/cityB/"),
        {"/data/cityA/temperature", "/data/cityB/temperature"},
    )


def test_requires_two_distinct_sources_and_indistinguishable_texts(columns):
    nodes, texts, prefixes, paths = columns
    assert anonymous_columns(graph({"components": nodes}), texts, prefixes, paths)
    assert not anonymous_columns(
        graph({"components": nodes}), {**texts, "b": "30℃"}, prefixes, paths
    )
    assert not anonymous_columns(
        graph({"components": nodes}),
        {**texts, "heading": "甲地｜乙地"},
        prefixes,
        paths,
    )
    wrong = deepcopy(nodes)
    wrong[-1]["content"] = {"path": "/data/cityA/temperature"}
    assert not anonymous_columns(graph({"components": wrong}), texts, prefixes, paths)
    assert not anonymous_columns(
        graph({"components": nodes}), texts, prefixes, {"/data/cityA/temperature"}
    )


def test_additional_label_or_icon_cannot_establish_missing_city_identity(columns):
    nodes, texts, prefixes, paths = columns
    nodes[3]["children"].insert(0, "legend")
    nodes.append({"id": "legend", "component": "Text", "content": "甲"})
    assert not anonymous_columns(
        graph({"components": nodes}), {**texts, "legend": "甲"}, prefixes, paths
    )
