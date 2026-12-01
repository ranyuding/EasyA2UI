"""Reallocate width and height without changing a native card's tree or typography."""

import copy
import math

from .dev_fixed_tree_fit import container_frontier
from .dev_width_search import Box, frontier


def with_spacing(messages, *, padding_cap=None, gap_cap=None):
    proposed = copy.deepcopy(messages)
    for node in proposed[1]["updateComponents"]["components"]:
        if node["component"] not in ("Column", "Row"):
            continue
        if padding_cap is not None and "padding" in node["styles"]:
            node["styles"]["padding"] = min(node["styles"]["padding"], padding_cap)
        if gap_cap is not None and "itemMargin" in node:
            node["itemMargin"] = min(node["itemMargin"], gap_cap)
    return proposed


def candidates(messages, native, oracle):
    """Yield feasible witness layouts using integer viewport widths for text leaves."""
    graph = messages[1]["updateComponents"]
    nodes = {node["id"]: node for node in graph["components"]}
    root = graph.get("root", "root")
    data = messages[2]["updateDataModel"]["value"]
    viewport = nodes[root]["styles"]
    canvas_w, canvas_h = viewport["width"], viewport["height"]
    texts = {
        node["id"]: native.render_text(node, data)
        for node in nodes.values()
        if node["component"] in ("Text", "Button")
    }

    def measure(key, width):
        node = nodes[key]
        style = node["styles"]
        p = 2 * style.get("padding", 0)
        button = node["component"] == "Button"
        text = texts[key]
        metric = oracle.text(
            text,
            width - p - (12 if button else 0),
            style["fontSize"],
            bold=style.get("fontWeight", 400) >= 600,
            max_lines=1 if button else max(1, len(text) + 1),
            line_height=style.get("lineHeight", 1.35),
        )
        height = metric.height + p
        if button:
            height = max(style["height"], height + 6, 30)
        return height, metric.lines

    def leaf_options(key):
        for width in range(5, math.floor(canvas_w) + 1):
            try:
                height, _ = measure(key, width)
            except ValueError:
                continue
            if height <= canvas_h:
                yield Box(width, height, "text", key)

    def visit(key):
        node = nodes[key]
        p = 2 * node["styles"].get("padding", 0)
        if key in texts:
            return frontier(leaf_options(key))
        kind = node["component"].lower()
        children = [visit(child) for child in node["children"]]
        inner = container_frontier(
            kind,
            children,
            canvas_w - p,
            canvas_h - p,
            item_gap=node.get("itemMargin", 0),
        )
        return tuple(
            Box(b.width + p, b.height + p, kind, children=b.children) for b in inner
        )

    def place(key, box, width, styled):
        node = styled[key]
        s = node["styles"]
        if key in texts:
            height, lines = measure(key, width)
            if node["component"] == "Text":
                s["maxLines"] = max(s["maxLines"], lines)
        else:
            p = 2 * s.get("padding", 0)
            gap = node.get("itemMargin", 0) * (len(box.children) - 1)
            if box.kind == "row":
                remaining = width - p - gap - sum(b.width for b in box.children)
                share = math.floor(remaining / len(box.children))
                child_widths = [b.width + share for b in box.children]
                child_widths[-1] += remaining - share * len(box.children)
            else:
                child_widths = [width - p] * len(box.children)
            heights = [
                place(child, b, w, styled)
                for child, b, w in zip(
                    node["children"], box.children, child_widths, strict=True
                )
            ]
            height = (max(heights) if box.kind == "row" else sum(heights) + gap) + p
        if key != root:
            s.update(width=width, height=height)
        return height

    for witness in sorted(visit(root), key=lambda w: (w.height, -w.width)):
        candidate = copy.deepcopy(messages)
        styled = {
            node["id"]: node for node in candidate[1]["updateComponents"]["components"]
        }
        try:
            used = place(root, witness, canvas_w, styled)
        except ValueError:
            continue
        if used <= canvas_h:
            yield candidate


def verify_reflow(baseline, candidate, native):
    if native.material(baseline) != native.material(candidate):
        raise ValueError("Native fixed-type reflow changed protected material")
    for original, edited in zip(
        baseline[1]["updateComponents"]["components"],
        candidate[1]["updateComponents"]["components"],
        strict=True,
    ):
        if original.get("itemMargin") != edited.get("itemMargin"):
            raise ValueError("Candidate changed its registered gap")
        if (
            original["component"] == "Button"
            and original["styles"]["maxLines"] != edited["styles"]["maxLines"]
        ):
            raise ValueError("Candidate changed the button label line limit")
