"""Verify a scoped same-mount update against two native control trees.

An update envelope pins one independently collected dispatch receipt, the new
card PNG and its control tree. The original capture supplies the frozen wire,
PNG, tree, host window and run ID. Version 1 supports one pointer with one
fully understood visible text carrier. A leaf or a root update can change only
that scalar. Other initially visible, identified text carriers must stay stable.
An unobserved update is left unscored.
The custodian authenticates the dispatch receipt and its device provenance.
"""

import json
from copy import deepcopy
from io import BytesIO
from pathlib import PureWindowsPath

from dataset.audit_common import unique_object
from PIL import Image, ImageChops

from .. import emit_fidelity, selected_bindings
from .. import native_text_audit as native
from ..formal_binding_value_mutations import _location
from ..harness_v2.program_stages import _sample
from ..native_repeated_facts import positive_opacity
from ..reference_content import surface_data
from ..t06_preflight import SHA, canonical, object_fields, sha256

SCHEMA = "six-arm-confirmation-binding-update-v1"
TRACE_SCHEMA = "six-arm-confirmation-binding-dispatch-v1"
KIND = "native_same_mount_binding_trace"
SUBJECT = ("case_id", "source_sha256", "artifact_sha256")
MOUNT = ("capture_run_id", "surface_id", "controller_id", "mount_generation")


def _read(raw):
    return json.loads(raw, object_pairs_hook=unique_object)


def _asset(ref, load):
    object_fields(ref, {"ref", "sha256"}, "binding evidence asset")
    path, pin = ref["ref"], ref["sha256"]
    if (
        not isinstance(path, str)
        or any(
            not part
            or part in {".", ".."}
            or part.rstrip(" .") != part
            or ":" in part
            or "\\" in part
            or PureWindowsPath(part).is_reserved()
            for part in path.split("/")
        )
        or not isinstance(pin, str)
        or not SHA.fullmatch(pin)
    ):
        raise ValueError("Invalid private binding evidence reference")
    raw = load(ref)
    if sha256(raw) != pin:
        raise ValueError("Binding evidence asset changed")
    return raw


def _frame_controls(tree, rect, window, carriers):
    anchors = [
        n["attributes"]
        for n in native.nodes(tree)
        if n.get("attributes", {}).get("id") == "a2ui_capture_root"
    ]
    if len(anchors) != 1 or anchors[0].get("hostWindowId") != window:
        raise ValueError("Binding frame belongs to a different native window")
    index = native.control_index(tree, rect)
    return {
        ident: result
        for ident, kind in carriers.items()
        if (result := _visible(index.get(ident, []), kind, rect)) is not None
    }


def _visible(hits, kind, rect):
    if len(hits) != 1:
        return None
    node = hits[0]
    bounds = native.box(node.get("bounds"))
    if (
        node.get("type") != kind
        or node.get("visible") != "true"
        or not positive_opacity(node)
        or not bounds
        or not isinstance(node.get("text"), str)
        or max(rect[0], bounds[0]) >= min(rect[2], bounds[2])
        or max(rect[1], bounds[1]) >= min(rect[3], bounds[3])
    ):
        return None
    return node["text"], bounds


def _png(raw, size):
    with Image.open(BytesIO(raw)) as image:
        if image.format != "PNG" or image.size != size:
            raise ValueError("Updated PNG does not match the registered card crop")
        return image.convert("RGB")


def _expected(wire, pointer, ident, update):
    traced = selected_bindings.inspect_selected([pointer], wire)
    graph, data, prefix = surface_data(wire)
    if traced["state"] != "complete" or pointer not in traced["present"] or prefix:
        raise ValueError("Cannot establish the requested binding from the frozen wire")
    carriers = []
    supported = {}
    for node in graph["components"]:
        field = selected_bindings.TEXT_FIELDS.get(node["component"])
        if field:
            supported[node["id"]] = node["component"]
            parts = emit_fidelity.tokens(node[field])
            if ("path", pointer) in parts:
                carriers.append((node, parts))
    if len(carriers) != 1 or carriers[0][0]["id"] != ident:
        raise ValueError("Version 1 requires one exact carrier of the required pointer")
    _sample(data, pointer)  # Validates escaped tokens and canonical array indices.
    if update["surfaceId"] != graph["surfaceId"]:
        raise ValueError("Binding update targets a different surface")
    if update["path"] == "/":
        # The SDK also accepts a whole-model update. Verify that the selected
        # leaf accounts for its entire delta, including unchanged JSON types.
        incoming = update["value"]
        _sample(incoming, pointer)
        parent, index = _location(incoming, pointer)
        updated = parent[index]
        changed = deepcopy(data)
        parent, index = _location(changed, pointer)
        parent[index] = updated
        if canonical(changed) != canonical(incoming):
            raise ValueError("Root update contains other model changes")
    elif update["path"] == pointer:
        updated = update["value"]
    else:
        raise ValueError("Dispatch references a different pointer")
    replacement = _sample({"v": updated}, "/v")
    container, key = _location(data, pointer)
    seed_type, update_type = type(container[key]), type(updated)
    if seed_type is not update_type and not {seed_type, update_type} <= {int, float}:
        raise ValueError(
            "Single-path update must preserve the original JSON scalar type"
        )
    _, parts = carriers[0]
    before, after = [], []
    for kind, token in parts:
        seed = token if kind == "text" else _sample(data, token)
        before.append(seed)
        after.append(replacement if (kind, token) == ("path", pointer) else seed)
    if before == after:
        raise ValueError("The update must change the expected scalar display")
    return graph["surfaceId"], supported, "".join(before), "".join(after)


def _verify(record, raw, reviews, captures, load):
    if (
        record["dimension"] != "bindings"
        or record["evidence"]["kind"] != KIND
        or record["status"] not in {"pass", "fail"}
        or len(record["targets"]) != 1
        or record["scope_evidence"] is not None
        or captures is None
        or record["item"] == "/"
        or sha256(raw) != record["evidence"]["sha256"]
    ):
        raise ValueError(
            "Binding review requires one independently captured checkpoint"
        )
    root, manifest_sha, rows = captures
    target = object_fields(
        record["targets"][0], {"arm", "checkpoint"}, "binding target"
    )
    if target["checkpoint"] not in {"first", "final"}:
        raise ValueError("Invalid binding checkpoint")
    expected = {
        "schema": SCHEMA,
        **{k: reviews[k] for k in ("plan_sha256", "run_sha256")},
        **{k: record[k] for k in SUBJECT},
        **target,
        "pointer": record["item"],
        "capture_manifest_sha256": manifest_sha,
    }
    envelope = object_fields(
        _read(raw),
        {*expected, "control_id", "trace", "after_tree", "after_screenshot"},
        "binding update envelope",
    )
    row = rows.get((record["case_id"], target["arm"], target["checkpoint"]))
    if (
        any(envelope[k] != v for k, v in expected.items())
        or not row
        or row["status"] != "verified_capture"
        or any(row[k] != expected[k] for k in (*SUBJECT, *target))
        or not isinstance(envelope["control_id"], str)
        or not envelope["control_id"].strip()
    ):
        raise ValueError("Binding evidence differs from the reviewed capture subject")
    receipt_path = root / row["receipt_ref"]
    receipt = _read(native.checked(receipt_path, row["receipt_sha256"]))
    before_tree = _read(
        native.checked(receipt_path.with_name("native-layout.json"), row["tree_sha256"])
    )
    before_png = native.checked(root / row["screenshot_ref"], row["screenshot_sha256"])
    wire = native.checked(
        receipt_path.with_name("received-input.jsonl"), record["artifact_sha256"]
    )

    expected_trace = {
        "schema": TRACE_SCHEMA,
        "capture_manifest_sha256": manifest_sha,
        "capture_receipt_sha256": row["receipt_sha256"],
        "before_tree_sha256": row["tree_sha256"],
        "before_screenshot_sha256": row["screenshot_sha256"],
        "after_tree_sha256": envelope["after_tree"]["sha256"],
        "after_screenshot_sha256": envelope["after_screenshot"]["sha256"],
    }
    trace = object_fields(
        _read(_asset(envelope["trace"], load)),
        {*expected_trace, "before", "after", "acknowledged", "update"},
        "independent binding dispatch",
    )
    if (
        any(trace[k] != v for k, v in expected_trace.items())
        or trace["acknowledged"] is not True
    ):
        raise ValueError("No acknowledged dispatch tied to this exact pair of frames")
    first, last = (
        object_fields(trace[key], {*MOUNT, "update_sequence"}, "mount state")
        for key in ("before", "after")
    )
    message = trace["update"]
    if isinstance(message, dict) and "version" in message:
        if message["version"] != "v0.9":
            raise ValueError("Unsupported native update version")
        object_fields(message, {"version", "updateDataModel"}, "single binding update")
    else:
        object_fields(message, {"updateDataModel"}, "single binding update")
    update = object_fields(
        message["updateDataModel"], {"surfaceId", "path", "value"}, "binding update"
    )
    surface, carriers, old, new = _expected(
        wire, record["item"], envelope["control_id"], update
    )
    if (
        any(first[k] != last[k] for k in MOUNT)
        or first["capture_run_id"] != receipt["run_id"]
        or first["surface_id"] != surface
        or not isinstance(first["controller_id"], str)
        or not first["controller_id"].strip()
        or any(
            type(state[k]) is not int or state[k] < 0
            for state in (first, last)
            for k in ("mount_generation", "update_sequence")
        )
        or last["update_sequence"] != first["update_sequence"] + 1
    ):
        raise ValueError(
            "Dispatch must update the one pointer on the original mounted controller"
        )
    terminal, window = receipt["terminal"], receipt["foreground"]["windowId"]
    if terminal["runId"] != first["capture_run_id"] or not window:
        raise ValueError("Missing original native capture identity")
    x, y, w, h = (terminal["cropPx"][k] for k in ("left", "top", "width", "height"))
    rect = (x, y, x + w, y + h)
    after_tree = _read(_asset(envelope["after_tree"], load))
    after_png = _asset(envelope["after_screenshot"], load)
    before_controls = _frame_controls(before_tree, rect, window, carriers)
    after_controls = _frame_controls(after_tree, rect, window, carriers)
    ident = envelope["control_id"]
    if ident not in before_controls or ident not in after_controls:
        raise ValueError(
            "Binding needs the same uniquely visible native carrier in both frames"
        )
    for other, (text, _) in before_controls.items():
        if other != ident and (
            other not in after_controls or after_controls[other][0] != text
        ):
            raise ValueError("An unrelated visible text carrier changed or disappeared")
    origin_text, origin_box = before_controls[ident]
    observed, after_box = after_controls[ident]
    if origin_text != old or (observed == new) != (record["status"] == "pass"):
        raise ValueError(
            "Observed native binding text does not establish the declared result"
        )
    before_image, after_image = (
        _png(image, (w, h)) for image in (before_png, after_png)
    )
    if observed != old:
        difference = ImageChops.difference(before_image, after_image)
        regions = [
            (max(0, left - x), max(0, top - y), min(w, right - x), min(h, bottom - y))
            for left, top, right, bottom in (origin_box, after_box)
        ]
        if not any(difference.crop(region).getbbox() for region in regions):
            raise ValueError(
                "New native text lacks a visible frame change at its carrier"
            )


def verify_update(record, raw, reviews, captures, load):
    """Check a real update of an independently required pointer or raise ValueError."""
    try:
        _verify(record, raw, reviews, captures, load)
    except (
        OSError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise ValueError("Missing or malformed binding update evidence") from exc
