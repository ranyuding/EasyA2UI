"""Try a synthetic, local-only data change on the unchanged native test host."""

import argparse
import hashlib
import json
import os
import re
import runpy
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from .alarm_tab_evidence import crop_box, hit_center
from .dev92_visual_native import HELPER_SHA256, _frame
from .dev92_visual_native_followup import HOST_PLAN, PRIOR_PROBE
from .native_text_audit import box, control_index
from .packing_projection.dev8_capacity_bounds import save_once, verified

BASE, NEXT = 23, 58
LABEL = "修改测试值"


def fixture(indexed):
    pointer, dotted = (
        ("/fixture/items/0/level", "$__dataModel.fixture.items[0].level")
        if indexed
        else ("/fixture/level", "$__dataModel.fixture.level")
    )
    target = "local_probe_array" if indexed else "local_probe_object"
    children = ["probe_direct", "probe_pointer", "probe_dot", "probe_control", target]
    components = [
        {
            "id": "root",
            "component": "Column",
            "children": children,
            "itemMargin": 5,
            "styles": {
                "width": 300,
                "height": 150,
                "padding": 8,
                "alignItems": "start",
                "justifyContent": "start",
                "backgroundColor": "#FFE4EEFA",
                "borderRadius": 20,
                "clip": True,
            },
        }
    ]
    for cid, content in zip(
        children,
        (
            {"path": pointer},
            "{{ '旧式 ' + ${" + pointer + "} + '级' }}",
            "{{ '新式 ' + " + dotted + " + '级' }}",
            {"path": "/fixture/control"},
        ),
    ):
        components.append(
            {
                "id": cid,
                "component": "Text",
                "content": content,
                "styles": {
                    "width": 284,
                    "height": 20,
                    "fontSize": 14,
                    "fontColor": "#FF1F4799",
                    "maxLines": 1,
                    "textAlign": "start",
                },
            }
        )
    handler = {"call": "setDataModel", "args": {"path": pointer, "value": NEXT}}
    components.append(
        {
            "id": target,
            "component": "Button",
            "label": LABEL,
            "onClick": [handler],
            "styles": {
                "width": 284,
                "height": 30,
                "fontSize": 14,
                "fontColor": "#FF1F4799",
                "backgroundColor": "#331F4799",
                "maxLines": 1,
                "textAlign": "center",
                "borderRadius": 15,
            },
        }
    )
    model = {
        "fixture": {"control": "不变读数", "items": [{"level": BASE}], "level": BASE}
    }
    return (
        target,
        handler,
        b"\n".join(
            json.dumps(
                {"version": "v0.9", k: {"surfaceId": "surface_card", **v}},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            for k, v in (
                ("createSurface", {"catalogId": "ohos.a2ui.extended.catalog.form"}),
                ("updateComponents", {"root": "root", "components": components}),
                ("updateDataModel", {"path": "/", "value": model}),
            )
        )
        + b"\n",
    )


def texts(path, rect):
    controls = control_index(json.loads(path.read_bytes()), rect)
    sampled = {}
    for key in ("probe_direct", "probe_pointer", "probe_dot", "probe_control"):
        (node,) = controls[key]
        bounds = box(node["bounds"])
        if (
            node.get("type") != "Text"
            or node.get("visible") != "true"
            or bounds is None
            or not (
                rect[0] <= bounds[0] < bounds[2] <= rect[2]
                and rect[1] <= bounds[1] < bounds[3] <= rect[3]
            )
        ):
            raise ValueError("Probe text is not attached to the expected visible card")
        sampled[key] = node["text"]
    return sampled


def expected(value):
    return {
        "probe_direct": str(value),
        "probe_pointer": f"旧式 {value}级",
        "probe_dot": f"新式 {value}级",
        "probe_control": "不变读数",
    }


def epoch(device):
    text = device.command("shell", "date", "+%s%3N").strip()
    if not re.fullmatch(r"[0-9]{13}", text):
        raise ValueError("Device clock unavailable")
    return int(text)


def action_markers(raw, target, pid, start, end):
    data = []
    for line in raw.splitlines():
        stamp = re.match(r"^\s*(\d{10})\.(\d{3})\s+(\d+)\s", line)
        if not stamp or stamp[3] != pid:
            continue
        millis = 1000 * int(stamp[1]) + int(stamp[2])
        if not start <= millis <= end:
            continue
        if line.rstrip().endswith(
            f"onClick triggered: componentId={target}, handlers=1"
        ):
            data.append((millis, "verified_synthetic_click"))
        if "local function is not registered: setDataModel" in line:
            data.append((millis, "setter_not_registered"))
        if "A2UI_RUN " in line and (
            '"state":"RECEIVED"' in line or '"state":"RENDERING"' in line
        ):
            data.append((millis, "host_remount_event"))
    return data


def run_fixture(device, cap, native_audit, folder, indexed, host):
    target, handler, raw = fixture(indexed)
    source = folder / "fixture.jsonl"
    source.write_bytes(raw)
    rec = {
        "host": host,
        "capture_helper_sha256": HELPER_SHA256,
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "vp": [300, 150],
    }
    cap.capture(device, source, rec["vp"], folder, rec)
    original = folder / "native-layout.json"
    rec["tree_sha256"] = hashlib.sha256(original.read_bytes()).hexdigest()
    save_once(folder / "before.private.json", rec)
    _frame(folder, rec)
    rect = crop_box(rec["terminal"])
    (target_node,) = [
        n
        for n in json.loads(raw.splitlines()[1])["updateComponents"]["components"]
        if n["component"] == "Button"
    ]
    point = hit_center(original.read_bytes(), target_node, rect)
    seen = texts(original, rect)
    if (
        not point
        or target_node["id"] != target
        or target_node["onClick"] != [handler]
        or seen != expected(BASE)
    ):
        raise ValueError(
            "The only permitted test control or its baseline value is not visible"
        )
    if device.focused() != rec["foreground"]:
        raise ValueError("The original test host is no longer focused")
    start = epoch(device)
    save_once(
        folder / "tap_intent.private.json",
        {
            "device_ms": start,
            "point": point,
            "target": target,
            "handler": handler,
            "foreground": rec["foreground"],
        },
    )
    device.command("shell", "uitest", "uiInput", "click", *point)
    for i, delay in enumerate((0.35, 0.8), 1):
        time.sleep(delay)
        if device.focused() != rec["foreground"]:
            raise ValueError("Tap left the designated native test host")
        stage = folder / f"poll-{i}"
        stage.mkdir()
        native_audit.dump_layout(device.hdc, device.serial, stage, bundle=device.bundle)
    remote = f"/data/local/tmp/refresh-probe-{uuid.uuid4().hex}.jpeg"
    try:
        picture = folder / "after_screen.jpeg"
        device.command("shell", "snapshot_display", "-f", remote)
        device.command("file", "recv", remote, picture)
    finally:
        device.command("shell", "rm", "-f", remote)
    return finish_fixture(device, folder, indexed)


def finish_fixture(device, folder, indexed, *, recovered=False):
    target, handler, raw = fixture(indexed)
    rec = json.loads((folder / "before.private.json").read_bytes())
    intent = json.loads((folder / "tap_intent.private.json").read_bytes())
    _frame(folder, rec)
    if (
        verified(folder / "fixture.jsonl", rec["input_sha256"]) != raw
        or intent["target"] != target
        or intent["handler"] != handler
        or intent["foreground"] != rec["foreground"]
    ):
        raise ValueError("Changed synthetic fixture or tap intent")
    if device.focused() != rec["foreground"]:
        raise ValueError("Display no longer belongs to the test surface")
    rect = crop_box(rec["terminal"])
    seen = texts(folder / "native-layout.json", rect)
    snapshots = [texts(folder / f"poll-{i}/native-layout.json", rect) for i in (1, 2)]
    with Image.open(folder / "after_screen.jpeg") as visible:
        if visible.size != tuple(rec["screen_px"]):
            raise ValueError("Display dimensions changed after the tap")
        visible.crop(rect).convert("RGB").save(folder / "after_card.png")
    pid = rec["foreground"]["bundle_pid"]
    start = intent["device_ms"]
    end = epoch(device)
    if recovered:
        end = min(end, start + 35000)
    raw_log = device.command(
        "shell", "hilog", "-x", "-P", pid, "-v", "epoch", "-v", "msec"
    )
    markers = action_markers(raw_log, target, pid, start, end)
    labels = {v for _, v in markers}
    if (
        snapshots == [expected(NEXT)] * 2
        and "verified_synthetic_click" in labels
        and not labels & {"setter_not_registered", "host_remount_event"}
    ):
        status = "local_same_surface_refresh_observed"
    elif snapshots == [seen] * 2 and labels == {
        "verified_synthetic_click",
        "setter_not_registered",
    }:
        status = "local_setter_not_registered"
    else:
        status = "unresolved"
    result = {
        "condition": "array_index" if indexed else "object_member",
        "verdict": status,
        "taps": 1,
        "markers": sorted(labels),
        "unchanged_text": snapshots == [seen] * 2,
        "post_observations": len(snapshots),
        "matches_expected_updated_text": snapshots == [expected(NEXT)] * 2,
        "stable_host_window": True,
        "recovered_from_existing_tap": recovered,
        "wire_sha256": rec["input_sha256"],
        "before_receipt_sha256": hashlib.sha256(
            (folder / "before.private.json").read_bytes()
        ).hexdigest(),
    }
    save_once(
        folder / "observations.private.json",
        {
            "before": seen,
            "after": snapshots,
            "events": markers,
            "device_window": [start, end],
        },
    )
    save_once(folder / "observation.public.json", result)
    return result


def run(vault, target, *, recover=False):
    script = vault / "layout_4arm_dev10_20261130/visual/collect.py"
    verified(script, PRIOR_PROBE)
    prior = runpy.run_path(str(script))
    cap = prior["cap"]
    verified(Path(cap.__file__), HELPER_SHA256)
    formal = (
        vault / "six_arm_formal219_preparation_20261127/native_live/assignment.json"
    )
    host = json.loads(verified(formal, HOST_PLAN))["host"]
    os.environ["GENUI_ROOT"] = str(prior["GENUI"])
    device = cap.Device(
        SimpleNamespace(
            hdc="hdc", **{k: host[k] for k in ("serial", "bundle", "window_name")}
        )
    )
    # Import the same tree inspector already used by the original captures.
    import sys

    sys.path.insert(0, str(device.genui_src))
    from genui_device import native_audit

    target.mkdir(parents=False, exist_ok=recover)
    hashes = [
        hashlib.sha256(fixture(indexed)[2]).hexdigest() for indexed in (False, True)
    ]
    registration = {
        "fixture_sha256": hashes,
        "host": host,
        "scope": "One synthetic local-only setter; try array only if object updates in place",
    }
    file = target / "registration.private.json"
    if recover:
        if json.loads(file.read_bytes()) != registration:
            raise ValueError("Recovery requires the original registration")
    else:
        save_once(file, registration)
    lock = Path(tempfile.gettempdir()) / (
        "fixed-layout-device-" + hashlib.sha256(device.serial.encode()).hexdigest()
    )
    lock.mkdir(exist_ok=True)
    with cap.single_writer(target), cap.single_writer(lock):
        if device.info() != host or not prior["focused"](device):
            raise ValueError("Host version or foreground differs from registration")
        observations = []
        if recover:
            observations.append(
                finish_fixture(device, target / "fixture-1", False, recovered=True)
            )
        else:
            for i, indexed in enumerate((False, True), 1):
                folder = target / f"fixture-{i}"
                folder.mkdir()
                result = run_fixture(device, cap, native_audit, folder, indexed, host)
                observations.append(result)
                if result["verdict"] != "local_same_surface_refresh_observed":
                    break
    report = {
        "scope": "Synthetic local action in the existing A2UIRunner, separate from external updateDataModel delivery",
        "host": {k: host[k] for k in ("bundle", "rom", "window_name")},
        "fixtures_executed": len(observations),
        "formal_refresh_observations_added": 0,
        "model_calls": 0,
        "observations": observations,
    }
    save_once(target / "summary.public.json", report)
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--recover-first", action="store_true")
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault:
        parser.error("Expected a clean directory under the private evidence vault")
    run(vault, out, recover=args.recover_first)
