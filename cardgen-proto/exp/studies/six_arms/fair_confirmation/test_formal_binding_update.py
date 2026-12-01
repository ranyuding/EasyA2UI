"""Synthetic, offline tests of independently archived single-path native updates."""

import json
from io import BytesIO

import pytest
from PIL import Image
from six_arms.fair_confirmation import formal_binding_update as binding
from six_arms.fair_confirmation import formal_endpoint
from six_arms.t06_preflight import canonical, sha256

PATH = "/data/a~1b/0"


def png(color):
    output = BytesIO()
    Image.new("RGB", (12, 12), color).save(output, "PNG")
    return output.getvalue()


def tree(text, *, ident="measure", window="w", twice=False, opacity="1", other="v=18"):
    visible = {
        "attributes": {
            "id": ident,
            "type": "Text",
            "visible": "true",
            "opacity": opacity,
            "bounds": "[2,2][12,12]",
            "text": text,
        },
        "children": [],
    }
    return canonical(
        {
            "attributes": {
                "id": "a2ui_capture_root",
                "hostWindowId": window,
                "bounds": "[1,1][13,13]",
            },
            "children": [visible] * (2 if twice else 1)
            + [
                {
                    "attributes": {
                        **visible["attributes"],
                        "id": "static",
                        "opacity": "1",
                        "text": other,
                    },
                    "children": [],
                }
            ],
        }
    )


@pytest.fixture
def specimen(tmp_path):
    frame = tmp_path / "frames" / "000001"
    frame.mkdir(parents=True)
    wire = b"\n".join(
        map(
            canonical,
            [
                {"createSurface": {"surfaceId": "card"}},
                {
                    "updateComponents": {
                        "surfaceId": "card",
                        "components": [
                            {
                                "id": "root",
                                "component": "Row",
                                "children": ["measure", "static"],
                            },
                            {
                                "id": "measure",
                                "component": "Text",
                                "content": "{{ 'v=' + ${" + PATH + "} }}",
                            },
                            {"id": "static", "component": "Text", "content": "v=18"},
                        ],
                    }
                },
                {
                    "updateDataModel": {
                        "surfaceId": "card",
                        "value": {"data": {"a/b": [17], "enabled": True}},
                    }
                },
            ],
        )
    )
    original_tree, original_png = tree("v=17"), png("white")
    capture = {
        "run_id": "run-frame",
        "foreground": {"windowId": "w"},
        "terminal": {
            "runId": "run-frame",
            "cropPx": {"left": 1, "top": 1, "width": 12, "height": 12},
        },
    }
    for name, raw in (
        ("card.png", original_png),
        ("native-layout.json", original_tree),
        ("received-input.jsonl", wire),
        ("receipt.json", canonical(capture)),
    ):
        (frame / name).write_bytes(raw)
    target = {"arm": "L5", "checkpoint": "first"}
    subject = {
        "case_id": "synthetic-case",
        "artifact_sha256": sha256(wire),
        "source_sha256": "a" * 64,
    }
    row = {
        **subject,
        **target,
        "status": "verified_capture",
        "tree_sha256": sha256(original_tree),
        "screenshot_ref": "frames/000001/card.png",
        "screenshot_sha256": sha256(original_png),
        "receipt_ref": "frames/000001/receipt.json",
        "receipt_sha256": sha256(canonical(capture)),
    }
    captures = (tmp_path, "b" * 64, {("synthetic-case", "L5", "first"): row})
    reviews = {"plan_sha256": "c" * 64, "run_sha256": "d" * 64}
    mount = {
        "capture_run_id": "run-frame",
        "surface_id": "card",
        "controller_id": "controller",
        "mount_generation": 2,
        "update_sequence": 9,
    }
    trace = {
        "schema": binding.TRACE_SCHEMA,
        "capture_manifest_sha256": captures[1],
        "capture_receipt_sha256": row["receipt_sha256"],
        "before_tree_sha256": row["tree_sha256"],
        "before_screenshot_sha256": row["screenshot_sha256"],
        "before": mount,
        "after": {**mount, "update_sequence": 10},
        "acknowledged": True,
        "update": {"updateDataModel": {"surfaceId": "card", "path": PATH, "value": 18}},
    }
    env = {
        "schema": binding.SCHEMA,
        **reviews,
        **subject,
        **target,
        "pointer": PATH,
        "capture_manifest_sha256": captures[1],
        "control_id": "measure",
    }
    record = {
        **subject,
        "targets": [target],
        "dimension": "bindings",
        "item": PATH,
        "scope_evidence": None,
    }

    def run(
        status="pass",
        *,
        observed=None,
        image=None,
        amend_trace=lambda o: None,
        amend_env=lambda o: None,
        amend_review=lambda o: None,
        damage=None,
        through_endpoint=False,
    ):
        files = {}

        def ref(name, content):
            files[name] = content
            return {"ref": name, "sha256": sha256(content)}

        envelope = {
            **env,
            "after_tree": ref("after.json", observed or tree("v=18")),
            "after_screenshot": ref("after.png", image or png("blue")),
        }
        source = {
            **trace,
            "after_tree_sha256": envelope["after_tree"]["sha256"],
            "after_screenshot_sha256": envelope["after_screenshot"]["sha256"],
        }
        amend_trace(source)
        envelope["trace"] = ref("dispatch.json", canonical(source))
        amend_env(envelope)
        raw = canonical(envelope)
        review = {
            **record,
            "status": status,
            "evidence": {**ref("envelope.json", raw), "kind": binding.KIND},
        }
        amend_review(review)
        if damage:
            files[damage] += b"x"
        if through_endpoint:
            for name, content in files.items():
                (tmp_path / name).write_bytes(content)
            return formal_endpoint._check_proof_files(
                tmp_path, None, {**reviews, "checks": [review]}, captures=captures
            )
        return binding.verify_update(
            review, raw, reviews, captures, lambda r: files[r["ref"]]
        )

    return run


def test_exactly_one_acknowledged_update_on_original_surface(specimen):
    assert specimen() is None


def test_real_capture_evidence_route_verifies_native_binding(specimen):
    assert specimen(through_endpoint=True) == ({}, {})
    with pytest.raises(ValueError):
        specimen(
            through_endpoint=True, amend_trace=lambda t: t.update(acknowledged=False)
        )


def root_update(trace, value):
    trace["update"] = {
        "version": "v0.9",
        "updateDataModel": {"surfaceId": "card", "path": "/", "value": value},
    }


def test_root_sdk_update_with_one_typed_leaf_change(specimen):
    assert (
        specimen(
            amend_trace=lambda trace: root_update(
                trace, {"data": {"a/b": [18], "enabled": True}}
            )
        )
        is None
    )


@pytest.mark.parametrize(
    "data",
    [
        {"a/b": [18], "enabled": 1},
        {"a/b": [18], "added": 0, "enabled": True},
        {"a/b": [18]},
        {"a/b": ["18"], "enabled": True},
        {"a/b": [18, 2], "enabled": True},
    ],
)
def test_root_update_cannot_change_other_fields_or_types(specimen, data):
    with pytest.raises(ValueError):
        specimen(amend_trace=lambda trace: root_update(trace, {"data": data}))


@pytest.mark.parametrize(
    "observed", [tree("v=18", opacity="0"), tree("v=18", other="changed")]
)
def test_transparent_target_and_unrelated_text_drift_are_not_verified(
    specimen, observed
):
    with pytest.raises(ValueError):
        specimen(observed=observed)


@pytest.mark.parametrize("after", ["v=17", "v=incorrect"])
def test_acknowledged_unchanged_or_wrong_value_can_fail(specimen, after):
    assert (
        specimen(
            "fail",
            observed=tree(after),
            image=png("white") if after == "v=17" else None,
        )
        is None
    )


@pytest.mark.parametrize(
    "alter",
    [
        lambda o: o.update(acknowledged=False),
        lambda o: o["after"].update(mount_generation=3),
        lambda o: o["after"].update(controller_id="replacement"),
        lambda o: o["after"].update(update_sequence=11),
        lambda o: o["before"].update(mount_generation=True),
        lambda o: o["update"]["updateDataModel"].update(path="/data/other"),
        lambda o: o["update"]["updateDataModel"].update(value=17),
        lambda o: o["update"]["updateDataModel"].update(value=[18]),
        lambda o: o["update"].update(createSurface={"surfaceId": "card"}),
        lambda o: o.update(capture_manifest_sha256="1" * 64),
        lambda o: o.update(before_tree_sha256="2" * 64),
        lambda o: o.update(after_screenshot_sha256="3" * 64),
    ],
)
def test_changed_mount_missing_ack_or_wrong_payload_never_scores(specimen, alter):
    with pytest.raises(ValueError):
        specimen(amend_trace=alter)


@pytest.mark.parametrize(
    "alter",
    [
        lambda e: e.update(control_id="static"),
        lambda e: e.update(checkpoint="final"),
        lambda e: e.update(source_sha256="6" * 64),
        lambda e: e.update(run_sha256="7" * 64),
        lambda e: e["trace"].update(ref="../dispatch.json"),
    ],
)
def test_wrong_subject_cannot_be_reused(specimen, alter):
    with pytest.raises(ValueError):
        specimen(amend_env=alter)


@pytest.mark.parametrize(
    "observed",
    [
        tree("v=18", ident="other"),
        tree("v=18", window="other"),
        tree("v=18", twice=True),
        tree("v=17"),
    ],
)
def test_original_carrier_must_show_the_expected_result(specimen, observed):
    with pytest.raises(ValueError):
        specimen(observed=observed)


@pytest.mark.parametrize("file", ["dispatch.json", "after.png", "after.json"])
def test_each_updated_asset_remains_pinned(specimen, file):
    with pytest.raises(ValueError):
        specimen(damage=file)


def test_no_visual_change_at_carrier_or_shared_checkpoint_rejected(specimen):
    with pytest.raises(ValueError):
        specimen(image=png("white"))
    with pytest.raises(ValueError):
        specimen(
            amend_review=lambda r: r["targets"].append(
                {"arm": "L5", "checkpoint": "final"}
            )
        )


def test_original_tree_bytes_must_remain_verifiable(tmp_path, specimen):
    (tmp_path / "frames/000001/native-layout.json").write_text(json.dumps({}))
    with pytest.raises(ValueError):
        specimen()
