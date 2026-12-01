"""Capture the original native bytes from a sealed confirmation run."""

import importlib
import re
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from subprocess import SubprocessError
from types import SimpleNamespace

from PIL import Image, ImageChops

from .. import native_text_audit
from ..content_choice import transport
from ..portable_layout_engine import LayoutEngine
from ..t06_preflight import separate, sha256, verified_json
from . import formal_endpoint, formal_prepare, runner
from .formal_execute import _canonical, _dir, _read, _write, read_completed

ASSIGNMENT_SCHEMA = "six-arm-confirmation-capture-assignment-v1"
VERIFIED_HOST_SCHEMA = "six-arm-confirmation-capture-assignment-v2"
MANIFEST_SCHEMA = "six-arm-confirmation-captures-v1"
HOST_FIELDS = {"serial", "bundle", "rom", "versions", "window_name"}
BUILD_FIELD = "installed_haps"
LEGACY_CAPTURE = Path(__file__).resolve().parents[2] / "fixed_layout" / "capture.py"


def _host_info(host, *, required_build=False):
    if (
        not isinstance(host, dict)
        or host.keys() not in (HOST_FIELDS, HOST_FIELDS | {BUILD_FIELD})
        or not all(
            isinstance(host[key], str) and host[key]
            for key in HOST_FIELDS - {"versions"}
        )
        or not isinstance(host["versions"], list)
        or not host["versions"]
    ):
        raise ValueError("The same device and host version must be registered")
    if required_build or BUILD_FIELD in host:
        digests = host.get(BUILD_FIELD)
        if (
            not isinstance(digests, dict)
            or not digests
            or not all(
                isinstance(name, str)
                and re.fullmatch(r"[A-Za-z0-9._-]+\.hap", name)
                and isinstance(digest, str)
                and re.fullmatch(r"[a-f0-9]{64}", digest)
                for name, digest in digests.items()
            )
        ):
            raise ValueError("Register the SHA-256 of every installed host HAP")
    return host


def _release(inputs, output, run_root):
    paths = [inputs[name] for name in ("input_root", "history_file", "release_file")]
    separate(*map(_canonical, (output, run_root, *paths)))
    separate(output, Path(__file__).resolve().parents[5])


def _registered(engine, run_root, inputs):
    plan_sha = inputs["plan_sha256"]
    execution, outcomes = read_completed(
        run_root,
        plan_sha,
        run_sha256=inputs["run_sha256"],
    )
    plan = execution["plan"]
    reloaded, sources = formal_prepare.load_registered_queue(
        engine,
        inputs["input_root"],
        inputs["history_file"],
        inputs["release_file"],
        release_sha256=inputs["release_sha256"],
        plan_sha256=plan_sha,
        rehearsal=plan["purpose"] == "rehearsal",
    )
    if reloaded != plan:
        raise ValueError("Capture source plan differs from the completed run")
    _, rows, digests = formal_endpoint._assignments(plan, outcomes)
    slots, wires = [], {}
    for case, arm in plan["queue"]:
        value = rows[case, arm]
        source = sources[case]
        if runner.digest(source) != value["source_sha256"]:
            raise ValueError("Capture source differs from the registered seat")
        size = list(engine.program._canvas(source["size"]))
        for point in formal_endpoint.CHECKPOINTS:
            artifact = digests[case, arm, point]
            capture_id = f"{len(slots) + 1:06d}"
            slots.append(
                {
                    "capture_id": capture_id,
                    "case_id": case,
                    "arm": arm,
                    "checkpoint": point,
                    "size": size,
                    "source_sha256": value["source_sha256"],
                    "artifact_sha256": artifact,
                }
            )
            if artifact is not None:
                wire = value[point + "_native"]
                if isinstance(wire, list):
                    wire = LayoutEngine._native_wire(wire, "\r\n")
                else:
                    wire = wire.encode("utf8")
                wires[capture_id] = wire
    return plan["purpose"], slots, wires, sources


def _assignment(purpose, slots, inputs, host):
    host = _host_info(host, required_build=purpose == "confirmation")
    return {
        "schema": VERIFIED_HOST_SCHEMA if BUILD_FIELD in host else ASSIGNMENT_SCHEMA,
        "purpose": purpose,
        "plan_sha256": inputs["plan_sha256"],
        "run_sha256": inputs["run_sha256"],
        "capture_helper_sha256": sha256(LEGACY_CAPTURE.read_bytes()),
        "host": host,
        "slots": slots,
    }


def prepare_capture(engine, run_root, output, *, host, **inputs):
    """Register first/final slots without touching a device or reading review data."""
    output = _canonical(output)
    _release(inputs, output, run_root)
    purpose, slots, wires, _ = _registered(engine, run_root, inputs)
    assignment = _assignment(purpose, slots, inputs, host)
    output.mkdir(parents=True, exist_ok=False)
    artifacts = _dir(output / "inputs")
    for ident, wire in wires.items():
        transport.export(artifacts / (ident + ".jsonl"), wire)
    _write(output / "assignment.json", assignment)
    return {
        "assignment_sha256": sha256((output / "assignment.json").read_bytes()),
        "slots": len(slots),
        "artifacts": len(wires),
    }


def _open_device(serial, hdc, bundle, window_name):
    if (
        not isinstance(serial, str)
        or not re.fullmatch(r"[A-Za-z0-9:._-]+", serial)
        or not isinstance(bundle, str)
        or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", bundle)
    ):
        raise ValueError("A valid explicitly selected serial and bundle are required")
    # Historical capture.py uses sibling bare imports when run as a script.
    sys.path.insert(0, str(LEGACY_CAPTURE.parent))
    try:
        helper = importlib.import_module("capture")
    finally:
        sys.path.pop(0)
    if Path(helper.__file__).resolve() != LEGACY_CAPTURE.resolve():
        raise ValueError("Unexpected native capture helper")
    args = SimpleNamespace(
        hdc=hdc, serial=serial, bundle=bundle, window_name=window_name
    )
    return helper.Device(args), helper


def fingerprint_host(serial, hdc, bundle, window_name):
    device, _ = _open_device(serial, hdc, bundle, window_name)
    return _host_info(device.info(installed_haps=True), required_build=True)


def _device(assignment, serial, hdc):
    host = assignment["host"]
    if serial != host["serial"]:
        raise ValueError("Official capture requires the explicitly registered serial")
    device, helper = _open_device(serial, hdc, host["bundle"], host["window_name"])
    if (
        device.genui_src is None
        or not (device.genui_src / "genui_device" / "native_audit.py").is_file()
    ):
        raise ValueError("The registered capture needs the local native layout reader")
    lock = _dir(
        _canonical(
            Path(tempfile.gettempdir())
            / ("fixed-layout-device-" + sha256(serial.encode()))
        )
    )
    _canonical(lock / "writer.lock")
    return device, helper.capture, helper.single_writer(lock)


def _observe_host(device, registered):
    return (
        device.info(installed_haps=True) if BUILD_FIELD in registered else device.info()
    )


def _photos(folder, slot, proof, host):
    if any(proof.get(key) != value for key, value in slot.items()):
        raise ValueError("Capture receipt does not match its assigned checkpoint")
    terminal, focus = proof["terminal"], proof["foreground"]
    if (
        proof.get("host") != host
        or (BUILD_FIELD in host and proof.get("host_after") != host)
        or proof.get("status") != "captured"
        or proof["input_return_sha256"] != slot["artifact_sha256"]
        or terminal["runId"] != proof["run_id"]
        or terminal["state"] not in {"READY", "READY_WITH_WARNINGS"}
        or [terminal["widthVp"], terminal["heightVp"]] != slot["size"]
        or focus["window"].split()[0] != host["window_name"]
        or proof.get("tree_error")
    ):
        raise ValueError("Capture host, foreground, viewport or readback differs")
    files = {
        "screen.jpeg": proof["full_sha256"],
        "card.png": proof["screenshot_sha256"],
        "received-input.jsonl": slot["artifact_sha256"],
        "native-layout.json": proof["tree_sha256"],
    }
    for filename, expected in files.items():
        if sha256(_canonical(folder / filename).read_bytes()) != expected:
            raise ValueError("Capture asset differs from its receipt")
    tree = _read(folder / "native-layout.json")
    if not isinstance(tree, dict):
        raise TypeError("Native tree is unavailable")
    crop = terminal["cropPx"]
    x, y, w, h = (crop[key] for key in ("left", "top", "width", "height"))
    anchors = [
        node.get("attributes", {})
        for node in native_text_audit.nodes(tree)
        if node.get("attributes", {}).get("id") == "a2ui_capture_root"
    ]
    if (
        len(anchors) != 1
        or anchors[0].get("hostWindowId") != focus["windowId"]
        or native_text_audit.box(anchors[0].get("origBounds")) != (x, y, x + w, y + h)
    ):
        raise ValueError("Native tree is not anchored in the recorded frame and window")
    with (
        Image.open(folder / "screen.jpeg") as screen,
        Image.open(folder / "card.png") as image,
    ):
        if (
            min(x, y) < 0
            or min(w, h) < 1
            or x + w > screen.width
            or y + h > screen.height
            or list(screen.size) != list(proof["screen_px"])
            or abs(w / h - slot["size"][0] / slot["size"][1]) > 0.015
            or image.format != "PNG"
            or image.size != (w, h)
            or ImageChops.difference(
                image.convert("RGB"), screen.crop((x, y, x + w, y + h)).convert("RGB")
            ).getbbox()
            is not None
        ):
            raise ValueError("Recorded PNG is not the registered native frame crop")


def _row(output, assignment, slot):
    base = dict(slot)
    if slot["artifact_sha256"] is None:
        return {**base, "status": "missing_artifact"}
    folder = _canonical(output / "frames" / slot["capture_id"])
    receipt = _canonical(folder / "receipt.json")
    proof = _read(receipt)
    row = {
        **base,
        "receipt_ref": receipt.relative_to(output).as_posix(),
        "receipt_sha256": sha256(receipt.read_bytes()),
    }
    if "failure" in proof:
        if any(proof.get(key) != value for key, value in slot.items()):
            raise ValueError("Failure receipt does not match its assigned checkpoint")
        return {**row, "status": "capture_failed"}
    _photos(folder, slot, proof, assignment["host"])
    return {
        **row,
        "status": "verified_capture",
        "screenshot_ref": (folder / "card.png").relative_to(output).as_posix(),
        "screenshot_sha256": proof["screenshot_sha256"],
        "tree_sha256": proof["tree_sha256"],
        "native_text_state": proof["native_text_state"],
    }


def _manifest(output, assignment, digest):
    slots = assignment["slots"]
    if any(slot["capture_id"] != f"{index:06d}" for index, slot in enumerate(slots, 1)):
        raise ValueError("Capture assignment contains an unregistered slot path")
    return {
        "schema": MANIFEST_SCHEMA,
        "purpose": assignment["purpose"],
        "plan_sha256": assignment["plan_sha256"],
        "run_sha256": assignment["run_sha256"],
        "assignment_sha256": digest,
        "rows": [_row(output, assignment, slot) for slot in slots],
    }


def _capture_frame(engine, device, capture, output, slot, source, host):
    ident = slot["capture_id"]
    folder = _dir(_canonical(output / "frames") / ident)
    receipt = _canonical(folder / "receipt.json")
    if receipt.is_file():
        return
    attempt = _canonical(folder / "attempt.json")
    if attempt.exists():
        _write(receipt, {**slot, "failure": "interrupted"})
        return
    if any(folder.iterdir()):
        raise ValueError("Unregistered capture evidence")
    observed = _observe_host(device, host)
    if observed != host:
        raise ValueError("Registered capture host changed")
    _write(attempt, slot)
    artifact = _canonical(output / "inputs" / (ident + ".jsonl"))
    proof = {**slot, "host": observed}
    try:
        capture(device, artifact, slot["size"], folder, proof)
        if BUILD_FIELD in host:
            try:
                proof["host_after"] = _observe_host(device, host)
            except (ValueError, OSError) as exc:
                raise RuntimeError(
                    "Host build cannot be verified after capture"
                ) from exc
            if proof["host_after"] != host:
                raise RuntimeError("Registered host build changed during capture")
        if device.focused() != proof["foreground"]:
            raise ValueError("Device focus changed before receipt")
        proof["tree_sha256"] = sha256(
            _canonical(folder / "native-layout.json").read_bytes()
        )
        _photos(folder, slot, proof, host)
        samples = {
            path: engine.trial.lookup_wrapped(source["sample_data"], path)
            for path in source["candidate_paths"]
        }
        proof["native_text_state"] = native_text_audit.observe(
            folder,
            proof,
            artifact.read_bytes(),
            samples,
        )["state"]
    except (RuntimeError, SubprocessError) as exc:
        _write(receipt, {**slot, "failure": type(exc).__name__})
        raise RuntimeError(
            "Capture host interrupted; unstarted checkpoints remain pending"
        ) from exc
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        _write(receipt, {**slot, "failure": type(exc).__name__})
        return
    _write(receipt, proof)


def capture_registered(
    engine,
    run_root,
    output,
    *,
    assignment_sha256,
    dispatch=False,
    serial=None,
    hdc="hdc",
    device=None,
    capture=None,
    **inputs,
):
    """Use the registered host or an explicitly synthetic capture callback."""
    output = _canonical(output)
    _release(inputs, output, run_root)
    assignment = verified_json(
        _canonical(output / "assignment.json"), assignment_sha256
    )
    purpose, slots, wires, sources = _registered(engine, run_root, inputs)
    if assignment != _assignment(purpose, slots, inputs, assignment["host"]):
        raise ValueError("Capture assignment is not for the pinned run and helper")
    if any(
        _canonical(output / "inputs" / (ident + ".jsonl")).read_bytes() != wire
        for ident, wire in wires.items()
    ):
        raise ValueError("Capture input artifacts changed after registration")
    if purpose == "rehearsal":
        if dispatch or serial is not None or device is None or not callable(capture):
            raise ValueError("Rehearsal requires a local synthetic capture callback")
        device_lock = nullcontext()
    elif dispatch is True and device is None and capture is None:
        device, capture, device_lock = _device(assignment, serial, hdc)
    else:
        raise ValueError("Official capture requires explicit device dispatch")
    _canonical(output / ".seat.lock")
    with device_lock, transport.seat_lock(output):
        if _observe_host(device, assignment["host"]) != assignment["host"]:
            raise ValueError("Registered capture host differs")
        _dir(output / "frames")
        for slot in slots:
            if slot["artifact_sha256"] is not None:
                _capture_frame(
                    engine,
                    device,
                    capture,
                    output,
                    slot,
                    sources[slot["case_id"]],
                    assignment["host"],
                )
        result = _manifest(output, assignment, assignment_sha256)
        _write(output / "captures.json", result)
    return {
        "manifest_sha256": sha256((output / "captures.json").read_bytes()),
        "verified": sum(row["status"] == "verified_capture" for row in result["rows"]),
        "assigned": len(slots),
    }


def read_captures(capture_root, *, manifest_sha256):
    """Reverify the sealed native evidence without accessing the device."""
    output = _canonical(capture_root)
    published = verified_json(_canonical(output / "captures.json"), manifest_sha256)
    assignment_sha = published["assignment_sha256"]
    assignment = verified_json(_canonical(output / "assignment.json"), assignment_sha)
    host = _host_info(
        assignment.get("host"),
        required_build=assignment.get("purpose") == "confirmation",
    )
    schema = VERIFIED_HOST_SCHEMA if BUILD_FIELD in host else ASSIGNMENT_SCHEMA
    if assignment.get("schema") != schema:
        raise ValueError("Invalid native capture assignment schema")
    if published != _manifest(output, assignment, assignment_sha):
        raise ValueError("Native capture manifest differs from its sealed evidence")
    return published


def native_frame_checks(capture_root, evidence_root, *, manifest_sha256):
    """Adapt verified control-text evidence to single-checkpoint endpoint records."""
    capture_root, evidence_root = map(_canonical, (capture_root, evidence_root))
    if not capture_root.is_relative_to(evidence_root):
        raise ValueError("Native capture receipts must be inside the evidence root")
    manifest = read_captures(capture_root, manifest_sha256=manifest_sha256)
    flags = {"all_control_text_matches": "pass", "difference_observed": "fail"}
    checks = []
    for row in manifest["rows"]:
        if row["status"] != "verified_capture":
            continue
        receipt = _canonical(capture_root / row["receipt_ref"])
        if not receipt.is_relative_to(capture_root):
            raise ValueError("Invalid native capture receipt path")
        checks.append(
            {
                "case_id": row["case_id"],
                "source_sha256": row["source_sha256"],
                "artifact_sha256": row["artifact_sha256"],
                "targets": [{"arm": row["arm"], "checkpoint": row["checkpoint"]}],
                "dimension": "native_frame",
                "item": None,
                "status": flags.get(row["native_text_state"], "unknown"),
                "evidence": {
                    "ref": receipt.relative_to(evidence_root).as_posix(),
                    "sha256": row["receipt_sha256"],
                    "kind": "native_frame_with_trusted_values",
                },
                "scope_evidence": None,
            }
        )
    return checks
