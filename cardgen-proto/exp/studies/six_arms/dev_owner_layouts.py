"""Try intact, contiguous records as columns or adjacent bands on wide cards."""

from itertools import groupby, product

from .portable_layout_menus import leaf_sequence


def container(kind, children):
    return children[0] if len(children) == 1 else {"kind": kind, "children": children}


def candidates(stage, content):
    if content["size"] != "2x4":
        return
    entries, actions = stage._index(content)
    original = stage.program_route(content)
    sequence = leaf_sequence(original["root"])
    if not sequence or sequence[0] != ("text", "title"):
        return
    groups = [
        (owner, list(items))
        for owner, items in groupby(
            sequence[1:], lambda item: entries[item[1]].get("entity")
        )
    ]
    owners = [owner for owner, _ in groups]
    if not 2 <= len(owners) <= 3 or not all(owners) or len(set(owners)) != len(owners):
        return

    choices = []
    for _, members in groups:
        fields = [{"kind": kind, "ref": ref} for kind, ref in members]
        layouts = [container("column", fields)]
        if 1 < len(fields) and all(field["kind"] == "text" for field in fields):
            layouts.append(container("row", fields))
        choices.append(layouts)
    title = {"kind": "text", "ref": "title"}

    for records in product(*choices):
        bodies = [container("row", list(records))]
        for split in range(1, len(records)):
            bands = [
                container("row", list(band))
                for band in (records[:split], records[split:])
            ]
            bodies.append(container("column", bands))
        if len(records) == 3:
            bodies.append(container("column", list(records)))
        for body in bodies:
            root = {"kind": "column", "children": [title, body]}
            tree = {"root": root}
            stage._check_tree(tree, entries, actions)
            if leaf_sequence(root) != sequence:
                raise ValueError(
                    "Owner layout changed the selected references or order"
                )
            yield tree
