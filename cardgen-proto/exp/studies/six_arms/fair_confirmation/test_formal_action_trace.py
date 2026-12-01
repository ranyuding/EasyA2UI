"""Synthetic native dispatch evidence with no device, traffic or real ballots."""

from copy import deepcopy

import pytest
from PIL import Image
from six_arms.fair_confirmation import formal_action_trace as action
from six_arms.fair_confirmation import formal_endpoint
from six_arms.t06_preflight import canonical, sha256

HANDLER = {"call": "open.sample", "args": {"active": True}}
SOURCE = {"case_id": "case-a", "source_sha256": "1" * 64}
TARGET = {"arm": "L4", "checkpoint": "final"}
HOST = "synthetic.host"
DEST = "synthetic.clock"
CONTROL = "launch"
ITEM = "open-alarm"


def observation(at_ms, bundle, marker=None):
    return {"at_ms": at_ms, "bundle": bundle, "marker": marker}


@pytest.fixture
def specimen(tmp_path):
    frame = tmp_path / "frames" / "000001"
    frame.mkdir(parents=True)
    Image.new("RGB", (12, 12), "white").save(frame / "card.png")
    screenshot_sha = sha256((frame / "card.png").read_bytes())

    def run(
        status="pass",
        *,
        route=None,
        handler=None,
        secondary=None,
        original=None,
        native=None,
        before=None,
        after=None,
        amend_trace=lambda t: None,
        amend_env=lambda e: None,
        amend_record=lambda r: None,
        through_endpoint=False,
        damage=None,
    ):
        handler = deepcopy(HANDLER if handler is None else handler)
        route = (
            route
            if route is not None
            else {"handler": handler, "destination": {"bundle": DEST, "marker": None}}
        )
        button = {
            "id": CONTROL,
            "component": "Button",
            "label": "Open",
            "onClick": [handler] if original is None else original,
        }
        children = [button]
        if secondary is not None:
            children.append({**button, "id": "other", "onClick": secondary})
        root_node = {
            "id": "root",
            "component": "Column",
            "children": [n["id"] for n in children],
        }
        wire = b"\n".join(
            canonical(i)
            for i in [
                {"createSurface": {"surfaceId": "surface"}},
                {
                    "updateComponents": {
                        "surfaceId": "surface",
                        "root": "root",
                        "components": [root_node, *children],
                    }
                },
                {"updateDataModel": {"surfaceId": "surface", "path": "/", "value": {}}},
            ]
        )
        subject = {**SOURCE, "artifact_sha256": sha256(wire)}
        attrs = {
            "id": CONTROL,
            "type": "Button",
            "visible": "true",
            "opacity": "1",
            "enabled": "true",
            "clickable": "true",
            "bounds": "[2,2][11,10]",
        }
        tree = canonical(
            {
                "attributes": {
                    "id": "a2ui_capture_root",
                    "hostWindowId": "w",
                    "bounds": "[1,1][13,13]",
                },
                "children": [
                    {"attributes": {**attrs, **(native or {})}, "children": []}
                ],
            }
        )
        receipt = canonical(
            {
                "host": {"bundle": HOST},
                "input_return_sha256": sha256(wire),
                "run_id": "run-frame",
                "foreground": {"windowId": "w"},
                "terminal": {
                    "runId": "run-frame",
                    "cropPx": {"left": 1, "top": 1, "width": 12, "height": 12},
                },
            }
        )
        (frame / "receipt.json").write_bytes(receipt)
        (frame / "native-layout.json").write_bytes(tree)
        (frame / "received-input.jsonl").write_bytes(wire)
        row = {
            **subject,
            **TARGET,
            "status": "verified_capture",
            "receipt_ref": "frames/000001/receipt.json",
            "receipt_sha256": sha256(receipt),
            "screenshot_ref": "frames/000001/card.png",
            "screenshot_sha256": screenshot_sha,
            "tree_sha256": sha256(tree),
        }
        captures = (
            tmp_path,
            "2" * 64,
            {(subject["case_id"], TARGET["arm"], TARGET["checkpoint"]): row},
        )
        requirement_source = canonical(route)
        requirement_ref = {
            "ref": "independent.json",
            "sha256": sha256(requirement_source),
            "kind": "independent_requirements",
        }
        requirements = {
            "cases": {
                subject["case_id"]: {
                    "actions": {
                        "required_ids": [ITEM],
                        "routes": {ITEM: route},
                        "evidence": requirement_ref,
                    }
                }
            }
        }
        reviews = {
            "plan_sha256": "3" * 64,
            "run_sha256": "4" * 64,
            "requirements_sha256": sha256(canonical(requirements)),
        }
        common = {
            **subject,
            **TARGET,
            **reviews,
            "item": ITEM,
            "capture_receipt_sha256": row["receipt_sha256"],
            "capture_manifest_sha256": captures[1],
            "control_id": CONTROL,
        }
        tap = {
            "at_ms": 100,
            "handler": deepcopy(handler),
            "control_id": CONTROL,
            "acknowledged": True,
        }
        rejected = {
            "at_ms": 101,
            "handler": deepcopy(handler),
            "control_id": CONTROL,
            "code": "unregistered_handler",
        }
        trace = {
            **common,
            "schema": action.TRACE_SCHEMA,
            "capture_run_id": "run-frame",
            "capture_tree_sha256": row["tree_sha256"],
            "capture_screenshot_sha256": screenshot_sha,
            "before": observation(97, HOST) if before is None else before,
            "click": tap,
            "after": [observation(104, DEST if status == "pass" else HOST)]
            if after is None
            else after,
            "rejection": None if status == "pass" else rejected,
        }
        amend_trace(trace)
        trace_raw = canonical(trace)
        envelope = {
            **common,
            "schema": action.SCHEMA,
            "trace": {"ref": "tap.json", "sha256": sha256(trace_raw)},
        }
        amend_env(envelope)
        raw = canonical(envelope)
        record = {
            **subject,
            "targets": [dict(TARGET)],
            "dimension": "actions",
            "status": status,
            "item": ITEM,
            "scope_evidence": None,
            "evidence": {
                "ref": "action.json",
                "kind": action.KIND,
                "sha256": sha256(raw),
            },
        }
        amend_record(record)
        assets = {
            "tap.json": trace_raw,
            "action.json": raw,
            "independent.json": requirement_source,
        }
        if damage:
            assets[damage] += b"changed"
        if through_endpoint:
            for name, data in assets.items():
                (tmp_path / name).write_bytes(data)
            return formal_endpoint._check_proof_files(
                tmp_path,
                requirements,
                {**reviews, "checks": [record]},
                captures=captures,
            )
        return action.verify_action(
            record, raw, reviews, captures, lambda r: assets[r["ref"]], route
        )

    return run


def test_confirmed_foreground_arrival_through_endpoint(specimen):
    assert specimen(through_endpoint=True) == ({}, {})
    assert specimen(through_endpoint=True, handler={"call": "open.simple"}) == ({}, {})
    with pytest.raises(ValueError):
        specimen(
            through_endpoint=True,
            amend_trace=lambda trace: trace.update(artifact_sha256="0" * 64),
        )


def test_marker_transition_and_preexisting_destination(specimen):
    route = {
        "handler": HANDLER,
        "destination": {"bundle": HOST, "marker": "alarm-panel"},
    }

    def seen(ts, value, marker="alarm-panel"):
        return observation(ts, HOST, {"id": marker, "visible": value})

    assert (
        specimen(
            route=route,
            before=seen(99, False),
            after=[seen(102, False), seen(103, True)],
        )
        is None
    )
    for initial, final in [
        (seen(99, True), seen(103, True)),
        (seen(99, False), seen(103, False)),
        (observation(99, HOST), seen(103, True)),
        (seen(99, False), seen(103, True, "other")),
    ]:
        with pytest.raises(ValueError):
            specimen(route=route, before=initial, after=[final])


def test_only_explicit_matching_host_rejection_supports_negative(specimen):
    assert specimen("fail") is None
    with pytest.raises(ValueError):
        specimen("fail", amend_trace=lambda t: t.update(rejection=None))
    with pytest.raises(ValueError):
        specimen("fail", after=[observation(104, DEST)])
    with pytest.raises(ValueError):
        specimen("pass", after=[observation(104, HOST)])


def test_alternate_entry_allows_positive_but_blocks_entire_action_failure(specimen):
    assert specimen(secondary=[HANDLER]) is None
    for alt in ([HANDLER], [HANDLER, {"call": "extra"}]):
        with pytest.raises(ValueError):
            specimen("fail", secondary=alt)


@pytest.mark.parametrize(
    "amend",
    [
        lambda t: t.update(case_id="case-b"),
        lambda t: t.update(checkpoint="first"),
        lambda t: t.update(source_sha256="5" * 64),
        lambda t: t.update(artifact_sha256="6" * 64),
        lambda t: t.update(capture_run_id="other"),
        lambda t: t.update(capture_tree_sha256="7" * 64),
        lambda t: t.update(capture_screenshot_sha256="8" * 64),
        lambda t: t.update(item="other"),
        lambda t: t.update(requirements_sha256="9" * 64),
        lambda t: t.update(plan_sha256="9" * 64),
        lambda t: t["click"].update(acknowledged=False),
        lambda t: t["click"].update(control_id="other"),
        lambda t: t["click"].update(
            handler={"call": HANDLER["call"], "args": {"active": 1}}
        ),
        lambda t: t["click"].update(at_ms=97),
        lambda t: t.update(after=[]),
        lambda t: t.update(after=[observation(105, DEST), observation(104, DEST)]),
    ],
)
def test_other_artifacts_items_payloads_and_unordered_sources_rejected(specimen, amend):
    with pytest.raises(ValueError):
        specimen(amend_trace=amend)


@pytest.mark.parametrize(
    "alter",
    [
        lambda r: r.update(code="not_observed"),
        lambda r: r.update(handler={"call": "different"}),
        lambda r: r.update(control_id="other"),
        lambda r: r.update(at_ms=98),
        lambda r: r.update(at_ms=108),
    ],
)
def test_rejection_requires_attributable_host_event_within_its_tap_window(
    specimen, alter
):
    with pytest.raises(ValueError):
        specimen("fail", amend_trace=lambda t: alter(t["rejection"]))


@pytest.mark.parametrize(
    "attrs",
    [
        {"opacity": "0"},
        {"visible": "false"},
        {"enabled": "false"},
        {"clickable": "false"},
        {"id": "wrong"},
        {"type": "Text"},
        {"bounds": "[30,30][40,40]"},
    ],
)
def test_actual_native_control_must_be_operable(specimen, attrs):
    with pytest.raises(ValueError):
        specimen(native=attrs)


def test_full_handler_and_exact_checkpoint_must_be_verified(specimen):
    with pytest.raises(ValueError):
        specimen(
            handler={"call": "open.simple"},
            original=[{"call": "open.simple", "args": {}}],
        )
    with pytest.raises(ValueError):
        specimen(original=[HANDLER, {"call": "extra"}])
    with pytest.raises(ValueError):
        specimen(original=[{"call": HANDLER["call"], "args": {"active": 1}}])
    with pytest.raises(ValueError):
        specimen(amend_record=lambda r: r["targets"].append(dict(TARGET)))
    with pytest.raises(ValueError):
        specimen(amend_env=lambda e: e.update(capture_manifest_sha256="0" * 64))
    with pytest.raises(ValueError):
        specimen(damage="tap.json")
