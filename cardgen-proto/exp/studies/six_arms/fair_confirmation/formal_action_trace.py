"""Verify one acknowledged action on one registered confirmation capture.

The independent requirements fix the complete handler and expected destination.
The separate dispatch receipt identifies the tapped control and records its
foreground observations in device-clock order. The custodian authenticates this
receipt. A pass verifies only the registered bundle/marker transition; an
explicit rejection describes this host and this invocation.
"""

from .. import native_text_audit as native
from ..native_repeated_facts import overlaps, positive_opacity
from ..selected_bindings import _tree
from ..t06_preflight import canonical, object_fields, sha256
from .formal_binding_update import _asset, _read
from .formal_endpoint import _is_label as _label
from .formal_endpoint import _registered_action_routes

SCHEMA = "six-arm-confirmation-action-result-v1"
TRACE_SCHEMA = "six-arm-confirmation-action-dispatch-v1"
KIND = "native_action_trace"
SUBJECT = ("case_id", "source_sha256", "artifact_sha256")
REJECTIONS = {"unregistered_handler", "dispatch_rejected"}


def _time(value):
    if type(value) is not int or value < 0:
        raise ValueError("Device observation needs a nonnegative integer time")
    return value


def _observed(row, destination):
    object_fields(row, {"at_ms", "bundle", "marker"}, "foreground observation")
    _time(row["at_ms"])
    if not _label(row["bundle"]):
        raise ValueError("No observed foreground bundle")
    in_bundle = row["bundle"] == destination["bundle"]
    marker = destination["marker"]
    if not in_bundle or marker is None:
        if row["marker"] is not None:
            raise ValueError("Marker is outside the registered destination")
        return in_bundle
    seen = object_fields(
        row["marker"], {"id", "visible"}, "destination marker observation"
    )
    if seen["id"] != marker or type(seen["visible"]) is not bool:
        raise ValueError(
            "Expected an explicit observation of the registered destination marker"
        )
    return seen["visible"]


def _source_control(wire, ident, handler, negative):
    target = None
    alternatives = set()
    expected = canonical(handler)
    pending = [_tree(wire)]
    while pending:
        branch = pending.pop()
        pending.extend(branch["children"])
        node = branch["component"]
        actions = node.get("onClick", [])
        if not isinstance(actions, list):
            raise TypeError("Unsupported action carrier in frozen wire")
        if any(canonical(action) == expected for action in actions):
            alternatives.add(node["id"])
        if node["id"] == ident and canonical(actions) == canonical([handler]):
            target = node["component"]
    if target is None:
        raise ValueError(
            "Tapped control does not emit the exact complete required handler"
        )
    if negative and alternatives != {ident}:
        raise ValueError("A rejection of this tap does not rule out another entry")
    return target


def _mounted(row, root, ident, handler, negative):
    path = root / row["receipt_ref"]
    receipt = _read(native.checked(path, row["receipt_sha256"]))
    wire = native.checked(
        path.with_name("received-input.jsonl"), row["artifact_sha256"]
    )
    tree = _read(
        native.checked(path.with_name("native-layout.json"), row["tree_sha256"])
    )
    native.checked(root / row["screenshot_ref"], row["screenshot_sha256"])
    if (
        receipt["terminal"]["runId"] != receipt["run_id"]
        or not _label(receipt["run_id"])
        or receipt["input_return_sha256"] != row["artifact_sha256"]
    ):
        raise ValueError("Action does not belong to the captured run")
    kind = _source_control(wire, ident, handler, negative)
    window = receipt["foreground"]["windowId"]
    anchors = [
        n["attributes"]
        for n in native.nodes(tree)
        if n.get("attributes", {}).get("id") == "a2ui_capture_root"
    ]
    if len(anchors) != 1 or not window or anchors[0].get("hostWindowId") != window:
        raise ValueError("Action frame is not anchored in the captured window")
    crop = receipt["terminal"]["cropPx"]
    x, y, width, height = (crop[k] for k in ("left", "top", "width", "height"))
    rect = (x, y, x + width, y + height)
    hits = native.control_index(tree, rect).get(ident, [])
    if len(hits) != 1:
        raise ValueError("Native action control is missing or ambiguous")
    node = hits[0]
    bounds = native.box(node.get("bounds"))
    if (
        node.get("type") != kind
        or not positive_opacity(node)
        or any(node.get(flag) != "true" for flag in ("visible", "enabled", "clickable"))
        or bounds is None
        or not overlaps(bounds, rect)
    ):
        raise ValueError(
            "Action control is not visibly operable in the original native capture"
        )
    return receipt


def _verify(record, raw, reviews, captures, load, route):
    if (
        record["dimension"] != "actions"
        or record["evidence"]["kind"] != KIND
        or not _label(record["item"])
        or record["status"] not in {"pass", "fail"}
        or len(record["targets"]) != 1
        or record["scope_evidence"] is not None
        or captures is None
        or sha256(raw) != record["evidence"]["sha256"]
    ):
        raise ValueError("Action review requires one pinned native capture")
    _registered_action_routes({record["item"]: route}, [record["item"]])
    handler, destination = route["handler"], route["destination"]
    root, manifest_sha, rows = captures
    target = object_fields(record["targets"][0], {"arm", "checkpoint"}, "action target")
    if target["checkpoint"] not in {"first", "final"}:
        raise ValueError("Invalid action checkpoint")
    row = rows.get((record["case_id"], target["arm"], target["checkpoint"]))
    if (
        not row
        or row["status"] != "verified_capture"
        or any(row[k] != record[k] for k in SUBJECT)
        or any(row[k] != v for k, v in target.items())
    ):
        raise ValueError("Action review differs from the verified capture subject")
    expected = {
        **{k: reviews[k] for k in ("plan_sha256", "run_sha256", "requirements_sha256")},
        **{k: record[k] for k in (*SUBJECT, "item")},
        **target,
        "capture_manifest_sha256": manifest_sha,
        "capture_receipt_sha256": row["receipt_sha256"],
    }
    proof = object_fields(
        _read(raw),
        {*expected, "schema", "control_id", "trace"},
        "action result envelope",
    )
    ident = proof["control_id"]
    if (
        proof["schema"] != SCHEMA
        or any(proof[k] != v for k, v in expected.items())
        or not _label(ident)
    ):
        raise ValueError(
            "Action envelope does not match the independently registered review"
        )
    negative = record["status"] == "fail"
    receipt = _mounted(row, root, ident, handler, negative)

    trace_subject = {
        **expected,
        "schema": TRACE_SCHEMA,
        "control_id": ident,
        "capture_run_id": receipt["run_id"],
        "capture_tree_sha256": row["tree_sha256"],
        "capture_screenshot_sha256": row["screenshot_sha256"],
    }
    trace = object_fields(
        _read(_asset(proof["trace"], load)),
        {*trace_subject, "before", "click", "after", "rejection"},
        "independent native action trace",
    )
    if any(trace[k] != value for k, value in trace_subject.items()):
        raise ValueError(
            "Dispatch trace belongs to a different source, invocation or item"
        )
    before = trace["before"]
    preexisting = _observed(before, destination)
    if before["bundle"] != receipt["host"]["bundle"]:
        raise ValueError("Pre-click observation is outside the captured host")
    click = object_fields(
        trace["click"],
        {"at_ms", "control_id", "handler", "acknowledged"},
        "acknowledged tap",
    )
    click_time = _time(click["at_ms"])
    if (
        click_time <= before["at_ms"]
        or click["acknowledged"] is not True
        or click["control_id"] != ident
        or canonical(click["handler"]) != canonical(handler)
    ):
        raise ValueError("Acknowledged click does not match the registered invocation")
    if not isinstance(trace["after"], list) or not trace["after"]:
        raise ValueError("No post-click foreground observations")
    reached, last = False, click_time
    for observation in trace["after"]:
        hit = _observed(observation, destination)
        if observation["at_ms"] <= last:
            raise ValueError(
                "Post-click foreground observations are not strictly ordered"
            )
        reached = reached or hit
        last = observation["at_ms"]
    rejection = trace["rejection"]
    if not negative:
        if rejection is not None or preexisting or not reached:
            raise ValueError(
                "Action pass requires a newly observed arrival after the tap"
            )
        return
    rejected = object_fields(
        rejection, {"at_ms", "control_id", "handler", "code"}, "specific host rejection"
    )
    if (
        preexisting
        or reached
        or rejected["code"] not in REJECTIONS
        or rejected["control_id"] != ident
        or canonical(rejected["handler"]) != canonical(handler)
        or not click_time <= _time(rejected["at_ms"]) <= last
    ):
        raise ValueError(
            "Action failure requires a matching host rejection with no conflicting arrival"
        )


def verify_action(record, raw, reviews, captures, load, route):
    """Validate an observed result using the independently frozen route for this action ID."""
    try:
        _verify(record, raw, reviews, captures, load, route)
    except (
        OSError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise ValueError("Missing or malformed native action evidence") from exc
