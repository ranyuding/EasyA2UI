"""An optimistic height bound for an audited native tree and frozen typography."""

from math import ceil, inf, isfinite


def minimum_reference_lines(text, font, available):
    """Minimize over all code point splits using the reference width allowance."""
    usable = available - 4
    if usable <= 0:
        return inf
    total = 0
    for paragraph in text.split("\n"):
        if font.getlength(paragraph) / 4 <= usable:
            total += 1
            continue
        best = [0] + [inf] * len(paragraph)
        for end in range(1, len(best)):
            best[end] = min(
                (
                    best[start] + 1
                    for start in range(end)
                    if isfinite(best[start])
                    and font.getlength(paragraph[start:end]) / 4 <= usable
                ),
                default=inf,
            )
        total += best[-1]
    return total


def height_lower_bound(
    messages, oracle, render_text, *, padding_cap=None, gap_cap=None
):
    """Give each sibling the full parent width and report the least possible height.

    Use only an already audited Row/Column/Text/Button tree. Keep the authored
    padding and spacing by default. A cap supplies a separate sensitivity scenario
    by clamping each authored value. Ignore assigned child heights and relax width
    sharing in rows, so meeting this bound does not establish a fit.
    """
    for cap in (padding_cap, gap_cap):
        if cap is not None and (not isfinite(cap) or cap < 0):
            raise ValueError("Expected non-negative finite spacing caps")
    graph = messages[1]["updateComponents"]
    data = messages[2]["updateDataModel"]["value"]
    nodes = {n["id"]: n for n in graph["components"]}
    root = graph.get("root", "root")

    def visit(ident, width):
        node = nodes[ident]
        kind = node["component"]
        style = node["styles"]
        pad = style.get("padding", 0)
        if padding_cap is not None:
            pad = min(pad, padding_cap)
        inside = width - 2 * pad
        if inside <= 0:
            return inf
        if kind in ("Text", "Button"):
            size = style["fontSize"]
            font = oracle._font(size, style.get("fontWeight", 400) >= 600)
            lines = minimum_reference_lines(render_text(node, data), font, inside)
            if not isfinite(lines) or (kind == "Button" and lines > style["maxLines"]):
                return inf
            line_height = style.get("lineHeight", 1.35)
            return ceil(size * line_height * lines + 2) + 2 * pad
        heights = [visit(child, inside) for child in node["children"]]
        if kind == "Row":
            return max(heights) + 2 * pad
        if kind != "Column":
            raise ValueError("Expected a supported native component")
        gap = node.get("itemMargin", 0)
        if gap_cap is not None:
            gap = min(gap, gap_cap)
        return sum(heights) + gap * (len(heights) - 1) + 2 * pad

    return visit(root, nodes[root]["styles"]["width"])
