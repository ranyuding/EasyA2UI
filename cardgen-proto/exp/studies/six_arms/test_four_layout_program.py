from pathlib import Path

import pytest


@pytest.fixture
def program(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import four_layout_program

    return four_layout_program


def test_preserves_passing_default_without_search(program, monkeypatch):
    original = {"root": {"children": []}}
    monkeypatch.setattr(program.menus.stage, "program_route", lambda _: original)

    def unexpected(*_):
        pytest.fail("Generated extra candidates after a passing default")

    monkeypatch.setattr(program, "alternatives", unexpected)
    result = program.search(
        "test", {}, [], lambda tree: ["original"] if tree is original else None
    )
    assert result["tree"] is original
    assert result["native"] == ["original"]
    assert [a["source"] for a in result["attempts"]] == ["original"]


def test_measures_duplicate_trees_once_and_preserves_unknown(program, monkeypatch):
    original = {"root": {"kind": "column"}}
    variant = {"root": {"kind": "row"}}
    named = {"root": {"kind": "text"}}
    monkeypatch.setattr(program.menus.stage, "program_route", lambda _: original)
    monkeypatch.setattr(program, "alternatives", lambda *_: iter([original, variant]))

    def fit(tree):
        if tree == variant:
            raise ValueError("geometry_unknown: missing measurement")
        if tree == original:
            raise ValueError("geometry_unresolved")
        return ["native"]

    options = [{"tree": original}, {"tree": variant}, {"tree": named}]
    result = program.search("test", {}, options, fit)
    assert result["tree"] is named
    assert [a["status"] for a in result["attempts"]] == ["fail", "unknown", "pass"]
    assert not result["unknown"]
    result = program.search("test", {}, options[:-1], fit)
    assert result["native"] is None
    assert result["unknown"]
