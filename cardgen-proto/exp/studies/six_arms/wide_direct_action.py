"""An opt-in 2×4 layout for the common-renderer experiment, outside UX14.

The source catalog does not give a single wide content region its own button.
This extension exposes the existing L6 vertical arrangement to both selectors.
It runs before fit testing and does not change typography or the old catalog.
"""

if __package__:
    from .harness_v2 import program_stages as stage
else:
    from harness_v2 import program_stages as stage


LAYOUT_ID = "W-title-content-action"


def extend_menu(menu, content):
    """Append the title / one focal value / one action option when applicable."""
    items, actions = content["items"], content["actions"]
    if (
        content["size"] != "2x4"
        or not content["title"].strip()
        or len(items) != 1
        or items[0].get("role") not in stage.PRIMARY_ROLES
        or len(actions) != 1
    ):
        return menu

    # Keeps a same-entity action inside the value's group. A separate action
    # remains at card scope, even when its target's name resembles the value.
    tree = stage.program_route(content)
    if any(option["tree"] == tree for option in menu):
        return menu
    if any(option["id"] == LAYOUT_ID for option in menu):
        raise ValueError(f"Conflicting tree for {LAYOUT_ID}")

    slots = [
        {"component": "SingleLineTitle", "tree": {"kind": "text", "ref": "title"}},
        {"component": "EmphasisText", "tree": {"kind": "text", "ref": items[0]["id"]}},
        {
            "component": "PillButton",
            "tree": {"kind": "button", "ref": actions[0]["id"]},
        },
    ]
    return [
        *menu,
        {
            "id": LAYOUT_ID,
            "description": "宽卡纵排，标题在上，主值在中，末尾一个操作，保留原动作归属",
            "tree": tree,
            "slots": slots,
        },
    ]
