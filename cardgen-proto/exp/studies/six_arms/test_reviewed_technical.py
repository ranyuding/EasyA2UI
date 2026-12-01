"""Exercise the original score intake using only synthetic custody evidence."""

from copy import deepcopy

import pytest
from six_arms import reviewed_delivery
from six_arms import reviewed_technical as review
from six_arms.fixed_content_repeats import canonical, digest
from six_arms.preregistered.endpoint import assess
from six_arms.reviewed_delivery_with_supplements import prior_ballots, publish_snapshot


@pytest.fixture
def archived(tmp_path):
    batch = tmp_path / "batch"
    batch.mkdir()
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    artifact, screenshot = b"synthetic original", b"synthetic capture"
    (batch / "original.jsonl").write_bytes(artifact)
    (batch / "original.png").write_bytes(screenshot)
    receipt = b"synthetic capture receipt"
    (batch / "capture.json").write_bytes(receipt)
    for name in ("scope", "trace", "binding"):
        (evidence / f"{name}.txt").write_bytes(f"synthetic {name}".encode())
    entry = {
        "task_id": "synthetic-one",
        "arm": "L4",
        "checkpoint": "raw_first",
        "input_sha256": "a" * 64,
        "artifact_sha256": digest(artifact),
        "screenshot_sha256": digest(screenshot),
    }
    seat = tuple(entry[k] for k in review.SUBJECT[:3])
    row = {
        **entry,
        "provenance": {
            "artifact_ref": "original.jsonl",
            "capture": {
                "screenshot_ref": "original.png",
                "screenshot_sha256": digest(screenshot),
                "artifact_sha256": digest(artifact),
                "proof_ref": "capture.json",
                "proof_sha256": digest(receipt),
            },
        },
        "execution": {"status": "native_captured", "evidence_ref": "synthetic"},
        "primary_evidence": {},
    }

    def ref(name):
        file = evidence / f"{name}.txt"
        return {"file": file.name, "sha256": digest(file.read_bytes())}

    real_shape = {
        **entry,
        "item": "actual_action_destinations",
        "status": "fail",
        "kind": "native_action_trace",
        "reason": "synthetic same-seat failure",
        "scope": ref("scope"),
        "trace": ref("trace"),
    }

    def ledger(*rows):
        raw = canonical(
            {
                "schema": review.SCHEMA,
                "observations_sha256": review.GRIDS["original"][1],
                "rows": rows,
            }
        )
        file = evidence / "ledger.json"
        file.write_bytes(raw)
        return file, digest(raw)

    return batch, row, {seat: row}, real_shape, ledger


def test_only_an_explicit_whole_dimension_scope_can_exempt_both_action_items(archived):
    batch, row, grid, entry, ledger = archived
    assert (
        assess(row)["primary"]["checks"]["actual_action_destinations"]["status"]
        == "unknown"
    )
    scope = {
        **entry,
        "item": "actions",
        "status": "not_applicable",
        "trace": None,
        "kind": "frozen_applicability",
    }
    _, additions = review.apply(batch, grid, *ledger(scope))
    assert additions == {
        "registered_action_payloads": 1,
        "actual_action_destinations": 1,
    }
    checks = assess(row)["primary"]["checks"]
    assert checks["registered_action_payloads"]["status"] == "not_applicable"
    assert checks["actual_action_destinations"]["status"] == "not_applicable"
    assert checks["binding_fidelity"]["status"] == "unknown"


@pytest.mark.parametrize(
    "fault",
    [
        "stage",
        "digest",
        "untrusted_kind",
        "traversal",
        "conflict",
        "copy_trace",
        "capture",
    ],
)
def test_rejects_bad_evidence_before_applying_any_of_the_ledger(archived, fault):
    batch, row, grid, entry, ledger = archived
    good = {
        **entry,
        "item": "binding_fidelity",
        "status": "pass",
        "kind": "native_same_mount_binding_trace",
        "trace": {"file": "binding.txt", "sha256": digest(b"synthetic binding")},
    }
    wrong = deepcopy(entry)
    if fault == "stage":
        wrong["checkpoint"] = "after_common_repair"
    elif fault == "digest":
        wrong["trace"]["sha256"] = "0" * 64
    elif fault == "untrusted_kind":
        good["kind"] = "offline_mutation"
    elif fault == "traversal":
        wrong["scope"]["file"] = "../evidence/scope.txt"
    elif fault == "copy_trace":
        wrong["trace"] = good["trace"]
    elif fault == "capture":
        (batch / "capture.json").write_bytes(b"not the frozen capture")
    else:
        row["primary_evidence"]["actual_action_destinations"] = {"status": "pass"}
    before = deepcopy(row)
    with pytest.raises(ValueError):
        review.apply(batch, grid, *ledger(good, wrong))
    assert row == before


def test_eval_reaches_original_scoring_and_does_not_replace_registered_payload_receipts(
    archived, monkeypatch
):
    batch, row, _, entry, ledger = archived
    item = "registered_action_payloads"
    original = {
        "status": "pass",
        "evidence_ref": "original registry audit",
        "source_kind": item,
    }
    row["primary_evidence"][item] = original.copy()
    registered = {
        **entry,
        "item": item,
        "status": "pass",
        "kind": "registry_payload_audit",
        "trace": {"file": "binding.txt", "sha256": digest(b"synthetic binding")},
    }
    monkeypatch.setattr(reviewed_delivery.replay, "load_rows", lambda *args: [row])

    def score(root, rows):
        (evaluated,) = rows
        assert evaluated["primary_evidence"][item] == original
        return {"primary": assess(evaluated)["primary"]}

    monkeypatch.setattr(reviewed_delivery.replay, "score_observations", score)
    report, audit = reviewed_delivery.evaluate(
        batch, (), reviewers={}, technical_ledger=ledger(registered, entry)
    )
    assert report["technical_items_added"] == {"actual_action_destinations": 1}
    assert [a["applied"] for a in audit] == [False, True]
    assert report["primary"]["status"] == "fail"


def test_prior_ballots_replays_only_verified_original_subjects(archived):
    batch, _, grid, entry, _ = archived
    subject = {key: entry[key] for key in reviewed_delivery.SUBJECT}
    vote = {
        **subject,
        "item": "readable_text",
        "role": "visual_1",
        "status": "pass",
        "reviewer": "example",
        "source_sha256": "c" * 64,
        "note": "synthetic",
    }
    audit, _ = reviewed_delivery.reconciled_rows(
        grid, [vote], {"visual_1": "example"}, (), ()
    )
    file = batch.parent / "audit.private.json"
    raw = canonical(audit)
    file.write_bytes(raw)
    assert prior_ballots(file, digest(raw)) == ([vote], {"visual_1": "example"}, [], [])
    audit[0]["originals"][0]["arm"] = "L5"
    raw = canonical(audit)
    file.write_bytes(raw)
    with pytest.raises(ValueError, match="ballot subject"):
        prior_ballots(file, digest(raw))


def test_snapshot_is_completed_before_publishing_and_keeps_prior_bytes(
    tmp_path, monkeypatch
):
    import os

    target = tmp_path / "score.private.json"
    value = {"ballot_audit_sha256": "a" * 64}

    def interrupt(source, output):
        raise OSError("synthetic interrupted publish")

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            publish_snapshot(target, value)
    assert not target.exists()
    publish_snapshot(target, value)
    publish_snapshot(target, value)
    with pytest.raises(ValueError, match="snapshot differs"):
        publish_snapshot(target, {"ballot_audit_sha256": "b" * 64})
    assert target.read_bytes() == canonical(value) + b"\n"
