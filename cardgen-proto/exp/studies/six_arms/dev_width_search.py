"""Try unequal column widths with fixed typography, owners and reading order."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from math import ceil

from . import small_layout_scoped as reading
from .packing_projection import dev8_capacity_bounds as bounds
from .portable_layout_menus import leaf_sequence


@dataclass(frozen=True, slots=True)
class Box:
    width: int
    height: int
    kind: str
    ref: str | None = None
    children: tuple = ()


def frontier(boxes):
    """Retain one witness per width/height improvement, with stable ties."""
    best = {}
    for box in boxes:
        if box.width not in best or box.height < best[box.width].height:
            best[box.width] = box
    retained = []
    for box in sorted(best.values(), key=lambda b: b.width):
        if not retained or box.height < retained[-1].height:
            retained.append(box)
    return tuple(retained)


def join(left, right, width, height):
    for a in left:
        for b in right:
            w, h = max(a.width, b.width), a.height + bounds.GAP + b.height
            if h <= height:
                yield Box(w, h, "column", children=(a, b))
            w, h = a.width + bounds.GAP + b.width, max(a.height, b.height)
            if w <= width:
                yield Box(w, h, "row", children=(a, b))


def ordered_boxes(blocks, width, height):
    """Split only between complete consecutive blocks, preserving their order."""

    @lru_cache(None)
    def visit(first, end):
        if end == first + 1:
            return blocks[first]
        return frontier(
            box
            for split in range(first + 1, end)
            for box in join(visit(first, split), visit(split, end), width, height)
        )

    return visit(0, len(blocks)) if blocks else ()


def _column(parent, children):
    """Put the title above the body, or actions below their owner's facts."""
    return Box(
        max(parent.width, children.width),
        parent.height + bounds.GAP + children.height,
        "column",
        children=(parent, children),
    )


def value_width(stage, node, entries):
    """Return the reference width of the widest complete value or attached unit."""
    if node["kind"] != "text":
        return 0
    field = entries[node["ref"]]
    text = stage._leaf_text(node, entries)
    spans = reading._value_spans(text, field, stage)
    if not spans:
        return 0
    size, weight = stage._font_style(node, entries, False)
    font = stage._measure()._font(size, weight >= 600)
    return 4 + max(font.getlength(text[start:end]) / 4 for start, end in spans)


def candidates(stage, content, *, spare_width="balanced", protect_values=False):
    """Construct standard-font sized trees without model trees or candidate answers.

    Titles occupy their own row. Siblings share a reading order and a named
    record remains a subtree. An action area stays below its own record.
    The search is finite at each leaf because only font-wrap breakpoints matter.
    The caller can move spare width toward either side while retaining each
    child's measured minimum.
    """
    if spare_width not in {"balanced", "left", "right"}:
        raise ValueError("Unknown spare width distribution")
    entries, actions = stage._index(content)
    canvas_w, canvas_h = stage._canvas(content["size"])
    width, height = canvas_w - 2 * bounds.PAD, canvas_h - 2 * bounds.PAD
    original = stage.program_route(content)
    sequence = leaf_sequence(original["root"])
    title = sequence[0][1] == "title"
    groups = [
        (owner, list(group))
        for owner, group in groupby(
            sequence[title:], lambda x: entries[x[1]].get("entity")
        )
    ]
    owners = [owner for owner, _ in groups if owner]
    if len(set(owners)) != len(owners) or not groups:
        return

    leaves = {}
    for kind, ref in sequence:
        node = {"kind": kind, "ref": ref}
        if protect_values:
            options = bounds.leaf_boxes(
                stage,
                node,
                entries,
                width,
                canvas_h,
                minimum_width=value_width(stage, node, entries),
            )
        else:
            options = bounds.leaf_boxes(stage, node, entries, width, canvas_h)
        leaves[ref] = frontier(
            Box(ceil(w / bounds.Q), h, kind, ref) for w, h in options if h <= height
        )
    area = bounds.area_height(
        [
            tuple((n.width * bounds.Q, n.height) for n in options)
            for options in leaves.values()
        ],
        width * bounds.Q,
    )
    if area is None or area > height:
        return

    blocks = []
    for _, group in groups:
        content_rows = [leaves[ref] for kind, ref in group if kind != "button"]
        buttons = [leaves[ref] for kind, ref in group if kind == "button"]
        if [kind for kind, _ in group] != ["text"] * len(content_rows) + [
            "button"
        ] * len(buttons):
            return
        facts = ordered_boxes(content_rows, width, height)
        footer = ordered_boxes(buttons, width, height)
        if (content_rows and not facts) or (buttons and not footer):
            return
        blocks.append(
            frontier(_column(f, b) for f in facts for b in footer)
            if facts and footer
            else facts or footer
        )

    roots = ordered_boxes(blocks, width, height)
    if title:
        # The title is allocated the full inner width independently of the body.
        heading = min(leaves["title"], key=lambda box: (box.height, box.width))
        roots = tuple(_column(heading, body) for body in roots)
    for root in sorted(roots, key=lambda box: (box.height, -box.width)):
        if root.height <= height:
            tree = _geometry(stage, entries, root, width, canvas_h, spare_width)
            stage._check_tree(tree, entries, actions)
            if leaf_sequence(tree["root"]) != sequence:
                raise ValueError("Width search changed references or reading order")
            yield tree


def _geometry(
    stage, entries, root, inner_width, canvas_h, spare_width, *, wrap_root_leaf=True
):
    oracle = stage._measure()

    def place(box, width):
        node = {"kind": box.kind}
        style = node["style"] = {"width": width}
        if box.ref is not None:
            node["ref"] = box.ref
            size, weight = stage._font_style(node, entries, False)
            button = box.kind == "button"
            metric = oracle.text(
                stage._leaf_text(node, entries),
                width - (12 if button else 0),
                size,
                bold=weight >= 600,
                max_lines=1 if button else max(1, int(canvas_h / size)),
                line_height=1.3,
            )
            style.update(
                fontSize=size,
                fontWeight=weight,
                maxLines=metric.lines,
                lineHeight=1.3,
                textAlign="center" if button else "start",
                height=max(30, metric.height + 6) if button else metric.height,
            )
            if button:
                style["borderRadius"] = 16
        else:
            if box.kind == "row":
                widths = row_widths(box.children, width, spare_width)
            else:
                widths = [width] * len(box.children)
            children = node["children"] = [
                place(child, child_width)
                for child, child_width in zip(box.children, widths, strict=True)
            ]
            heights = [child["style"]["height"] for child in children]
            style.update(
                itemMargin=bounds.GAP,
                alignItems="start",
                justifyContent="start",
                height=max(heights)
                if box.kind == "row"
                else sum(heights) + bounds.GAP * (len(children) - 1),
            )
        if style["height"] > box.height:
            raise ValueError("Measured box exceeded the width witness")
        return node

    node = place(root, inner_width)
    if root.ref is not None and wrap_root_leaf:
        node = {
            "kind": "column",
            "children": [node],
            "style": {"itemMargin": bounds.GAP},
        }
    node["style"].update(
        width=inner_width + 2 * bounds.PAD,
        height=canvas_h,
        padding=bounds.PAD,
        borderRadius=20,
        clip=True,
    )
    return {"root": node}


def row_widths(children, width, spare_width):
    widths = [child.width for child in children]
    spare = width - sum(widths) - bounds.GAP * (len(widths) - 1)
    if spare_width == "left":
        widths[0] += spare
    elif spare_width == "right":
        widths[-1] += spare
    else:
        share, remainder = divmod(spare, len(widths))
        widths = [w + share for w in widths]
        for i in range(1, remainder + 1):
            widths[-i] += 1
    return widths
