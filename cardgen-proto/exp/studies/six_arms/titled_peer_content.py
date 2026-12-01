"""Opt-in small-card layout candidates with separate title and body regions.

These shapes use the common renderer's row/column grammar. They do not alter
the registered commercial layout catalog or the original program route.
"""

from . import portable_layout_menus as menus


def extend_menu(menu, content):
    """Keep the original menu first, then offer independently owned peer groups."""
    items = content["items"]
    if (
        content["size"] != "2x2"
        or not content["title"].strip()
        or content["actions"]
        or len(items) < 2
        or any(item.get("role") not in menus.stage.PRIMARY_ROLES for item in items)
        or any(not (item.get("entity") or "").strip() for item in items)
    ):
        return menu

    # The original route already groups adjacent values of the same entity.
    # Preserve its order and all its subtrees inside a separate body region.
    base = menus.stage.program_route(content)
    title, *groups = base["root"]["children"]
    if len(groups) < 2:
        return menu

    arrangements = [("S-title-stacked-peers", "同级主体依次纵排", "column")]
    if len(groups) == 2 and all(group["kind"] == "text" for group in groups):
        row = {"kind": "row", "children": groups}
        entries, _ = menus.stage._index(content)
        # Same rough width, gap and safe width as the original small-card menu.
        # The common renderer still tests the complete texts at standard sizes.
        if menus._rough_width(row, entries) <= 130:
            arrangements.append(("S-title-inline-peers", "两个短主体并排", "row"))

    extended = list(menu)
    for layout_id, description, direction in arrangements:
        body = {"kind": direction, "children": groups}
        tree = {"root": {"kind": "column", "children": [title, body]}}
        if any(option["tree"] == tree for option in extended):
            continue
        if any(option["id"] == layout_id for option in extended):
            raise ValueError(f"Conflicting tree for {layout_id}")
        extended.append(
            {
                "id": layout_id,
                "description": "小卡顶部独立标题，正文中" + description,
                "tree": tree,
                "slots": [
                    {"component": "SingleLineTitle", "tree": title},
                    {"component": "Group", "tree": body},
                ],
            }
        )
    return extended
