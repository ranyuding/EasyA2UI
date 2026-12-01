"""Common measurement evidence for a fixed-tree, fixed-typography geometry pair."""

import json
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from math import isfinite
from pathlib import Path

from . import prompts

FONT_FIELDS = ("fontSize", "fontWeight", "lineHeight")
_INPUT_PREFIX = "本次输入："
_GRID_PADDING = 10
_GRID_GAP = 4


@dataclass(frozen=True)
class ReferenceOracle:
    measure: Callable
    capacity_error: type[Exception]
    dependency_sha256: dict[str, str]


def load_oracle(program):
    """Load the registered font measurer, without invoking the output scorer."""
    dependencies = {
        name: sha256(Path(path).read_bytes()).hexdigest()
        for name, path in program.measurement_files().items()
    }
    module = program._module("measure", program.MEASURE_FILE)
    return ReferenceOracle(program._measure().text, module.CapacityError, dependencies)


def _wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(value):
    wire = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(wire.encode()).hexdigest()


def _leaves(node):
    if node["kind"] in {"text", "button"}:
        yield node
    else:
        for child in node["children"]:
            yield from _leaves(child)


def _font(values):
    size, weight, line_height = values
    if (
        type(size) not in {int, float}
        or not isfinite(size)
        or size <= 0
        or type(weight) is not int
        or weight not in {400, 500, 700}
        or type(line_height) not in {int, float}
        or not isfinite(line_height)
        or line_height <= 0
    ):
        raise ValueError("Invalid frozen leaf typography")
    return dict(zip(FONT_FIELDS, values, strict=True))


def build_reference(program, oracle, structure, content, typography, *, widths_vp=None):
    """Measure each leaf over the declared finite widths, compressing equal runs.

    Widths denote leaf boxes. The output contains no container grid, placements,
    selected layout or whole-card feasibility verdict.
    """
    content = prompts.stage_content(content)
    entries, actions = program._index(content)
    program._check_tree(structure, entries, actions)
    if structure["root"]["kind"] not in {"row", "column"}:
        raise ValueError("The fixed geometry tree must have a container root")
    card_size = content["size"]
    if not isinstance(card_size, str) or card_size not in program.CANVASES:
        raise ValueError("The reference width profile requires a registered card size")
    width, height = program.CANVASES[card_size]
    grid = list(range(8, width + 1, 2) if widths_vp is None else widths_vp)
    if (
        not grid
        or any(type(value) is not int or not 1 <= value <= width for value in grid)
        or grid != sorted(set(grid))
    ):
        raise ValueError(
            "Reference widths must be strictly increasing integers within the canvas"
        )
    if set(typography) != set(entries):
        raise ValueError(
            "Frozen typography must cover exactly the selected leaf references"
        )

    evidence = {}
    for node in _leaves(structure["root"]):
        ref = node["ref"]
        selected_font = _font(typography[ref])
        font_size, weight, line_height = selected_font.values()
        label = program._leaf_text(node, entries)
        button = node["kind"] == "button"
        inset = 12 if button else 0
        max_lines = 1 if button else max(1, int(height / font_size))
        spans = []
        for width_vp in grid:
            try:
                metric = oracle.measure(
                    label,
                    width_vp - inset,
                    font_size,
                    max_lines=max_lines,
                    bold=weight >= 600,
                    line_height=line_height,
                )
            except oracle.capacity_error:
                result = None
            else:
                leaf_height = max(30, metric.height + 6) if button else metric.height
                result = [metric.lines, leaf_height]
            if not spans or result != spans[-1][1]:
                spans.append([width_vp, result])
        evidence[ref] = {
            "font": selected_font,
            "max_lines_profile": max_lines,
            "measurements": spans,
        }
    return {
        "version": "fixed-tree-width-grid-v1",
        "size": card_size,
        "canvas_vp": [width, height],
        "reference_dependencies_sha256": dict(oracle.dependency_sha256),
        "structure_sha256": _digest(structure),
        "content_sha256": _digest(content),
        "widths_vp": grid,
        "by_ref": evidence,
    }


def lookup(reference, ref, width_vp):
    """Return (lines, minimum leaf height in vp), or None for a measured rejection."""
    if width_vp not in reference["widths_vp"]:
        raise ValueError("Requested width is outside the registered reference grid")
    spans = reference["by_ref"][ref]["measurements"]
    index = bisect_right(spans, width_vp, key=lambda row: row[0]) - 1
    result = spans[index][1]
    return tuple(result) if result is not None else None


def attach_reference(messages, reference, *, constrain_grid=False):
    """Give the model the same measurement table available to the program lookup."""
    system, user = messages
    payload = json.loads(user["content"].removeprefix(_INPUT_PREFIX))
    fonts = {ref: evidence["font"] for ref, evidence in reference["by_ref"].items()}
    if (
        payload.get("source", {}).get("size") != reference["size"]
        or _digest(payload.get("tree")) != reference["structure_sha256"]
        or _digest(payload.get("content")) != reference["content_sha256"]
        or payload.get("fixedTypographyByRef") != fonts
        or "sharedGeometryReference" in payload
    ):
        raise ValueError(
            "Model inputs and reference measurements must share frozen evidence"
        )
    payload["sharedGeometryReference"] = reference
    guidance = (
        "\n共用测量表：每个叶节点的 style.width 必须是 widths_vp 中的一个完整值。"
        "对该 ref，在 measurements 中取起点不大于所选宽度的最后一项，结果是 [行数, 最小框高vp]。"
        "null 表示该宽度无法保留全文。测量只适用于清单登记的宽度，不能插值。"
        "叶节点额外 padding 固定为 0，按钮值已计入预设内边距和最小高度。"
        "节点的 maxLines 与 height 至少达到表中数值。"
        "仍需自行安排容器位置、间距并确认整树放得下。infeasible 仅表示在本实验合同下未提出排法。"
    )
    if constrain_grid:
        guidance += (
            f"\n本对照固定根 padding={_GRID_PADDING}，其余节点 padding=0，容器 itemMargin={_GRID_GAP}。"
            "容器横纵对齐均用 start，非根节点宽度全从共享网格取值。列子节点与父容器内宽等宽；"
            "行子节点宽度加间距恰好填满父容器内宽。其余约束保持不变。"
        )
    return [
        {**system, "content": system["content"] + guidance},
        {**user, "content": _INPUT_PREFIX + _wire(payload)},
    ]


def build_model_messages(model, reference, structure, content, *, theme_catalog=None):
    """Prepare the fixed-grid condition with the corrected confirmation geometry prompt."""
    system, user = prompts.build_messages(
        model,
        "geometry",
        {"size": reference["size"]},
        content,
        structure,
        theme_catalog=theme_catalog,
    )
    payload = json.loads(user["content"].removeprefix(_INPUT_PREFIX))
    payload["fixedTypographyByRef"] = {
        ref: evidence["font"] for ref, evidence in reference["by_ref"].items()
    }
    constraints = (
        "\n逐叶使用 fixedTypographyByRef 的字号、字重和行高。保留树、顺序、引用及全文。"
        '若在规定网格内没有提出排法，输出 {"infeasible":true}。'
    )
    return attach_reference(
        [
            {**system, "content": system["content"] + constraints},
            {**user, "content": _INPUT_PREFIX + _wire(payload)},
        ],
        reference,
        constrain_grid=True,
    )


def check_leaf_envelope(reference, geometry):
    """Flag out-of-profile leaves for either side after ordinary fixed-tree parsing."""
    violations = []
    for node in _leaves(geometry["root"]):
        ref, style = node["ref"], node["style"]
        font = reference["by_ref"][ref]["font"]
        if any(font[key] != style.get(key) for key in FONT_FIELDS):
            violations.append((ref, "changed_typography"))
        if style.get("padding", 0) != 0:
            violations.append((ref, "leaf_padding_outside_profile"))
        try:
            measured = lookup(reference, ref, style["width"])
        except ValueError:
            violations.append((ref, "width_outside_profile"))
        else:
            if measured is None:
                violations.append((ref, "reference_capacity"))
            elif style["maxLines"] < measured[0] or style["height"] < measured[1]:
                violations.append((ref, "reference_leaf_underallocated"))
    return violations


def solve_grid(reference, structure, *, reuse_row_measures=False):
    """Find the minimum height under the normal grid profile using only sealed lookups."""
    if _digest(structure) != reference["structure_sha256"]:
        raise ValueError(
            "Program tree and reference measurements must share frozen evidence"
        )
    canvas_width, canvas_height = reference["canvas_vp"]
    grid = reference["widths_vp"]
    width_set = set(grid)
    nodes = {}

    def index(node, path):
        nodes[path] = node
        for i, child in enumerate(node.get("children", [])):
            index(child, (*path, i))

    index(structure["root"], ())

    def row_options(child, width_limit):
        for child_width in grid:
            if child_width > width_limit:
                break
            fit = minimum(child, child_width)
            if fit is not None:
                yield child_width, fit[0]

    @cache
    def minimum(path, width):
        if path and width not in width_set:
            return None
        node = nodes[path]
        if node["kind"] in {"text", "button"}:
            measured = lookup(reference, node["ref"], width)
            return (measured[1], ()) if measured is not None else None
        children = [(*path, i) for i in range(len(node["children"]))]
        pad = 0 if path else _GRID_PADDING
        inside = width - 2 * pad
        spaces = _GRID_GAP * (len(children) - 1)
        if node["kind"] == "column":
            children_fit = [minimum(child, inside) for child in children]
            if any(fit is None for fit in children_fit):
                return None
            height = sum(fit[0] for fit in children_fit) + spaces + 2 * pad
            return height, (inside,) * len(children)

        budget = inside - spaces
        allocations = {0: (0, ())}
        for child in children:
            if not allocations:
                break
            measurements = (
                tuple(row_options(child, budget - min(allocations)))
                if reuse_row_measures
                else None
            )
            options = {}
            for used, (height, widths) in allocations.items():
                candidates = (
                    measurements
                    if measurements is not None
                    else row_options(child, budget - used)
                )
                for child_width, child_height in candidates:
                    total = used + child_width
                    if total > budget:
                        break
                    combined_height = max(height, child_height)
                    current = options.get(total)
                    if current is None or combined_height < current[0]:
                        options[total] = (combined_height, (*widths, child_width))
            allocations = options
        fit = allocations.get(budget)
        return (fit[0] + 2 * pad, fit[1]) if fit is not None else None

    def materialize(path, width):
        node = nodes[path]
        required, widths = minimum(path, width)
        style = {"width": width, "height": required if path else canvas_height}
        product = {**node, "style": style}
        if node["kind"] in {"text", "button"}:
            ref = node["ref"]
            style.update(reference["by_ref"][ref]["font"])
            style["maxLines"] = lookup(reference, ref, width)[0]
            style["textAlign"] = "start"
            if node["kind"] == "button":
                style.update(textAlign="center", borderRadius=16)
            return product
        style.update(itemMargin=_GRID_GAP, alignItems="start", justifyContent="start")
        if not path:
            style.update(padding=_GRID_PADDING, borderRadius=20, clip=True)
        product["children"] = [
            materialize((*path, i), child_width) for i, child_width in enumerate(widths)
        ]
        return product

    fit = minimum((), canvas_width)
    if fit is None or fit[0] > canvas_height:
        return {
            "status": "unresolved_within_profile",
            "required_height_vp": fit[0] if fit else None,
            "geometry": None,
        }
    return {
        "status": "fit",
        "required_height_vp": fit[0],
        "geometry": {"root": materialize((), canvas_width)},
    }


def check_grid_profile(reference, geometry):
    """Check the same fixed geometry profile for a parsed output from either side."""
    violations = check_leaf_envelope(reference, geometry)
    grid = set(reference["widths_vp"])

    def visit(node, path):
        style = node["style"]
        if node["kind"] in {"text", "button"}:
            return
        if path and style["width"] not in grid:
            violations.append((path, "width_outside_profile"))
        pad = 0 if path else _GRID_PADDING
        if style.get("padding", 0) != pad or style.get("itemMargin") != _GRID_GAP:
            violations.append((path, "container_inset_outside_profile"))
        if any(style.get(key) != "start" for key in ("alignItems", "justifyContent")):
            violations.append((path, "container_alignment_outside_profile"))
        children = node["children"]
        widths = [child["style"]["width"] for child in children]
        heights = [child["style"]["height"] for child in children]
        spaces = _GRID_GAP * (len(children) - 1)
        inside = style["width"] - 2 * pad
        if node["kind"] == "row":
            fits_width = sum(widths) + spaces == inside
            required_height = max(heights) + 2 * pad
        else:
            fits_width = all(width == inside for width in widths)
            required_height = sum(heights) + spaces + 2 * pad
        if not fits_width:
            violations.append((path, "container_width_budget"))
        if required_height > style["height"]:
            violations.append((path, "container_height_budget"))
        for i, child in enumerate(children):
            visit(child, (*path, i))

    root = geometry["root"]
    if [root["style"][key] for key in ("width", "height")] != reference["canvas_vp"]:
        violations.append(((), "canvas_mismatch"))
    visit(root, ())
    return violations


def prepare_pair(
    engine,
    oracle,
    structure,
    content,
    typography,
    *,
    widths_vp=None,
    theme_catalog=None,
):
    """Prepare the frozen pair and execute its offline program arm without sending a request."""
    reference = build_reference(
        engine.program, oracle, structure, content, typography, widths_vp=widths_vp
    )
    messages = build_model_messages(
        engine.model, reference, structure, content, theme_catalog=theme_catalog
    )
    program = solve_grid(reference, structure)
    if program["geometry"] is not None:
        engine.model.parse_output(
            "geometry",
            _wire(program["geometry"]),
            {"size": reference["size"]},
            prompts.stage_content(content),
            structure,
        )
        if check_grid_profile(reference, program["geometry"]):
            raise RuntimeError(
                "The grid solver output does not satisfy its own bounded profile"
            )
    return {"reference": reference, "model_messages": messages, "program": program}


def evaluate_model_response(model, raw, reference, structure, content):
    """Parse a caller-provided geometry reply and apply the same bounded profile check."""
    content = prompts.stage_content(content)
    if (
        _digest(structure) != reference["structure_sha256"]
        or _digest(content) != reference["content_sha256"]
    ):
        raise ValueError("Model response must be evaluated on the same frozen evidence")
    if not isinstance(raw, str):
        raise TypeError("The geometry response must be raw text")
    try:
        obj = model._load(raw)
        if (
            isinstance(obj, dict)
            and obj.keys() == {"infeasible"}
            and obj["infeasible"] is True
        ):
            return {"status": "reported_infeasible", "geometry": None}
        geometry = model.parse_output(
            "geometry", raw, {"size": reference["size"]}, content, structure
        )
    except model.ProtocolError as exc:
        return {"status": "stage_rejected", "geometry": None, "error": str(exc)}

    violations = check_grid_profile(reference, geometry)
    return {
        "status": "profile_rejected" if violations else "fit",
        "geometry": geometry,
        "violations": violations,
    }
