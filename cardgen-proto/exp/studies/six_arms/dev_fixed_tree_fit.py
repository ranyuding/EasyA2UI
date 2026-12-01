"""Find feasible dimensions for a supplied tree without changing its structure."""

from functools import cache
from math import ceil

from . import dev_width_search as search
from .packing_projection import dev8_capacity_bounds as bounds


def container_frontier(kind, children, width, height, *, item_gap=bounds.GAP):
    """Fold children in order and keep the non-dominated width/height pairs."""
    partial = (search.Box(0, 0, kind),)
    for choices in children:
        combined = []
        for prefix in partial:
            gap = item_gap if prefix.children else 0
            for child in choices:
                if kind == "row":
                    w, h = (
                        prefix.width + gap + child.width,
                        max(prefix.height, child.height),
                    )
                else:
                    w, h = (
                        max(prefix.width, child.width),
                        prefix.height + gap + child.height,
                    )
                if w <= width and h <= height:
                    combined.append(
                        search.Box(w, h, kind, children=(*prefix.children, child))
                    )
        partial = search.frontier(combined)
        if not partial:
            break
    return partial


def topology(node):
    kind = node["kind"]
    if kind in {"text", "button"}:
        return kind, node["ref"]
    return kind, tuple(map(topology, node["children"]))


def candidates(stage, structures, content, *, protect_values=False):
    """Use common reference typography, spacing and layout bounds."""
    entries, actions = stage._index(content)
    canvas_w, canvas_h = stage._canvas(content["size"])
    width, height = canvas_w - 2 * bounds.PAD, canvas_h - 2 * bounds.PAD

    @cache
    def visit(kind, value):
        if kind in {"text", "button"}:
            node = {"kind": kind, "ref": value}
            if protect_values:
                options = bounds.leaf_boxes(
                    stage,
                    node,
                    entries,
                    width,
                    canvas_h,
                    minimum_width=search.value_width(stage, node, entries),
                )
            else:
                options = bounds.leaf_boxes(stage, node, entries, width, canvas_h)
            return search.frontier(
                search.Box(ceil(w / bounds.Q), h, kind, value)
                for w, h in options
                if h <= height
            )
        return container_frontier(kind, (visit(*c) for c in value), width, height)

    for index, structure in enumerate(structures):
        stage._check_tree(structure, entries, actions)
        shape = topology(structure["root"])
        roots = sorted(visit(*shape), key=lambda box: (box.height, -box.width))
        for spare_width in ("balanced", "left", "right"):
            for root in roots:
                geometry = search._geometry(
                    stage,
                    entries,
                    root,
                    width,
                    canvas_h,
                    spare_width,
                    wrap_root_leaf=False,
                )
                if topology(geometry["root"]) != shape:
                    raise ValueError("Sizing changed the supplied topology")
                yield index, geometry
