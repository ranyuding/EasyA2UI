import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from six_arms import emit_fidelity
from six_arms.fair_confirmation.acceptance import Requirements, check_stage
from six_arms.harness_v2 import model_stages as model
from six_arms.harness_v2 import trial

ENGINE = SimpleNamespace(
    model=model, trial=trial, native=SimpleNamespace(fidelity=emit_fidelity)
)


@pytest.fixture
def stages():
    return (
        deepcopy(model._EXAMPLE_SOURCE),
        deepcopy(model._EXAMPLE_CONTENT),
        deepcopy(model._EXAMPLE_STRUCTURE),
        deepcopy(model._EXAMPLE_GEOMETRY),
        deepcopy(model._EXAMPLE_THEME),
        list(map(json.loads, model._example_native().splitlines())),
    )


def test_all_stage_boundaries_accept_the_unmodified_common_example(stages):
    source, content, structure, geometry, theme, native = stages
    requirements = Requirements(
        required_bindings=("/garden/value",), required_actions=("a1",)
    )
    for phase, output, prior in (
        ("one_shot", native, None),
        ("content", content, None),
        ("structure", structure, None),
        ("geometry", geometry, structure),
        ("theme", theme, geometry),
        ("emit", native, theme),
    ):
        result = check_stage(
            ENGINE,
            phase,
            output,
            source,
            content=content,
            prior=prior,
            requirements=requirements,
        )
        assert result["status"] == "pass", (phase, result)


def test_rejected_when_structure_drops_a_selected_ref_or_geometry_reorders(stages):
    source, content, structure, geometry, _, _ = stages
    missing = deepcopy(structure)
    missing["root"]["children"].pop(1)
    assert (
        check_stage(ENGINE, "structure", missing, source, content=content)["status"]
        == "fail"
    )
    geometry["root"]["children"].reverse()
    assert (
        check_stage(
            ENGINE, "geometry", geometry, source, content=content, prior=structure
        )["status"]
        == "fail"
    )


def test_only_explicit_group_and_order_requirements_affect_structure(stages):
    source, content, structure, _, _, _ = stages
    content["actions"][0]["entity"] = content["items"][0]["entity"]
    caption, fact, action = structure["root"]["children"]
    result = check_stage(ENGINE, "structure", structure, source, content=content)
    assert result["status"] == "pass"
    assert result["entity_grouping"] == [
        {"refs": ["v", "a1"], "exact_container": False}
    ]
    requirements = Requirements(groups=(("v", "a1"),), order=(("v", "a1"),))
    assert check_stage(
        ENGINE,
        "structure",
        structure,
        source,
        content=content,
        requirements=requirements,
    )["issues"] == ["required_group_missing"]
    structure["root"]["children"] = [
        caption,
        {"kind": "column", "children": [action, fact]},
    ]
    assert check_stage(
        ENGINE,
        "structure",
        structure,
        source,
        content=content,
        requirements=requirements,
    )["issues"] == ["required_order_changed"]
    structure["root"]["children"][1]["children"].reverse()
    result = check_stage(
        ENGINE,
        "structure",
        structure,
        source,
        content=content,
        requirements=requirements,
    )
    assert result["status"] == "pass"
    assert result["entity_grouping"][0]["exact_container"] is True


def test_theme_rejects_geometry_edit_and_emit_rejects_allowed_but_wrong_handler(stages):
    source, content, _, geometry, theme, native = stages
    recolored_and_reflowed = deepcopy(theme)
    recolored_and_reflowed["root"]["children"][0]["style"]["width"] -= 1
    assert (
        check_stage(
            ENGINE,
            "theme",
            recolored_and_reflowed,
            source,
            content=content,
            prior=geometry,
        )["status"]
        == "fail"
    )
    original = source["candidate_actions"][0]["handler"]
    alternative = {"call": original["call"], "args": {"target": "other"}}
    source["candidate_actions"].append(
        {"id": "a2", "label": "另一个入口", "handler": alternative}
    )
    button = native[1]["updateComponents"]["components"][-1]
    button["onClick"] = [alternative]
    assert check_stage(ENGINE, "one_shot", native, source)["status"] == "pass"
    assert (
        "required_action_missing"
        in check_stage(
            ENGINE,
            "one_shot",
            native,
            source,
            requirements=Requirements(required_actions=("a1",)),
        )["issues"]
    )
    assert (
        "emit_actions_changed"
        in check_stage(ENGINE, "emit", native, source, content=content, prior=theme)[
            "issues"
        ]
    )


def test_emit_rejects_dynamic_binding_replaced_with_the_same_initial_literal(stages):
    source, content, _, _, theme, native = stages
    native[1]["updateComponents"]["components"][2]["content"] = "读数 18℃"
    assert check_stage(ENGINE, "one_shot", native, source)["status"] == "pass"
    assert (
        "required_binding_missing"
        in check_stage(
            ENGINE,
            "one_shot",
            native,
            source,
            requirements=Requirements(required_bindings=("/garden/value",)),
        )["issues"]
    )
    assert (
        "emit_bindings_changed"
        in check_stage(ENGINE, "emit", native, source, content=content, prior=theme)[
            "issues"
        ]
    )


def test_parse_callback_and_missing_sample_remain_distinct_from_output_failure(stages):
    source, content, _, _, _, native = stages
    content["extension"] = True

    def extended_parser(stage, raw, source, **kwargs):
        assert stage == "content"
        decoded = json.loads(raw)
        assert decoded.pop("extension") is True
        return model.parse_output(stage, trial.signature(decoded), source, **kwargs)

    assert (
        check_stage(ENGINE, "content", content, source, parse_output=extended_parser)[
            "status"
        ]
        == "pass"
    )

    def defective_parser(*args, **kwargs):
        raise RuntimeError("unexpected internal error")

    with pytest.raises(RuntimeError, match="unexpected internal error"):
        check_stage(ENGINE, "content", content, source, parse_output=defective_parser)
    source["sample_data"] = {}
    report = check_stage(ENGINE, "one_shot", native, source)
    assert report["status"] == "unknown"
    assert report["missing_trusted_sample"] is True
