"""Optional program-generated candidates for the shared row/column evaluator.

These candidates follow the existing program route and packing grammar. The
selector can see them before any geometry is measured. They are experimental
layout trees and carry no claim of belonging to the commercial UX14 catalog.
"""

import hashlib

from . import portable_layout_menus as menus


def _owns_actions(root, entries, actions):
    """Every explicitly owned button shares a body subtree with its entity."""
    pending = {ref for ref in actions if entries[ref].get("entity")}
    for branch in root["children"][1:]:
        for node in menus.nodes(branch):
            if "children" not in node:
                continue
            refs = [ref for _, ref in menus.leaf_sequence(node)]
            owners = {entries[ref].get("entity") for ref in refs}
            if len(owners) == 1 and any(ref not in actions for ref in refs):
                pending.difference_update(refs)
    return not pending


def extend_menu(menu, content, source):
    """Append unique, titled candidates derived solely from the shared input."""
    size = content["size"]
    if source.get("size") != size:
        raise ValueError("Layout source and content sizes differ")
    if (
        size not in {"2x2", "2x4"}
        or not content["title"].strip()
        or not content["items"]
    ):
        return menu

    base = menus.stage.program_route(content)
    entries, actions = menus.stage._index(content)
    original_order = menus.leaf_sequence(base["root"])
    # In the original experiment small_menu uses the task key only to order
    # tied trees. Sort the geometry-free proposals by canonical bytes below.
    proposals = (
        menus.small_menu(content, base, "")
        if size == "2x2"
        else menus.wide_menu(content, base)
    )
    unique = {menus.canonical(tree): tree for tree in proposals}
    existing = {menus.canonical(item["tree"]) for item in menu}
    identifiers = {item["id"] for item in menu}
    extended = list(menu)
    for key in sorted(unique.keys() - existing):
        tree = unique[key]
        root = tree["root"]
        if root["kind"] != "column" or root["children"][0] != {
            "kind": "text",
            "ref": "title",
        }:
            continue
        menus.stage._check_tree(tree, entries, actions)
        if menus.leaf_sequence(root) != original_order:
            raise ValueError("Program packing changed the reading order")
        if not _owns_actions(root, entries, actions):
            continue
        candidate_id = "titled-program-" + hashlib.sha256(key).hexdigest()[:16]
        if candidate_id in identifiers:
            raise ValueError("Conflicting catalog candidate ID")
        identifiers.add(candidate_id)
        extended.append(
            {
                "id": candidate_id,
                "description": "独立顶栏，下方按所示行列展示原有正文和操作",
                "tree": tree,
            }
        )
    return extended
