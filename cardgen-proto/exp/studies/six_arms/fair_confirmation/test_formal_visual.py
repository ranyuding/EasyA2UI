"""Verify blind handoff and scoped visual evidence without a device or real data."""

import json
import sys

import pytest
from PIL import Image, PngImagePlugin
from six_arms.content_choice import transport
from six_arms.fair_confirmation import (
    formal_capture,
    formal_cli,
    formal_endpoint,
    formal_execute,
    formal_visual,
    runner,
    test_formal_capture,
)

bundle = test_formal_capture.bundle
registered = test_formal_capture.registered


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    run, capture = tmp_path / "run", tmp_path / "capture"
    run.mkdir()
    capture.mkdir()
    info = PngImagePlugin.PngInfo()
    info.add_text("method", "L4")
    picture = capture / "card.png"
    Image.new("RGB", (10, 10), "wheat").save(picture, pnginfo=info)
    raw = '{"synthetic":"same artwork"}\r\n'
    artifact = transport.sha(raw.encode())
    ids = ("test-private-a", "test-private-b")
    plan = {
        "schema": "six-arm-confirmation-private-plan-v1",
        "purpose": "rehearsal",
        "armlist": list(runner.ARMS),
        "queue": [[case, arm] for case in ids for arm in runner.ARMS],
        "roster": {
            case: {"group": case, "source_sha256": runner.digest("source-" + case)}
            for case in ids
        },
    }
    rows = [
        (
            case,
            {
                "arm": arm,
                "source_sha256": plan["roster"][case]["source_sha256"],
                "stages": [],
                **(
                    {
                        "first_native": raw,
                        "first_native_sha256": artifact,
                        "final_native": raw,
                        "final_native_sha256": artifact,
                        "first_technical": True,
                        "final_technical": True,
                    }
                    if arm == "L4"
                    else {"first_technical": False, "final_technical": False}
                ),
            },
        )
        for case, arm in plan["queue"]
    ]
    captures = {
        "plan_sha256": runner.digest(plan),
        "run_sha256": runner.digest("synthetic execution"),
        "purpose": "rehearsal",
        "rows": [
            {
                "case_id": case,
                "arm": arm,
                "checkpoint": checkpoint,
                "source_sha256": plan["roster"][case]["source_sha256"],
                "artifact_sha256": artifact if arm == "L4" else None,
                "status": "verified_capture" if arm == "L4" else "unavailable",
                "screenshot_ref": picture.name,
                "screenshot_sha256": transport.sha(picture.read_bytes()),
                "tree_sha256": runner.digest("synthetic tree"),
            }
            for case, arm in plan["queue"]
            for checkpoint in ("first", "final")
        ],
    }
    monkeypatch.setattr(
        formal_execute, "read_completed", lambda *_, **__: ({"plan": plan}, rows)
    )
    monkeypatch.setattr(formal_capture, "read_captures", lambda *_, **__: captures)
    return run, capture, plan, rows, captures


def packet(tmp_path, fixture, *, separate_checkpoints=False):
    packet_root, mapping = tmp_path / "packet", tmp_path / "private.json"
    run, capture, _, _, captures = fixture
    receipt = formal_visual.build_packet(
        run,
        capture,
        packet_root,
        mapping,
        plan_sha256=captures["plan_sha256"],
        run_sha256=captures["run_sha256"],
        capture_manifest_sha256=runner.digest("mock verified capture"),
        separate_checkpoints=separate_checkpoints,
    )
    public = json.loads((packet_root / "manifest.json").read_bytes())
    private = json.loads(mapping.read_bytes())
    return receipt, packet_root, mapping, public, private


def test_public_packet_has_no_assignments_and_exact_reuse_is_case_scoped(
    tmp_path, fixture
):
    receipt, packet_root, _, public, private = packet(tmp_path, fixture)
    assert receipt["tickets"] == 2 and receipt["checkpoints_covered"] == 4
    assert {values["case_id"] for values in private["bindings"].values()} == set(
        fixture[2]["roster"]
    )
    assert all(len(row["targets"]) == 2 for row in private["bindings"].values())
    shown = (packet_root / "开始评审.html").read_text(encoding="utf-8")
    assert (
        "test-private" not in shown
        and "L4" not in shown
        and "capture_subject" not in shown
    )
    for item in public["items"]:
        with Image.open(packet_root / item["image"]) as image:
            assert image.info == {}


def _submission(tmp_path, data, consent):
    receipt, _, _, public, _ = data
    ticket = public["items"][0]["id"]
    submission = tmp_path / ("votes-" + str(consent) + ".json")
    submitted = {
        "schema": formal_visual.VOTES_SCHEMA,
        "packet_sha256": receipt["packet_sha256"],
        "reviewer_id": "independent-1",
        "independent": True,
        "votes": [
            {"id": ticket, "status": "pass", "reason": "", "allow_exact_reuse": consent}
        ],
    }
    raw = transport.wire(submitted)
    submission.write_bytes(raw)
    return submission, transport.sha(raw)


def _submit(tmp_path, data, *, consent):
    receipt, packet_root, mapping, _, _ = data
    submission, submission_sha = _submission(tmp_path, data, consent)
    return formal_visual.import_votes(
        packet_root,
        mapping,
        submission,
        tmp_path / "evidence",
        binding_sha256=receipt["binding_sha256"],
        submission_sha256=submission_sha,
        reviewer_id="independent-1",
        requirements_sha256=None,
    )


def test_evidence_package_is_complete_or_unpublished(tmp_path, fixture, monkeypatch):
    fixture[2]["purpose"] = fixture[4]["purpose"] = "confirmation"
    data = packet(tmp_path, fixture)
    write = formal_visual._write

    def interrupted(path, raw):
        if path.name == "submission.json":
            raise OSError("interrupted before sealing")
        return write(path, raw)

    with monkeypatch.context() as patch:
        patch.setattr(formal_visual, "_write", interrupted)
        with pytest.raises(OSError, match="before sealing"):
            _submit(tmp_path, data, consent=True)
    assert not list((tmp_path / "evidence").iterdir())
    ledger = _submit(tmp_path, data, consent=True)
    assert ledger == _submit(tmp_path, data, consent=True)


def test_racing_empty_directory_is_never_replaced(tmp_path, fixture, monkeypatch):
    fixture[2]["purpose"] = fixture[4]["purpose"] = "confirmation"
    data = packet(tmp_path, fixture)
    rename = formal_visual._rename_new_directory

    def publish_with_existing_folder(source, destination):
        destination.mkdir()
        return rename(source, destination)

    monkeypatch.setattr(
        formal_visual, "_rename_new_directory", publish_with_existing_folder
    )
    with pytest.raises(ValueError, match="missing entries"):
        _submit(tmp_path, data, consent=True)
    (folder,) = (tmp_path / "evidence").iterdir()
    assert folder.is_dir() and not list(folder.iterdir())


@pytest.mark.parametrize("damage", ["missing", "changed", "extra"])
def test_reimport_rejects_damaged_evidence(tmp_path, fixture, damage):
    fixture[2]["purpose"] = fixture[4]["purpose"] = "confirmation"
    data = packet(tmp_path, fixture)
    ledger = _submit(tmp_path, data, consent=True)
    sealed = tmp_path / "evidence" / ledger["checks"][0]["evidence"]["ref"]
    if damage == "missing":
        sealed.unlink()
    elif damage == "changed":
        sealed.write_bytes(b"changed")
    else:
        (sealed.parent / "unexpected.json").write_bytes(b"extra")
    before = {p.name: p.read_bytes() for p in sealed.parent.iterdir()}
    with pytest.raises(ValueError, match="missing entries|evidence differs"):
        _submit(tmp_path, data, consent=True)
    assert before == {p.name: p.read_bytes() for p in sealed.parent.iterdir()}


def test_cli_recovers_checks_and_keeps_the_original_ledger(
    tmp_path, fixture, monkeypatch
):
    fixture[2]["purpose"] = fixture[4]["purpose"] = "confirmation"
    data = packet(tmp_path, fixture)
    receipt, book, binding, _, _ = data
    votes, votes_sha = _submission(tmp_path, data, True)
    root = tmp_path / "evidence"
    root.mkdir()
    destination = root / "initial.json"
    args = [
        "formal_cli",
        "visual-votes",
        "--packet",
        str(book),
        "--binding",
        str(binding),
        "--votes",
        str(votes),
        "--evidence-root",
        str(root),
        "--binding-sha",
        receipt["binding_sha256"],
        "--votes-sha",
        votes_sha,
        "--reviewer",
        "independent-1",
        "--checks-output",
        str(destination),
    ]
    monkeypatch.setattr(sys, "argv", args)

    def interrupted(source, target):
        raise OSError("interrupted before ledger publication")

    with monkeypatch.context() as patch:
        patch.setattr(formal_cli.os, "link", interrupted)
        with pytest.raises(OSError, match="ledger publication"):
            formal_cli.main()
    assert not destination.exists() and (root / ("visual-" + votes_sha)).is_dir()
    formal_cli.main()
    initial = destination.read_bytes()
    formal_cli.main()
    assert destination.read_bytes() == initial

    inside_proof = root / ("VISUAL-" + votes_sha.upper()) / "extra.json"
    monkeypatch.setattr(sys, "argv", [*args[:-1], str(inside_proof)])
    with pytest.raises(ValueError, match="outside sealed visual submissions"):
        formal_cli.main()
    assert not inside_proof.exists()

    required = runner.digest("signed requirements")
    monkeypatch.setattr(sys, "argv", [*args, "--requirements-sha", required])
    with pytest.raises(ValueError, match="ledger differs"):
        formal_cli.main()
    assert destination.read_bytes() == initial
    pinned = root / "pinned.json"
    monkeypatch.setattr(
        sys, "argv", [*args[:-1], str(pinned), "--requirements-sha", required]
    )
    formal_cli.main()
    assert json.loads(pinned.read_bytes()) == {
        **json.loads(initial),
        "requirements_sha256": required,
    }


def test_only_independent_explicit_votes_become_scoped_evidence(tmp_path, fixture):
    data = packet(tmp_path, fixture)
    assert _submit(tmp_path, data, consent=False)["checks"] == []
    ledger = _submit(tmp_path, data, consent=True)
    assert len(ledger["checks"]) == 1
    row = ledger["checks"][0]
    assert row["dimension"] == "visual" and row["status"] == "pass"
    assert row["scope_evidence"] is not None
    formal_endpoint._check_proof_files(tmp_path / "evidence", None, ledger)
    report = formal_endpoint.adjudicate(
        fixture[2],
        fixture[3],
        run_sha256=fixture[4]["run_sha256"],
        reviews=ledger,
        estimate_interval=False,
    )
    assert report["delivery_count_bounds"]["L4"]["final"] == [0, 2]


def test_checkpoints_can_be_reviewed_separately_without_reuse(tmp_path, fixture):
    data = packet(tmp_path, fixture, separate_checkpoints=True)
    receipt, _, _, _, private = data
    assert receipt["tickets"] == receipt["checkpoints_covered"] == 4
    assert all(len(row["targets"]) == 1 for row in private["bindings"].values())
    ledger = _submit(tmp_path, data, consent=False)
    assert len(ledger["checks"]) == 1
    assert ledger["checks"][0]["scope_evidence"] is None


def test_review_image_change_cannot_create_evidence(tmp_path, fixture):
    data = packet(tmp_path, fixture)
    _, root, _, public, _ = data
    (root / public["items"][0]["image"]).write_bytes(b"altered")
    with pytest.raises(ValueError, match="frozen packet"):
        _submit(tmp_path, data, consent=True)


def test_formal_export_keeps_capture_and_subject_private(tmp_path, fixture):
    _, _, plan, _, captures = fixture
    plan["purpose"] = captures["purpose"] = "confirmation"
    captures["plan_sha256"] = runner.digest(plan)
    packet_data = packet(tmp_path, fixture)
    ledger = _submit(tmp_path, packet_data, consent=True)
    row = ledger["checks"][0]
    public, private = packet_data[3:5]
    recorded = json.loads((tmp_path / "evidence" / row["evidence"]["ref"]).read_bytes())
    assert recorded["capture_manifest_sha256"] == private["capture_manifest_sha256"]
    assert recorded["capture_subject"] == {
        key: row[key] for key in formal_endpoint.SUBJECT_FIELDS
    }
    originals = (tmp_path / "evidence" / row["evidence"]["ref"]).parent
    assert (originals / "packet-manifest.json").read_bytes() == (
        packet_data[1] / "manifest.json"
    ).read_bytes()
    assert (originals / "binding.json").read_bytes() == packet_data[2].read_bytes()
    assert (originals / "submission.json").read_bytes() == (
        tmp_path / "votes-True.json"
    ).read_bytes()
    assert private["capture_manifest_sha256"] not in json.dumps(public)
    assert "capture_subject" not in json.dumps(public)


@pytest.mark.parametrize("wrong", ["source_sha256", "artifact_sha256", "missing"])
def test_capture_manifest_must_match_every_assigned_slot(tmp_path, fixture, wrong):
    records = fixture[4]["rows"]
    if wrong == "missing":
        records.pop()
    else:
        records[0][wrong] = runner.digest("different")
    with pytest.raises(ValueError, match="checkpoint"):
        packet(tmp_path, fixture)
    assert not (tmp_path / "packet").exists()


def test_sealed_capture_to_blind_votes_and_endpoint(tmp_path, registered):
    captures, execute, pins = registered
    run, evidence = tmp_path / "run", tmp_path / "evidence"
    summary = execute()
    packet_root = tmp_path / "packet"
    binding = tmp_path / "private-binding.json"
    issued = formal_visual.build_packet(
        run,
        captures,
        packet_root,
        binding,
        plan_sha256=pins["plan_sha256"],
        run_sha256=pins["run_sha256"],
        capture_manifest_sha256=summary["manifest_sha256"],
    )
    assert issued["checkpoints_covered"] == 24
    assert 2 <= issued["tickets"] < 24
    public = json.loads((packet_root / "manifest.json").read_bytes())
    ledger = _submit(
        tmp_path, (issued, packet_root, binding, public, None), consent=True
    )
    path = evidence / "visual.json"
    raw = transport.wire(ledger)
    path.write_bytes(raw)
    report = formal_endpoint.load_registered_adjudication(
        run,
        plan_sha256=pins["plan_sha256"],
        run_sha256=pins["run_sha256"],
        evidence_root=evidence,
        reviews=(path, transport.sha(raw)),
        estimate_interval=False,
    )
    assert report["execution_verified"] and report["evidence_verified"]
    assert report["pairs"]["assigned_cases"] == 2
    assert report["comparisons_status"] == "awaiting_independent_review"
