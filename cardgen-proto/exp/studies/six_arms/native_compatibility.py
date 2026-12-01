"""Opt-in v0.9 wire normalization for paired native compatibility checks."""

import json
import re
from collections import Counter

from .emit_fidelity import UNKNOWN, graph, tokens

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
INDEX = re.compile(r"0|[1-9][0-9]*")
ROW_ALIGNMENT = {"start": "top", "end": "bottom"}


def dot_reference(pointer, model):
    """Translate only an unambiguous property/index chain in the fixed model."""
    if (
        not isinstance(pointer, str)
        or not pointer.startswith("/")
        or len(pointer) > 2048
        or re.search(r"~(?![01])", pointer)
    ):
        return None
    reference = "$__dataModel"
    for component in pointer[1:].split("/"):
        key = component.replace("~1", "/").replace("~0", "~")
        if isinstance(model, dict) and key in model and IDENTIFIER.fullmatch(key):
            reference += "." + key
            model = model[key]
        elif isinstance(model, list) and INDEX.fullmatch(key) and int(key) < len(model):
            reference += "[" + key + "]"
            model = model[int(key)]
        else:
            return None
    return reference


def dot_expression(value, model):
    """Convert one dynamically bound value with a literal prefix or suffix."""
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or not value.strip().startswith("{{")
    ):
        return value
    parts = tokens(value)
    if parts is UNKNOWN or sum(k == "path" for k, _ in parts) != 1 or len(parts) < 2:
        return value
    output = []
    for kind, item in parts:
        if kind == "path":
            reference = dot_reference(item, model)
            if reference is None:
                return value
            output.append(reference)
        else:
            if any(c in item for c in ("'", "\\", "${", "{{", "}}")) or any(
                ord(c) < 32 or c in "\u2028\u2029" for c in item
            ):
                return value
            output.append("'" + item + "'")
    result = "{{ " + " + ".join(output) + " }}"
    return result if len(result) <= 2048 else value


def normalize(raw, *, row_alignment=None, dot_bindings=False):
    """Modify only named properties in the new bytes; the study artifacts remain frozen.

    row_alignment='intent' expresses a requested Row start/end with top/bottom.
    row_alignment='host_default' materializes the validated fallback for a control.
    """
    if row_alignment not in (None, "intent", "host_default"):
        raise ValueError("Unrecognized row alignment condition")
    packets = list(map(json.loads, raw.splitlines()))
    create, update, data = (
        packet[key]
        for packet, key in zip(
            packets,
            ("createSurface", "updateComponents", "updateDataModel"),
            strict=True,
        )
    )
    if (
        create["catalogId"] != "ohos.a2ui.extended.catalog.form"
        or data["path"] != "/"
        or not create["surfaceId"] == update["surfaceId"] == data["surfaceId"]
        or any(p["version"] != "v0.9" for p in packets)
    ):
        raise ValueError("Expected the same native v0.9 root data and catalog")
    graph(update)
    changes = Counter()
    for node in update["components"]:
        style = node.get("styles", {})
        alignment = style.get("alignItems")
        if (
            row_alignment
            and node["component"] == "Row"
            and isinstance(alignment, str)
            and alignment in ROW_ALIGNMENT
        ):
            style["alignItems"] = (
                ROW_ALIGNMENT[alignment] if row_alignment == "intent" else "center"
            )
            changes["row_alignment"] += 1
        if dot_bindings and node["component"] == "Text":
            old = node["content"]
            new = dot_expression(old, data["value"])
            if new != old:
                node["content"] = new
                changes["dot_binding"] += 1
    if not changes:
        return raw, {}
    adjusted = (
        b"\n".join(
            json.dumps(
                p, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
            for p in packets
        )
        + b"\n"
    )
    return adjusted, dict(changes)
