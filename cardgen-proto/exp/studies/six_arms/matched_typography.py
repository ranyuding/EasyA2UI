"""A paired geometry-only intervention with prescribed leaf typography."""

import inspect
import json
import textwrap
from types import CodeType, FunctionType

from six_arms.fixed_font_reflow import fonts_by_ref, require

FONT_FIELDS = ("fontSize", "fontWeight", "lineHeight")
INFEASIBLE = {"infeasible": True}


def typography(tree):
    result = {}

    def visit(node):
        if node["kind"] in {"text", "button"}:
            ref = node["ref"]
            require(ref not in result, "Duplicate leaf in typography contract")
            result[ref] = tuple(node["style"][key] for key in FONT_FIELDS)
        for child in node.get("children", []):
            visit(child)

    visit(tree["root"])
    require(bool(result), "The typography contract has no leaves")
    return result


def model_messages(model, size, content, structure, fonts):
    """The supplied user message contains only inputs available to the geometry solver."""
    messages = model.build_messages("geometry", {"size": size}, content, structure)
    request = json.loads(messages[1]["content"].removeprefix("本次输入："))
    request["fixedTypographyByRef"] = {
        ref: dict(zip(FONT_FIELDS, values, strict=True))
        for ref, values in fonts.items()
    }
    messages[1]["content"] = "本次输入：" + model._json(request)
    messages[0]["content"] += (
        "\n固定排印实验：每个文字及按钮的 style 必须逐项使用 fixedTypographyByRef "
        "登记的 fontSize、fontWeight、lineHeight。保持内容、树、ref 和顺序。"
        "只决定框尺寸、保留文字所需行数与间距。根据已给完整文字估算宽高。"
        '若这棵树在完整内容及固定字形下无法放入根容器，单独输出 {"infeasible":true}。'
        "禁止改变字号、字重和行高、删节点、用省略代替内容。"
    )
    return messages


def parse_model(engine, raw, source, content, structure, fonts):
    obj = engine.model._load(raw)
    if type(obj) is dict and set(obj) == {"infeasible"} and obj["infeasible"] is True:
        return None
    tree = engine.model.parse_output("geometry", raw, source, content, structure)
    require(
        typography(tree) == fonts, "The modeled geometry violates prescribed typography"
    )
    return tree


def solve_program(engine, structure, content, fonts):
    """Run the checked-in size solver with supplied size, weight and line-height callbacks."""
    stock = engine.program.program_geometry
    source = textwrap.dedent(inspect.getsource(stock))
    original = "line_height = 1.3"
    require(
        source.count(original) == 1, "The frozen line-height injection point changed"
    )
    local = dict(stock.__globals__)

    def assigned_font(node, entries, compact):
        size, weight, _ = fonts[node["ref"]]
        return size, weight

    def assigned_line_height(node):
        return fonts[node["ref"]][2]

    local.update(_font_style=assigned_font, _assigned_line_height=assigned_line_height)
    compiled = compile(
        source.replace(original, "line_height = _assigned_line_height(node)", 1),
        "<geometry-with-prescribed-typography>",
        "exec",
    )
    functions = [
        code
        for code in compiled.co_consts
        if isinstance(code, CodeType) and code.co_name == stock.__name__
    ]
    require(len(functions) == 1, "Could not locate the prescribed geometry function")
    tree = FunctionType(functions[0], local)(structure, content)
    require(
        typography(tree) == fonts,
        "The computed geometry violates prescribed typography",
    )
    return tree


def finish(engine, structure, geometry, content, source, fonts):
    """Run both geometry outputs through the identical theme, emitter and common exit."""
    tree = geometry
    for phase in ("theme", "emit"):
        tree = engine.model.parse_output(
            phase,
            engine._program_wire(phase, content, tree, source),
            source,
            content,
            tree,
        )
    result = {
        "entry": {"status": "original"},
        "exit": {"status": "not_reached", "rounds": []},
    }
    engine._finish(tree, source, result)
    for key in ("first_native", "final_native"):
        raw = result[key]["text"].encode("utf8")
        require(
            fonts_by_ref(structure, raw) == fonts,
            "The common exit changed prescribed typography",
        )
    return result
