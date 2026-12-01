import json
from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms.fair_confirmation import prompts
    from six_arms.harness_v2 import model_stages, program_stages

    return prompts, model_stages, program_stages


def _user_input(messages):
    return json.loads(messages[1]["content"].split("：", 1)[1])


def _example_native(model, system):
    lines = system.split("\n对应完整终产物示例：\n", 1)[1].splitlines()[:3]
    return model.parse_output("one_shot", "\n".join(lines), model._EXAMPLE_SOURCE)


@pytest.mark.parametrize(
    "stage", ("one_shot", "content", "structure", "geometry", "theme", "emit")
)
def test_example_has_corrected_heights_in_every_stage_without_mutating_baseline(
    modules, stage
):
    prompts, model, _ = modules
    content = model._EXAMPLE_CONTENT if stage not in ("one_shot", "content") else None
    tree = model._EXAMPLE_STRUCTURE if stage in ("geometry", "theme", "emit") else None
    original = model.build_messages(stage, model._EXAMPLE_SOURCE, content, tree)
    messages = prompts.build_messages(
        model, stage, model._EXAMPLE_SOURCE, content, tree
    )
    system = messages[0]["content"]
    assert "fontSize=16、lineHeight=1.35、height=24。" in system
    assert "fontSize=16、lineHeight=1.35、height=23。" not in system
    native = _example_native(model, system)
    components = native[1]["updateComponents"]["components"]
    assert {part["id"]: part["styles"]["height"] for part in components} == {
        "root": 150,
        "caption": 24,
        "value": 35,
        "open": 36,
    }
    if stage in ("geometry", "theme"):
        intermediate = json.loads(
            system.split("同一示例在本阶段的输出：", 1)[1].splitlines()[0]
        )
        assert [
            part["style"]["height"] for part in intermediate["root"]["children"]
        ] == [24, 35, 36]
    assert model.build_messages(stage, model._EXAMPLE_SOURCE, content, tree) == original
    assert model._EXAMPLE_GEOMETRY["root"]["children"][0]["style"]["height"] == 23


def test_post_selection_excludes_raw_context_and_preserves_selected_contract(modules):
    prompts, model, _ = modules
    source = deepcopy(model._EXAMPLE_SOURCE)
    source.update(query="保留未选原始标记", request={"marker": "RAW"})
    source["candidate_paths"].append("/extra")
    source["sample_data"]["extra"] = "UNSELECTED"
    source["candidate_actions"][0]["unused"] = "HIDDEN"
    source["candidate_actions"].append({"id": "missing", "handler": None})
    content = deepcopy(model._EXAMPLE_CONTENT)
    content.update(theme="dark", theme_evidence="AUDIT_ONLY")
    content["actions"][0].update(entity="庭院", handler={"call": "openLog", "args": {}})
    tree = model._EXAMPLE_STRUCTURE

    for stage in ("one_shot", "content"):
        assert (
            _user_input(prompts.build_messages(model, stage, source))["source"]
            == source
        )
    for stage in ("structure", "geometry", "theme", "emit"):
        messages = prompts.build_messages(
            model, stage, source, content, tree if stage != "structure" else None
        )
        inputs = _user_input(messages)
        assert inputs["source"] == (
            {"size": "2x2"}
            if stage != "emit"
            else {
                "size": "2x2",
                "sample_data": source["sample_data"],
                "candidate_actions": [
                    {"id": "a1", "handler": source["candidate_actions"][0]["handler"]}
                ],
            }
        )
        assert inputs["content"] == {
            **model._EXAMPLE_CONTENT,
            "theme": "dark",
            "actions": [{"id": "a1", "label": "打开记录", "entity": "庭院"}],
        }
        assert "RAW" not in messages[1]["content"]
        assert "HIDDEN" not in messages[1]["content"]
        assert "AUDIT_ONLY" not in messages[1]["content"]
        assert "UNSELECTED" not in messages[1]["content"] or stage == "emit"
        if stage == "structure":
            assert inputs["required_leaf_refs"] == [
                {"kind": "text", "ref": "title"},
                {"kind": "text", "ref": "v"},
                {"kind": "button", "ref": "a1"},
            ]
        else:
            assert inputs["tree"] == tree
    assert content["theme_evidence"] == "AUDIT_ONLY"
    assert content["actions"][0]["handler"]["call"] == "openLog"


@pytest.mark.parametrize("theme", ("blue", "purple", "warm", "dark"))
def test_program_and_model_share_all_theme_roles_and_values(modules, theme):
    prompts, model, program = modules
    catalog = prompts.load_theme_catalog(program.EASY / "rules/themes.json")
    content = {**model._EXAMPLE_CONTENT, "theme": theme, "theme_evidence": "深色"}
    tree = model._EXAMPLE_GEOMETRY
    messages = prompts.build_messages(
        model, "theme", model._EXAMPLE_SOURCE, content, tree, theme_catalog=catalog
    )
    spec = json.loads(
        messages[0]["content"].split("共同主题目录：", 1)[1].splitlines()[0]
    )
    assert spec == {key: catalog[key] for key in ("themes", "selection")}
    assert "/".join(sorted(program.PRIMARY_ROLES)) in messages[0]["content"]
    result = program.program_theme(tree, content)["root"]
    theme_palette = spec["themes"][theme]["palette"]
    assert result["style"]["linearGradient"] == theme_palette["gradient"]
    assert [node["style"]["fontColor"] for node in result["children"]] == [
        theme_palette["roles"]["primary_text"],
        theme_palette["roles"]["primary_text"],
        theme_palette["roles"]["secondary_text"],
    ]
    assert (
        result["children"][2]["style"]["backgroundColor"]
        == theme_palette["roles"]["action_bg"]
    )


def test_validate_extensions_and_keep_program_consuming_declared_owner(modules):
    prompts, model, program = modules
    source = {**model._EXAMPLE_SOURCE, "query": "用深色显示庭院温度，并打开记录"}
    plan = deepcopy(model._EXAMPLE_CONTENT)
    plan.update(theme="dark", theme_evidence="用深色")
    plan["actions"][0]["entity"] = "庭院"
    raw = model._json(plan)
    assert prompts.parse_output(model, "content", raw, source) == plan
    with pytest.raises(model.ProtocolError, match="越权字段"):
        model.parse_output("content", raw, source)
    result = program.program_route(plan)["root"]["children"]
    assert result[1] == {
        "kind": "column",
        "children": [
            {"kind": "text", "ref": "v"},
            {"kind": "button", "ref": "a1"},
        ],
    }
    assert (
        prompts.parse_output(
            model, "content", model._json(model._EXAMPLE_CONTENT), source
        )
        == model._EXAMPLE_CONTENT
    )


@pytest.mark.parametrize(
    "change, match",
    (
        (
            {"theme": "dark"},
            "theme_evidence",
        ),
        (
            {"theme_evidence": "深色"},
            "theme 必须",
        ),
        (
            {"theme": "green", "theme_evidence": "深色"},
            "theme 必须",
        ),
        (
            {"theme": "dark", "theme_evidence": "伪造"},
            "theme_evidence",
        ),
        (
            {"actions": [{"id": "a1", "label": "打开记录", "entity": "楼顶"}]},
            "动作 entity",
        ),
        (
            {"actions": [{"id": "a1", "label": "打开记录", "entity": []}]},
            "动作 entity",
        ),
        (
            {
                "actions": [
                    {
                        "id": "a1",
                        "label": "打开记录",
                        "entity": "庭院",
                        "handler": {"call": "other"},
                    }
                ]
            },
            "动作载荷",
        ),
        (
            {"actions": [{"id": "a1", "label": "打开记录", "owner_alias": "庭院"}]},
            "越权字段",
        ),
    ),
)
def test_content_extension_failures_preserve_baseline_rejections(
    modules, change, match
):
    prompts, model, _ = modules
    source = {**model._EXAMPLE_SOURCE, "query": "用深色显示庭院温度"}
    plan = {**model._EXAMPLE_CONTENT, **change}
    with pytest.raises(model.ProtocolError, match=match):
        prompts.parse_output(model, "content", model._json(plan), source)


def test_duplicate_json_keys_still_rejected(modules):
    prompts, model, _ = modules
    with pytest.raises(model.ProtocolError, match="重复 JSON 键"):
        prompts.parse_output(
            model, "content", '{"theme":"blue","theme":"dark"}', model._EXAMPLE_SOURCE
        )
