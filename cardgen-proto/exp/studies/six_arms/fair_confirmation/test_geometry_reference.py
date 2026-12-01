import json
from copy import deepcopy
from itertools import product
from math import ceil
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms import matched_typography
    from six_arms.fair_confirmation import geometry_reference
    from six_arms.harness_v2 import model_stages, program_stages

    return SimpleNamespace(
        helper=geometry_reference,
        model=model_stages,
        program=program_stages,
        matched=matched_typography,
        content=deepcopy(model_stages._EXAMPLE_CONTENT),
        tree=deepcopy(model_stages._EXAMPLE_STRUCTURE),
        fonts=matched_typography.typography(model_stages._EXAMPLE_GEOMETRY),
    )


class FixtureCapacityError(ValueError):
    pass


def _oracle(value, width, size, *, max_lines, bold, line_height):
    glyphs_per_line = (width - 4) // (7 if bold else 6)
    if glyphs_per_line <= 0:
        raise FixtureCapacityError()
    lines = sum(max(1, ceil(len(line) / glyphs_per_line)) for line in value.split("\n"))
    if lines > max_lines:
        raise FixtureCapacityError()
    return SimpleNamespace(lines=lines, height=ceil(lines * size * line_height + 2))


def _table(setup, grid=(8, 20, 28, 42, 64, 130), measure=_oracle):
    oracle = setup.helper.ReferenceOracle(
        measure, FixtureCapacityError, {"fixture": "0" * 64}
    )
    return setup.helper.build_reference(
        setup.program, oracle, setup.tree, setup.content, setup.fonts, widths_vp=grid
    )


def test_grid_values_equal_reference_and_runs_do_not_interpolate(setup):
    calls = []

    def tracked(value, width, size, **kwargs):
        calls.append((value, width, size, kwargs))
        return _oracle(value, width, size, **kwargs)

    reference = _table(setup, measure=tracked)
    expected_display = {"title": "庭院温度", "v": "读数 18℃", "a1": "打开记录"}
    assert len(calls) == len(reference["widths_vp"]) * 3
    for ref, text in expected_display.items():
        size, weight, line_height = setup.fonts[ref]
        inset = 12 if ref == "a1" else 0
        cap = 1 if ref == "a1" else int(150 / size)
        for width in reference["widths_vp"]:
            kwargs = {
                "max_lines": cap,
                "bold": weight >= 600,
                "line_height": line_height,
            }
            assert (text, width - inset, size, kwargs) in calls
            try:
                measured = _oracle(text, width - inset, size, **kwargs)
            except FixtureCapacityError:
                assert setup.helper.lookup(reference, ref, width) is None
                continue
            expected_height = max(30, measured.height + 6) if inset else measured.height
            assert setup.helper.lookup(reference, ref, width) == (
                measured.lines,
                expected_height,
            )
    assert len(reference["by_ref"]["a1"]["measurements"]) < len(reference["widths_vp"])
    for width in (7, 21, 131, 300):
        with pytest.raises(ValueError, match="outside the registered reference grid"):
            setup.helper.lookup(reference, "title", width)


def test_existing_matched_prompt_and_program_can_read_identical_table(setup):
    reference = _table(setup)
    original = setup.matched.model_messages(
        setup.model, "2x2", setup.content, setup.tree, setup.fonts
    )
    augmented = setup.helper.attach_reference(original, reference, constrain_grid=True)
    raw = augmented[1]["content"].removeprefix("本次输入：")
    payload = json.loads(raw)
    assert payload["sharedGeometryReference"] == reference
    assert "sharedGeometryReference" not in original[1]["content"]
    assert "不能插值" in augmented[0]["content"]
    assert "根 padding=10" in augmented[0]["content"]
    assert "庭院温度" not in json.dumps(reference, ensure_ascii=False)
    assert setup.helper.lookup(payload["sharedGeometryReference"], "a1", 42) == (1, 30)

    other_tree = deepcopy(setup.tree)
    other_tree["root"]["children"].reverse()
    mismatched = setup.matched.model_messages(
        setup.model, "2x2", setup.content, other_tree, setup.fonts
    )
    with pytest.raises(ValueError, match="share frozen evidence"):
        setup.helper.attach_reference(mismatched, reference)


def test_confirmation_geometry_prompt_keeps_corrected_example_and_skips_audit_text(
    setup,
):
    setup.content.update(theme="dark", theme_evidence="AUDIT_ONLY")
    reference = _table(setup)
    system, user = setup.helper.build_model_messages(
        setup.model, reference, setup.tree, setup.content
    )
    payload = json.loads(user["content"].removeprefix("本次输入："))
    assert payload["sharedGeometryReference"] == reference
    assert payload["content"]["theme"] == "dark"
    assert "AUDIT_ONLY" not in user["content"]
    assert "fontSize=16、lineHeight=1.35、height=24。" in system["content"]
    assert "fontSize=16、lineHeight=1.35、height=23。" not in system["content"]
    assert '{"infeasible":true}' in system["content"]


@pytest.mark.parametrize(
    "grid", ((), (8, 8), (10, 8), (0, 8), (20.5,), (True,), (151,))
)
def test_reject_undeclared_grid_inputs(setup, grid):
    with pytest.raises(
        ValueError, match="strictly increasing integers within the canvas"
    ):
        _table(setup, grid)


def test_leaf_envelope_treats_both_outputs_the_same(setup):
    reference = _table(setup, (8, 20, 64, 126))
    tree = deepcopy(setup.model._EXAMPLE_GEOMETRY)
    caption, value, button = tree["root"]["children"]
    for node in (caption, value, button):
        style = node["style"]
        style["maxLines"], style["height"] = setup.helper.lookup(
            reference, node["ref"], 126
        )
    assert setup.helper.check_leaf_envelope(reference, tree) == []

    caption["style"]["padding"] = 2
    caption["style"]["height"] -= 1
    value["style"].update(width=125, fontSize=40)
    button["style"]["width"] = 20
    assert setup.helper.check_leaf_envelope(reference, tree) == [
        ("title", "leaf_padding_outside_profile"),
        ("title", "reference_leaf_underallocated"),
        ("v", "changed_typography"),
        ("v", "width_outside_profile"),
        ("a1", "reference_capacity"),
    ]


def test_propagate_reference_operational_failure(setup):
    def broken(*args, **kwargs):
        raise OSError("font unavailable")

    with pytest.raises(OSError, match="font unavailable"):
        _table(setup, measure=broken)


def test_program_exact_grid_fit_and_profile_no_fit(setup):
    def measure(_, width, size, **kwargs):
        assert width in (118, 130)
        return SimpleNamespace(lines=1, height={16: 42, 24: 44, 14: 30}[size])

    reference = _table(setup, (130,), measure)
    solution = setup.helper.solve_grid(reference, setup.tree)
    assert solution["status"] == "fit"
    assert solution["required_height_vp"] == 150
    assert setup.helper.check_grid_profile(reference, solution["geometry"]) == []
    tree = setup.matched.parse_model(
        SimpleNamespace(model=setup.model),
        setup.model._json(solution["geometry"]),
        {"size": "2x2"},
        setup.content,
        setup.tree,
        setup.fonts,
    )
    assert tree == solution["geometry"]

    def one_higher(value, width, size, **kwargs):
        metric = measure(value, width, size, **kwargs)
        metric.height += size == 24
        return metric

    reference = _table(setup, (130,), one_higher)
    assert setup.helper.solve_grid(reference, setup.tree) == {
        "status": "unresolved_within_profile",
        "required_height_vp": 151,
        "geometry": None,
    }
    reference = _table(setup, (126,))
    assert setup.helper.solve_grid(reference, setup.tree) == {
        "status": "unresolved_within_profile",
        "required_height_vp": None,
        "geometry": None,
    }


def test_program_row_selects_exact_budget_and_is_compared_by_the_same_guard(setup):
    setup.tree["root"]["kind"] = "row"
    reference = _table(setup, (20, 30, 40, 42, 50, 52, 60, 62, 70))
    best = []
    for widths in product(reference["widths_vp"], repeat=3):
        if sum(widths) != 122:
            continue
        measured = [
            setup.helper.lookup(reference, ref, width)
            for ref, width in zip(("title", "v", "a1"), widths, strict=True)
        ]
        if all(entry is not None for entry in measured):
            best.append(max(entry[1] for entry in measured) + 20)

    output = setup.helper.solve_grid(reference, setup.tree)
    assert output["status"] == "fit"
    assert output["required_height_vp"] == min(best)
    assert output == setup.helper.solve_grid(reference, setup.tree)
    assert output == setup.helper.solve_grid(
        reference, setup.tree, reuse_row_measures=True
    )
    assert setup.helper.check_grid_profile(reference, output["geometry"]) == []
    alternative = deepcopy(output["geometry"])
    alternative["root"]["style"]["itemMargin"] = 2
    assert setup.helper.check_grid_profile(reference, alternative) == [
        ((), "container_inset_outside_profile"),
    ]
    alternative = deepcopy(output["geometry"])
    alternative["root"]["children"][0]["style"]["width"] -= 1
    assert ((), "container_width_budget") in setup.helper.check_grid_profile(
        reference, alternative
    )

    mismatch = deepcopy(setup.tree)
    mismatch["root"]["children"].reverse()
    with pytest.raises(ValueError, match="share frozen evidence"):
        setup.helper.solve_grid(reference, mismatch)


def test_matched_geometry_pair_runs_offline_from_frozen_input_to_both_arms(setup):
    oracle = setup.helper.ReferenceOracle(
        _oracle, FixtureCapacityError, {"fixture": "0" * 64}
    )
    prepared = setup.helper.prepare_pair(
        setup, oracle, setup.tree, setup.content, setup.fonts, widths_vp=(80, 130)
    )
    assert prepared["program"]["status"] == "fit"
    reference = prepared["reference"]
    system, user = prepared["model_messages"]
    assert "fontSize=16、lineHeight=1.35、height=24。" in system["content"]
    assert (
        json.loads(user["content"].removeprefix("本次输入："))[
            "sharedGeometryReference"
        ]
        == reference
    )

    mock_reply = deepcopy(setup.model._EXAMPLE_GEOMETRY)
    root = mock_reply["root"]
    root["style"].update(padding=10, itemMargin=4)
    for child, height in zip(root["children"], (25, 36, 35), strict=True):
        child["style"].update(width=130, height=height)

    def evaluate(wire):
        return setup.helper.evaluate_model_response(
            setup.model, wire, reference, setup.tree, setup.content
        )

    assert evaluate(setup.model._json(mock_reply)) == {
        "status": "fit",
        "geometry": mock_reply,
        "violations": [],
    }
    assert mock_reply != prepared["program"]["geometry"]
    root["children"][1]["style"]["width"] = 129
    assert evaluate(setup.model._json(mock_reply))["status"] == "profile_rejected"
    assert evaluate('{"infeasible":true}') == {
        "status": "reported_infeasible",
        "geometry": None,
    }
    assert evaluate('{"infeasible":1}')["status"] == "stage_rejected"
    assert evaluate("invalid JSON")["status"] == "stage_rejected"
