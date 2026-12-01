"""Probe the scheduled-release gate with local synthetic inputs and resources."""

import json
from collections import Counter
from types import SimpleNamespace

import pytest
from six_arms.fair_confirmation import formal_prepare, runner
from six_arms.fair_confirmation.test_cohort import (
    ATTESTED,
    FREEZE,
    put_case,
    write_json,
)
from six_arms.harness_v2 import trial
from six_arms.t06_preflight import query_fingerprint, sha256


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / "inputs"
    rows = [
        put_case(root, 1, query="合成题，查看活动一"),
        put_case(root, 2, query="合成题，查看活动二"),
    ]
    attestation = {
        "custodian_id": "custody-fixture",
        "attested_at_utc": ATTESTED,
        "independent_custody": True,
        "no_prior_developer_or_model_exposure": True,
        "family_ids_reconciled_with_history": True,
        "history_covers_declared_runs": True,
        "answers_kept_separate": True,
    }
    intake = {
        "schema": "six-arm-cohort-intake-v1",
        "evidence_kind": "synthetic",
        "attestation": attestation,
        "cases": rows,
    }
    history_file = tmp_path / "history.json"
    history = {
        "schema": "six-arm-cohort-history-v1",
        "runs": [
            {
                "run_id": "earlier",
                "cases": [
                    {
                        "family_id": "historical-family",
                        "query_fingerprint": query_fingerprint("历史合成题"),
                        "request_sha256": sha256(b"earlier request"),
                        "snapshot_sha256": sha256(b"earlier snapshot"),
                        "actions_sha256": sha256(b"earlier actions"),
                    },
                ],
            },
        ],
    }
    resource = tmp_path / "resource"
    resource.write_bytes(b"synthetic measurement resource")
    dependency = SimpleNamespace(__file__=trial.__file__)
    native = SimpleNamespace(
        __file__=trial.__file__,
        fidelity=dependency,
        dependency_files=lambda: {"font": resource},
    )
    engine = SimpleNamespace(
        trial=trial,
        model=dependency,
        program=SimpleNamespace(__file__=trial.__file__, EASY=trial.UPSTREAM),
        native=native,
        evidence=dependency,
    )
    return SimpleNamespace(
        root=root,
        rows=rows,
        intake=intake,
        history_file=history_file,
        history=history,
        release_file=tmp_path / "release.json",
        engine=engine,
        resource=resource,
    )


def release(bundle, purpose, **overrides):
    data = {
        "schema": "six-arm-confirmation-release-v1",
        "purpose": purpose,
        "implementation_sha256": formal_prepare.implementation_signature(bundle.engine),
        "implementation_frozen_at_utc": FREEZE,
        "execution_root_sha256": (
            formal_prepare.execution_root_signature(
                bundle.release_file.parent / "official-run"
            )
            if purpose == "confirmation"
            else None
        ),
        "intake_sha256": write_json(bundle.root / "intake.json", bundle.intake),
        "history_sha256": write_json(bundle.history_file, bundle.history),
        "expected_cases": len(bundle.rows),
        "expected_history_run_ids": ["earlier"],
    }
    return write_json(bundle.release_file, data | overrides)


def prepare(bundle, pin):
    return formal_prepare.prepare(
        bundle.engine,
        bundle.root,
        bundle.history_file,
        bundle.release_file,
        release_sha256=pin,
    )


def load(bundle, release_pin, plan_pin, *, rehearsal=False):
    return formal_prepare.load_registered_queue(
        bundle.engine,
        bundle.root,
        bundle.history_file,
        bundle.release_file,
        release_sha256=release_pin,
        plan_sha256=plan_pin,
        rehearsal=rehearsal,
    )


def test_rehearsal_stays_private_balanced_and_same_source(bundle):
    pin = release(bundle, "rehearsal")
    receipt, plan = prepare(bundle, pin)
    assert receipt["status"] == "synthetic_only"
    assert receipt["seats"] == 12
    assert receipt["plan_sha256"] == runner.digest(plan)
    assert "case-1" not in json.dumps(receipt)
    assert "new-family" not in json.dumps(receipt)
    assert Counter(arm for _, arm in plan["queue"]) == dict.fromkeys(runner.ARMS, 2)
    assert receipt["order_design"]["balance"]["all"]["L4_before_L5"] == 1
    with pytest.raises(ValueError, match="No eligible queue"):
        load(bundle, pin, receipt["plan_sha256"])
    regenerated, sources = load(bundle, pin, receipt["plan_sha256"], rehearsal=True)
    assert regenerated == plan
    for case, source in sources.items():
        assert plan["roster"][case]["source_sha256"] == runner.digest(source)
        for index in range(6):
            assert plan["queue"][index][1] != plan["queue"][index + 6][1]
        assert Counter(
            arm for seat, arm in plan["queue"] if seat == case
        ) == dict.fromkeys(runner.ARMS, 1)
        assert source["candidate_actions"][0]["handler"]["args"]["id"] == {
            "path": "/data/events/0/id"
        }


def test_synthetic_releases_cannot_claim_confirmation(bundle):
    receipt, plan = prepare(bundle, release(bundle, "confirmation"))
    assert receipt["status"] == "rejected_release_purpose"
    assert plan is None
    assert receipt["seats"] == 0 and receipt["plan_sha256"] is None


def test_intake_diagnosis_never_schedules_even_when_the_packet_is_clean(bundle):
    pin = release(bundle, "rehearsal")
    receipt, plan = formal_prepare.prepare(
        bundle.engine,
        bundle.root,
        bundle.history_file,
        bundle.release_file,
        release_sha256=pin,
        diagnose=True,
    )
    assert receipt["status"] == "synthetic_only"
    assert receipt["input_issues"] == []
    assert receipt["cases_with_verified_inputs"] == 2
    assert plan is receipt["plan_sha256"] is None and receipt["seats"] == 0


def test_conditional_confirmation_requires_release_and_custody(bundle):
    # The fixtures stay synthetic, even while probing the real-capture schema branch.
    bundle.intake["evidence_kind"] = "actual_capture"
    for row in bundle.rows:
        folder = bundle.root / "cases" / row["case_id"]
        snapshot_file = folder / "snapshot.json"
        snapshot = json.loads(snapshot_file.read_bytes()) | {
            "source_kind": "actual_capture"
        }
        row["snapshot_sha256"] = write_json(snapshot_file, snapshot)
        actions_file = folder / "actions.json"
        actions = json.loads(actions_file.read_bytes()) | {
            "snapshot_sha256": row["snapshot_sha256"]
        }
        row["actions_sha256"] = write_json(actions_file, actions)
    pin = release(bundle, "confirmation")
    receipt, plan = prepare(bundle, pin)
    assert receipt["status"] == "conditional_on_custodian_attestation"
    assert plan["purpose"] == "confirmation"
    assert (
        plan["provider"]["workers"] == plan["provider"]["max_attempts_per_stage"] == 1
    )
    assert plan["execution_root_sha256"] == formal_prepare.execution_root_signature(
        bundle.release_file.parent / "official-run"
    )
    assert load(bundle, pin, receipt["plan_sha256"])[0] == plan
    with pytest.raises(ValueError, match="No eligible queue"):
        load(bundle, pin, receipt["plan_sha256"], rehearsal=True)
    bundle.intake["attestation"]["independent_custody"] = False
    with pytest.raises(ValueError, match="Incomplete independent custody"):
        prepare(bundle, release(bundle, "confirmation"))


def test_rejects_known_overlap_without_producing_partial_queue(bundle):
    bundle.history["runs"][0]["cases"][0]["family_id"] = bundle.rows[0]["family_id"]
    receipt, plan = prepare(bundle, release(bundle, "rehearsal"))
    assert receipt["status"] == "rejected_known_overlap"
    assert receipt["known_overlaps"][0]["matches"] == ["family_id"]
    assert plan is None


def test_unresolved_history_family_cannot_be_released(bundle):
    bundle.history["runs"][0]["cases"][0]["family_id"] = None
    receipt, plan = prepare(bundle, release(bundle, "rehearsal"))
    assert receipt["status"] == "incomplete_history_family_coverage"
    assert receipt["seats"] == 0 and plan is None


def test_loader_reverifies_frozen_input_and_plan(bundle):
    pin = release(bundle, "rehearsal")
    receipt, _ = prepare(bundle, pin)
    with pytest.raises(ValueError, match="No eligible queue"):
        load(bundle, pin, sha256(b"separate plan"), rehearsal=True)
    (bundle.root / "cases" / "case-1" / "snapshot.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Invalid registered input"):
        load(bundle, pin, receipt["plan_sha256"], rehearsal=True)


def test_rejects_digest_drift_after_release(bundle):
    pin = release(bundle, "rehearsal")
    with pytest.raises(ValueError, match="Registered digest mismatch"):
        prepare(bundle, sha256(b"wrong release pin"))
    bundle.resource.write_bytes(b"changed after freeze")
    with pytest.raises(ValueError, match="Runner implementation differs"):
        prepare(bundle, pin)


def test_rejects_unregistered_seat_count_and_release_paths(bundle):
    pin = release(bundle, "rehearsal", expected_cases=3)
    with pytest.raises(ValueError, match="registered case count"):
        prepare(bundle, pin)
    bundle.release_file = bundle.root / "release.json"
    pin = release(bundle, "rehearsal")
    with pytest.raises(ValueError, match="must be separate"):
        prepare(bundle, pin)


def test_confirmation_requires_execution_root_binding(bundle):
    with pytest.raises(ValueError, match="pinned execution root"):
        prepare(bundle, release(bundle, "confirmation", execution_root_sha256=None))
