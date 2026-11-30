"""Finite, domain-agnostic family of grouped trees for locked semantic content."""

import itertools
import json
from collections import Counter

WIDTHS = (1, 2, 3, "all")
OUTERS = ("stack", "row", "pairs", "triples", "lead_left", "lead_top")


def leaf(kind, ref):
    return {"kind": kind, "ref": ref}


def box(kind, children):
    nodes = [c for c in children if c is not None]
    if len(nodes) <= 1:
        return nodes[0] if nodes else None
    return {"kind": kind, "children": nodes}


def rows(nodes, width):
    if not nodes:
        return None
    k = len(nodes) if width == "all" else width
    return box(
        "column", [box("row", nodes[i : i + k]) for i in range(0, len(nodes), k)]
    )


def entities(content):
    grouped = {}
    for entry in content["items"]:
        if entry["role"] not in ("primary", "support") or not entry["entity"]:
            raise ValueError("Expected strict owner and role")
        grouped.setdefault(
            entry["entity"], {"primary": [], "support": [], "action": []}
        )[entry["role"]].append(entry["id"])
    for a in content["actions"]:
        if not a["entity"]:
            raise ValueError("Missing action owner")
        grouped.setdefault(a["entity"], {"primary": [], "support": [], "action": []})[
            "action"
        ].append(a["id"])
    return grouped


def entity_block(group, fact_policy, actions_at):
    primary = [leaf("text", k) for k in group["primary"]]
    support = [leaf("text", k) for k in group["support"]]
    act = [leaf("button", k) for k in group["action"]]
    kind, p, s = fact_policy
    if kind == "flow":
        facts = rows(primary + support, p)
    elif kind == "bands":
        facts = box("column", [rows(primary, p), rows(support, s)])
    else:
        facts = box("row", [rows(primary, p), rows(support, s)])
    if actions_at == "bottom":
        return box("column", [facts, box("row", act)])
    return box("row", [facts, box("column", act)])


def compose(groups, outer):
    if outer == "stack":
        return box("column", groups)
    if outer == "row":
        return box("row", groups)
    if outer in ("pairs", "triples"):
        return rows(groups, 2 if outer == "pairs" else 3)
    if outer == "lead_left":
        return box("row", [groups[0], box("column", groups[1:])]) if groups else None
    if outer == "lead_top":
        return box("column", [groups[0], box("row", groups[1:])]) if groups else None
    raise ValueError("Unknown entity layout")


def policies():
    fact_modes = [("flow", w, w) for w in WIDTHS]
    fact_modes += list(itertools.product(("bands", "columns"), WIDTHS, WIDTHS))
    return itertools.product(
        fact_modes, ("bottom", "trailing"), OUTERS, ("top", "left")
    )


def encode_tree(tree):
    return json.dumps(
        tree, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("ascii")


def enumerate_trees(content):
    """Use one policy uniformly across entities. Collapse singleton nodes and identical trees."""
    grouped = entities(content)
    choices = {}
    title = leaf("text", "title") if content.get("title") else None
    for fact_policy, action_policy, outer, title_pos in policies():
        groups = [entity_block(g, fact_policy, action_policy) for g in grouped.values()]
        node = box(
            "column" if title_pos == "top" else "row", [title, compose(groups, outer)]
        )
        if node is None:
            raise ValueError("Empty frozen content")
        if "children" not in node:
            node = {"kind": "column", "children": [node]}
        tree = {"root": node}
        key = encode_tree(tree)
        if key not in choices:
            verify_structure(content, tree)
            choices[key] = {
                "tree": tree,
                "policy_count": 0,
                "first_policy": [list(fact_policy), action_policy, outer, title_pos],
            }
        choices[key]["policy_count"] += 1
    return list(choices.values())


def verify_structure(content, tree):
    """Validate the candidate that reaches the renderer, independent of its generating policy."""
    groups = entities(content)
    components = {}
    subtrees = set()

    def visit(node):
        kind = node["kind"]
        if kind in ("row", "column"):
            if set(node) != {"kind", "children"} or not node["children"]:
                raise ValueError("Invalid container or extra style")
            order = tuple(
                itertools.chain.from_iterable(visit(c) for c in node["children"])
            )
        else:
            if kind not in ("text", "button") or set(node) != {"kind", "ref"}:
                raise ValueError("Invalid leaf or extra style")
            ref = node["ref"]
            if ref in components:
                raise ValueError("Repeated content")
            components[ref] = kind
            order = (ref,)
        subtrees.add(frozenset(order))
        return order

    order = visit(tree["root"])
    expected = tuple(["title"] if content.get("title") else []) + tuple(
        x
        for g in groups.values()
        for role in ("primary", "support", "action")
        for x in g[role]
    )
    if order != expected or len(Counter(order)) != len(order):
        raise ValueError("Lost, reordered or duplicated facts")
    actions = {a["id"] for a in content["actions"]}
    if {ref for ref, kind in components.items() if kind == "button"} != actions:
        raise ValueError("Changed action role")
    if any(
        frozenset(g["primary"] + g["support"] + g["action"]) not in subtrees
        for g in groups.values()
    ):
        raise ValueError("Separated records or reassigned action")
