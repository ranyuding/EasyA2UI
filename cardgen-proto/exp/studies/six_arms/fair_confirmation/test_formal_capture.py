"""Prove native evidence linkage without contacting a device."""

import json
from types import SimpleNamespace

import pytest
from PIL import Image
from six_arms.fair_confirmation import formal_capture, runner, test_formal_prepare
from six_arms.fair_confirmation.test_formal_integration import _exercise
from six_arms.portable_layout_engine import load_engine
from six_arms.t06_preflight import sha256

bundle = test_formal_prepare.bundle
HOST = {
    "serial": "synthetic-host",
    "bundle": "example.rehearsal",
    "rom": "synthetic",
    "versions": [["versionName", "synthetic"]],
    "window_name": "FakeRunner",
}
HOST_WITH_BUILD = {**HOST, "installed_haps": {"entry.hap": "a" * 64}}
FOCUS = {"windowId": "77", "window": "FakeRunner synthetic", "bundle_pid": "41"}


def picture(device, artifact, size, folder, record):
    w, h = size
    source = artifact.read_bytes()
    Image.new("RGB", (w + 4, h + 4), (100, 100, 60)).save(folder / "screen.jpeg")
    with Image.open(folder / "screen.jpeg") as screen:
        screen.crop((2, 2, w + 2, h + 2)).convert("RGB").save(folder / "card.png")
    (folder / "received-input.jsonl").write_bytes(source)
    bounds = f"[2,2][{w + 2},{h + 2}]"
    (folder / "native-layout.json").write_text(
        json.dumps(
            {
                "attributes": {
                    "id": "a2ui_capture_root",
                    "hostWindowId": FOCUS["windowId"],
                    "bounds": bounds,
                    "origBounds": bounds,
                },
                "children": [],
            }
        ),
        encoding="utf8",
    )
    uid = "fixture-" + record["capture_id"]
    record.update(
        status="captured",
        run_id=uid,
        foreground=device.focused(),
        terminal={
            "runId": uid,
            "state": "READY",
            "widthVp": w,
            "heightVp": h,
            "cropPx": {"left": 2, "top": 2, "width": w, "height": h},
        },
        screen_px=[w + 4, h + 4],
        full_sha256=sha256((folder / "screen.jpeg").read_bytes()),
        screenshot_sha256=sha256((folder / "card.png").read_bytes()),
        input_return_sha256=sha256(source),
    )


@pytest.fixture
def registered(bundle, tmp_path, request):
    engine = load_engine()
    run, evidence, captures = (
        tmp_path / name for name in ("run", "evidence", "captures")
    )
    evidence.mkdir()
    plan, run_sha = _exercise(engine, bundle, run, evidence)
    inputs = {
        "input_root": bundle.root,
        "history_file": bundle.history_file,
        "release_file": bundle.release_file,
        "release_sha256": sha256(bundle.release_file.read_bytes()),
        "plan_sha256": runner.digest(plan),
        "run_sha256": run_sha,
    }
    host = HOST_WITH_BUILD if getattr(request, "param", False) else HOST
    prepared = formal_capture.prepare_capture(
        engine, run, captures, host=host, **inputs
    )
    device = SimpleNamespace(info=lambda **_: dict(host), focused=lambda: dict(FOCUS))

    def execute(callback=picture, **overrides):
        return formal_capture.capture_registered(
            engine,
            run,
            captures,
            **inputs,
            **(
                {
                    "assignment_sha256": prepared["assignment_sha256"],
                    "device": device,
                    "capture": callback,
                }
                | overrides
            ),
        )

    assert prepared["slots"] == prepared["artifacts"] == 24
    return captures, execute, inputs


def test_capture_matches_both_sealed_checkpoints_and_reads_verified_asset(registered):
    root, execute, inputs = registered
    summary = execute()
    result = formal_capture.read_captures(
        root, manifest_sha256=summary["manifest_sha256"]
    )
    assert summary["verified"] == summary["assigned"] == 24
    assert result["purpose"] == "rehearsal"
    assert result["plan_sha256"] == inputs["plan_sha256"]
    assert result["run_sha256"] == inputs["run_sha256"]
    assert {row["checkpoint"] for row in result["rows"]} == {"first", "final"}
    assert {tuple(row["size"]) for row in result["rows"]} == {(150, 150), (300, 150)}
    row = result["rows"][0]
    assert (
        row["status"] == "verified_capture" and row["native_text_state"] == "incomplete"
    )
    assert len(row["tree_sha256"]) == 64
    assert row["artifact_sha256"] == sha256(
        (root / "inputs" / (row["capture_id"] + ".jsonl")).read_bytes()
    )
    (root / row["screenshot_ref"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="asset differs"):
        formal_capture.read_captures(root, manifest_sha256=summary["manifest_sha256"])


def test_wrong_readback_is_preserved_as_a_failed_slot(registered):
    root, execute, _ = registered

    def wrong_readback(*args):
        picture(*args)
        _, _, _, folder, record = args
        if record["capture_id"] == "000001":
            (folder / "received-input.jsonl").write_bytes(b"not the original")

    summary = execute(wrong_readback)
    result = formal_capture.read_captures(
        root, manifest_sha256=summary["manifest_sha256"]
    )
    assert summary["verified"] == 23
    assert result["rows"][0]["status"] == "capture_failed"
    assert "screenshot_ref" not in result["rows"][0]


@pytest.mark.parametrize("registered", [True], indirect=True)
def test_host_binary_change_during_capture_fails_only_the_attempted_slot(registered):
    root, execute, _ = registered
    same_metadata = {**HOST_WITH_BUILD, "installed_haps": {"entry.hap": "b" * 64}}
    observations = iter((HOST_WITH_BUILD, HOST_WITH_BUILD, same_metadata))

    def info(*, installed_haps):
        assert installed_haps
        return next(observations)

    device = SimpleNamespace(info=info, focused=lambda: dict(FOCUS))
    with pytest.raises(RuntimeError, match="unstarted checkpoints remain pending"):
        execute(device=device)
    assert not (root / "frames" / "000002").exists()

    summary = execute()
    rows = formal_capture.read_captures(
        root, manifest_sha256=summary["manifest_sha256"]
    )["rows"]
    assert summary["assigned"] == 24 and summary["verified"] == 23
    assert rows[0]["status"] == "capture_failed"
    probe = root / rows[1]["receipt_ref"]
    proof = json.loads(probe.read_bytes())
    assert proof["host"] == proof["host_after"] == HOST_WITH_BUILD
    proof["host_after"] = same_metadata
    probe.write_text(json.dumps(proof), encoding="utf-8")
    with pytest.raises(ValueError, match="Capture host"):
        formal_capture.read_captures(root, manifest_sha256=summary["manifest_sha256"])


def test_confirmation_requires_host_build_digest():
    pins = {"plan_sha256": "plan", "run_sha256": "run"}
    with pytest.raises(ValueError, match="SHA-256"):
        formal_capture._assignment("confirmation", [], pins, HOST)
    assignment = formal_capture._assignment("confirmation", [], pins, HOST_WITH_BUILD)
    assert assignment["schema"] == formal_capture.VERIFIED_HOST_SCHEMA


def test_uncertain_attempt_stays_failed_on_resumption(registered):
    root, execute, _ = registered

    def stopped(*_args):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute(stopped)
    attempts = []

    def count(*args):
        attempts.append(args[-1]["capture_id"])
        picture(*args)

    summary = execute(count)
    assert "000001" not in attempts
    assert len(attempts) == 23
    assert execute(count) == summary
    assert len(attempts) == 23
    first = formal_capture.read_captures(
        root, manifest_sha256=summary["manifest_sha256"]
    )["rows"][0]
    assert (
        json.loads((root / first["receipt_ref"]).read_bytes())["failure"]
        == "interrupted"
    )


def test_rehearsal_cannot_dispatch_actual_capture(registered):
    _, execute, _ = registered
    with pytest.raises(ValueError, match="local synthetic capture"):
        execute(dispatch=True, serial="synthetic-host")


def test_physical_bridge_uses_the_legacy_device_lock(tmp_path, monkeypatch):
    stack = tmp_path / "native-reader" / "genui_device"
    stack.mkdir(parents=True)
    (stack / "native_audit.py").write_text("# synthetic reader", encoding="utf8")
    device = SimpleNamespace(genui_src=stack.parent)
    fake = SimpleNamespace(
        __file__=formal_capture.LEGACY_CAPTURE,
        Device=lambda args: device,
        capture=picture,
        single_writer=lambda path: path,
    )
    monkeypatch.setattr(formal_capture.importlib, "import_module", lambda name: fake)
    monkeypatch.setattr(formal_capture.tempfile, "gettempdir", lambda: str(tmp_path))
    actual, capture, lock = formal_capture._device(
        {"host": HOST}, HOST["serial"], "hdc"
    )
    assert actual is device and capture is picture
    assert lock == tmp_path / ("fixed-layout-device-" + sha256(HOST["serial"].encode()))
    with pytest.raises(ValueError, match="explicitly registered serial"):
        formal_capture._device({"host": HOST}, "other-device", "hdc")


def test_missing_artifact_is_not_a_capture_failure(tmp_path):
    slot = {"capture_id": "000001", "artifact_sha256": None}
    assert formal_capture._row(tmp_path, {}, slot) == {
        **slot,
        "status": "missing_artifact",
    }


def test_native_check_adapter_never_infers_visual_or_action_status(
    tmp_path, monkeypatch
):
    capture_root = tmp_path / "captures"
    row = {
        "status": "verified_capture",
        "case_id": "case-1",
        "source_sha256": "source",
        "artifact_sha256": "artifact",
        "receipt_sha256": "receipt",
        "receipt_ref": "frames/000001/receipt.json",
        "arm": "L2",
        "checkpoint": "final",
    }
    rows = [
        {**row, "native_text_state": state}
        for state in ("all_control_text_matches", "difference_observed", "incomplete")
    ]
    rows.extend([{"status": "capture_failed"}, {"status": "missing_artifact"}])

    def pinned(root, *, manifest_sha256):
        assert root == capture_root and manifest_sha256 == "pin"
        return {"rows": rows}

    monkeypatch.setattr(formal_capture, "read_captures", pinned)
    checks = formal_capture.native_frame_checks(
        capture_root, tmp_path, manifest_sha256="pin"
    )
    assert [check["status"] for check in checks] == ["pass", "fail", "unknown"]
    assert {check["dimension"] for check in checks} == {"native_frame"}
    assert checks[0]["evidence"] == {
        "ref": "captures/frames/000001/receipt.json",
        "sha256": "receipt",
        "kind": "native_frame_with_trusted_values",
    }
    assert checks[0]["targets"] == [{"arm": "L2", "checkpoint": "final"}]
