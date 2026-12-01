"""Lossless, controlled-text serialization for the one-shot format ablation."""

import re

from .harness_v2 import model_stages as model

FIELD = r"[A-Za-z][A-Za-z0-9_]*"
HEADER = re.compile(rf"节点 (.+) ({FIELD})")
ASSIGNMENT = re.compile(rf"(?:(样式) )?({FIELD})[ \t]*=[ \t]*(.+)")
EXAMPLE_LABEL = "对应完整终产物示例：\n"

TEXT_RULE = """输出一份纯文字卡片说明，不加代码块、解释或额外段落。以“节点 "id" 组件名”开始每个节点，id 写成 JSON 字符串，节点按原生节点清单顺序列出。
组件属性各自一行“字段名 = 值”，样式属性各自一行“样式 字段名 = 值”。值使用 JSON 字面量。root、children、itemMargin、label、onClick、content 的含义与上面的组件规则一致。Button 的 onClick 数组写入对应的原 handler。Text 的纯动态值写 {"path":"/绝对路径"}；带标签或单位的值在同一个 content 字符串中拼接，例如 "{{ '读数 ' + ${/garden/value} + '℃' }}"。样值已有的标签或单位只显示一次。
末尾一行“样值 = 输入的完整 sample_data 对象”，原样写出数据。程序只包装三个原生消息及固定版本、surfaceId、catalogId 和数据根路径。你决定所有展示内容、选项、排版数值、颜色、组件关系、数据及动作属性。"""


def _require(condition, reason):
    if not condition:
        raise model.ProtocolError(reason)


def _put(target, key, value):
    _require(key not in target, "重复的节点或样式字段")
    target[key] = value


def _native(components, data):
    base = {"surfaceId": model.SURFACE}
    return [
        {"version": "v0.9", "createSurface": {**base, "catalogId": model.CATALOG}},
        {"version": "v0.9", "updateComponents": {**base, "components": components}},
        {"version": "v0.9", "updateDataModel": {**base, "path": "/", "value": data}},
    ]


def compile_text(raw):
    """Transcribe exactly the given node, property and data statements."""
    lines = raw.strip().splitlines()
    _require(bool(lines) and lines[-1].strip().startswith("样值 = "), "缺少末尾样值行")
    data = model._load(lines[-1].strip().removeprefix("样值 = "))
    _require(isinstance(data, dict), "样值须为对象")

    nodes = []
    ids = set()
    for line in lines[:-1]:
        line = line.strip()
        if not line:
            continue
        if header := HEADER.fullmatch(line):
            name, kind = header.groups()
            ident = model._load(name)
            _require(isinstance(ident, str) and bool(ident.strip()), "无效节点 ID")
            _require(ident not in ids, "重复节点 ID")
            ids.add(ident)
            nodes.append({"id": ident, "component": kind})
            continue
        prop = ASSIGNMENT.fullmatch(line)
        _require(prop is not None and nodes, "无法唯一转写的节点属性")
        style, key, value = prop.groups()
        current = nodes[-1]
        if style:
            current = current.setdefault("styles", {})
            _require(isinstance(current, dict), "样式属性与 styles 类型冲突")
        _put(current, key, model._load(value))

    _require(bool(nodes), "没有节点")
    return _native(nodes, data)


def encode_text(messages):
    """Encode only packets that share this ablation's fixed A2UI envelope."""
    nodes = messages[1]["updateComponents"]["components"]
    data = messages[2]["updateDataModel"]["value"]
    _require(messages == _native(nodes, data), "原生固定封装与对照合同不一致")
    lines = []
    for node in nodes:
        kind = node["component"]
        _require(re.fullmatch(FIELD, kind), "无效组件名")
        lines.append(f"节点 {model._json(node['id'])} {kind}")
        for key, value in node.items():
            if key in {"id", "component"}:
                continue
            _require(re.fullmatch(FIELD, key), "无法编码的属性名")
            if key == "styles" and isinstance(value, dict) and value:
                for name, prop in value.items():
                    _require(re.fullmatch(FIELD, name), "无法编码的样式名")
                    lines.append(f"样式 {name} = {model._json(prop)}")
            else:
                lines.append(f"{key} = {model._json(value)}")
    return "\n".join(lines + ["样值 = " + model._json(data)])


def build_messages(stage, source, content=None, tree=None):
    _require(stage == "one_shot", "格式对照只支持一次模型调用")
    messages = model.build_messages(stage, source, content, tree)
    spec = messages[0]["content"]
    native_rule = model.SHARED_RULES.rstrip().split("\n")[-1]
    native_example = model._example_native()
    _require(
        spec.count(native_rule) == spec.count(native_example) == 1,
        "原始提示词形状已变动",
    )
    example = encode_text(
        model.parse_output(stage, native_example, model._EXAMPLE_SOURCE)
    )
    messages[0]["content"] = (
        spec.replace(native_rule, TEXT_RULE, 1)
        .replace(
            EXAMPLE_LABEL + native_example, "同一终产物的文字示例：\n" + example, 1
        )
        .replace(model._TASKS[stage], "一次设计整卡，并输出上述文字说明。", 1)
    )
    return messages


def parse_output(stage, raw, source, content=None, tree=None):
    _require(stage == "one_shot", "格式对照只支持一次模型调用")
    output = "\n".join(model._json(message) for message in compile_text(raw))
    return model.parse_output(stage, output, source, content, tree)
