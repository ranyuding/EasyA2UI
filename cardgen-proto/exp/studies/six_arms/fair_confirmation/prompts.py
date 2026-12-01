"""Prompt and content handoff for the six-arm confirmation experiment."""

import json
from copy import deepcopy
from pathlib import Path

from ..demo_height_sensitivity.run import EDITS, replace_heights
from ..harness_v2.program_stages import PRIMARY_ROLES

_HINT = "fontSize=16、lineHeight=1.35、height=23。"
_CORRECTED_HINT = "fontSize=16、lineHeight=1.35、height=24。"
_DECLARATIVE_ALIGNMENT = "alignItems(start/center/end)"
_NATIVE_ALIGNMENT = (
    "原生 Row 的 alignItems 为 top/center/bottom（默认 center），"
    "Column 为 start/center/end（默认 start）"
)
_EMIT_ALIGNMENT = (
    "中间树 Row 的 alignItems 按 start→top、center→center、end→bottom"
    "序列化为原生属性；树中未指定时显式写 top。Column 的 alignItems、"
    "justifyContent 和 textAlign 均沿用原规则。"
)
_THEME_RULE = (
    "颜色字段只在主题及终产物出现：fontColor、backgroundColor、"
    'linearGradient={direction:"RightBottom",colors:[[色值,0],[色值,1]]}。'
    "优先采用用户明确要求且目录允许的色系，其次取目录业务域映射，最后用目录默认项。"
    "root 使用 gradient。标题和内容角色为 {primary_roles} 的文字使用 primary_text，"
    "其余文字与按钮文案使用 secondary_text，按钮底色使用 action_bg。"
    "仅采用目录提供的颜色。"
)
_CATALOG = Path(__file__).resolve().parents[4] / "rules/themes.json"
_STAGE_RULES = {
    "content": (
        "内容合同补充：仅在需求明确指定色系时输出可选字段 theme="
        "blue/purple/warm/dark，并用 theme_evidence 逐字引用用户表达该偏好的文本。"
        "普通业务域只保留 domain 供下游按目录选择默认色系。"
        "动作可额外输出 entity，它必须与一个已选信息条目的 entity 完全相同。"
        "整卡动作或归属不明确时省略 entity。"
    ),
    "structure": (
        "排版只使用已选 content。以 item.entity、item.role 和 action.entity "
        "组织记录、主次与有归属的动作，保留完整文字、引用和所有动作。"
        "无 entity 的动作可放在卡片公共区。"
    ),
    "geometry": "只使用已选 content 与给定树进行几何排版，不能重新选内容或改变树。",
    "theme": (
        "从冻结的 content.theme 读取显式色系。缺省时按 content.domain 的目录映射和"
        "默认项选择，不重新推断用户请求。只着色，保持内容、树和几何。"
    ),
    "emit": "只从 source.candidate_actions 按 id 取得原始 handler，原样使用 source.sample_data。",
}


def load_theme_catalog(path=_CATALOG):
    """Read the same versioned catalog used by the program theme phase."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _shared_theme_rules(model, system, theme_catalog):
    if set(theme_catalog["themes"]) != set(model.PALETTES):
        raise ValueError("Theme catalog and confirmation theme enum differ")
    lines = system.split("\n")
    rule = [
        i
        for i, line in enumerate(lines)
        if line.startswith("颜色字段只在主题及终产物出现：")
    ]
    palette = [i for i, line in enumerate(lines) if line.startswith("色板：")]
    if len(rule) != 1 or len(palette) != 1:
        raise ValueError(
            "Registered theme guidance differs from the confirmation baseline"
        )
    lines[rule[0]] = _THEME_RULE.replace(
        "{primary_roles}", "/".join(sorted(PRIMARY_ROLES))
    )
    lines[palette[0]] = "共同主题目录：" + model._json(
        {
            "selection": theme_catalog["selection"],
            "themes": theme_catalog["themes"],
        }
    )
    return "\n".join(lines)


def stage_source(stage, source):
    """Expose the same business inputs consumed by that program stage."""
    if stage in {"one_shot", "content"}:
        return deepcopy(source)
    if stage in {"structure", "geometry", "theme"}:
        return {"size": source["size"]}
    if stage == "emit":
        return {
            "size": source["size"],
            "sample_data": deepcopy(source["sample_data"]),
            "candidate_actions": [
                {"id": candidate["id"], "handler": deepcopy(candidate["handler"])}
                for candidate in source["candidate_actions"]
                if candidate.get("handler")
            ],
        }
    raise ValueError(f"Unknown confirmation stage: {stage}")


def stage_content(content):
    """Pass only selected business facts, roles, ownership and theme to downstream stages."""
    if content is None:
        return None
    visible = deepcopy(content)
    visible.pop("theme_evidence", None)
    for action in visible["actions"]:
        action.pop("handler", None)
    return visible


def build_messages(
    model,
    stage,
    source,
    content=None,
    tree=None,
    *,
    theme_catalog=None,
    native_alignment=False,
):
    """Keep the registered prompt shape, correct its example, and apply stage visibility."""
    messages = model.build_messages(
        stage, stage_source(stage, source), stage_content(content), tree
    )
    system = messages[0]["content"]
    system = replace_heights(
        system, EDITS if stage in {"geometry", "theme"} else EDITS[:2]
    )
    if system.count(_HINT) != 1:
        raise ValueError(
            "Registered geometry hint differs from the confirmation baseline"
        )
    system = _shared_theme_rules(
        model,
        system.replace(_HINT, _CORRECTED_HINT, 1),
        theme_catalog if theme_catalog is not None else load_theme_catalog(),
    )
    if stage in _STAGE_RULES:
        system += "\n" + _STAGE_RULES[stage]
    if native_alignment and stage in {"one_shot", "emit"}:
        if system.count(_DECLARATIVE_ALIGNMENT) != 1:
            raise ValueError(
                "Registered alignment guidance differs from the confirmation baseline"
            )
        system = system.replace(_DECLARATIVE_ALIGNMENT, _NATIVE_ALIGNMENT, 1)
        if stage == "emit":
            system += "\n" + _EMIT_ALIGNMENT
    if native_alignment and stage in {"geometry", "theme"}:
        system += "\n中间树 Row 使用逻辑 start/center/end，缺省视为 start。"
    return [{**messages[0], "content": system}, messages[1]]


def parse_output(model, stage, raw, source, content=None, tree=None):
    """Validate shared semantic additions while retaining the original stage checks."""
    if stage != "content" or not isinstance(raw, str):
        return model.parse_output(stage, raw, source, content=content, tree=tree)

    plan = model._load(raw)
    if not isinstance(plan, dict):
        return model.parse_output(stage, raw, source)

    baseline = deepcopy(plan)
    baseline.pop("theme", None)
    baseline.pop("theme_evidence", None)
    if isinstance(baseline.get("actions"), list):
        for action in baseline["actions"]:
            if isinstance(action, dict):
                action.pop("entity", None)
    model.parse_output(stage, model._json(baseline), source)

    if "theme" in plan or "theme_evidence" in plan:
        theme, evidence = plan.get("theme"), plan.get("theme_evidence")
        if not isinstance(theme, str) or theme not in model.PALETTES:
            raise model.ProtocolError("theme 必须取共同色系枚举")
        request_text = (source.get(key) for key in ("query", "title", "description"))
        if (
            not isinstance(evidence, str)
            or not evidence.strip()
            or not any(
                isinstance(text, str) and evidence in text for text in request_text
            )
        ):
            raise model.ProtocolError("theme_evidence 必须逐字来自本题用户需求")

    entities = {item["entity"] for item in plan["items"] if "entity" in item}
    for action in plan["actions"]:
        if "entity" in action and (
            not isinstance(action["entity"], str) or action["entity"] not in entities
        ):
            raise model.ProtocolError("动作 entity 必须引用已选信息中存在的实体")
    return plan
