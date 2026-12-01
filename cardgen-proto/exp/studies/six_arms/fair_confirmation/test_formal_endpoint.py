"""Synthetic evidence commitments and custody checks for confirmation endpoints."""

import json
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PIL import Image
from six_arms.fair_confirmation import (
    formal_capture,
    formal_execute,
    formal_prepare,
    formal_visual,
    formal_visual_resolution,
    runner,
    test_formal_prepare,
)
from six_arms.fair_confirmation import formal_endpoint as endpoint
from six_arms.fair_confirmation.runner import ARMS, digest
from six_arms.fair_confirmation.test_formal_prepare import prepare, release
from six_arms.portable_layout_engine import LayoutEngine
from six_arms.t06_preflight import sha256

CASE = "private-case-a"
OTHER = "private-case-b"
SOURCE = "1" * 64
RUN = "2" * 64
NATIVE = [{"operation": "control", "styles": {"color": "blue", "height": 20}}]
WIRE = LayoutEngine._native_wire(NATIVE, "\r\n")
ARTIFACT = sha256(WIRE)
bundle = test_formal_prepare.bundle


@pytest.fixture()
def plan():
    return {
        "schema": "six-arm-confirmation-private-plan-v1",
        "purpose": "rehearsal",
        "armlist": list(ARMS),
        "roster": {
            CASE: {"group": "a", "source_sha256": SOURCE},
            OTHER: {"group": "b", "source_sha256": SOURCE},
        },
        "queue": [[case, arm] for case in (CASE, OTHER) for arm in ARMS],
    }


def result(arm, **changes):
    return {
        "arm": arm,
        "source_sha256": SOURCE,
        "status": "accepted",
        "timing_status": "continuous",
        "first_native": deepcopy(NATIVE),
        "final_native": WIRE.decode(),
        "first_native_sha256": ARTIFACT,
        "final_native_sha256": ARTIFACT,
        "first_technical": True,
        "final_technical": True,
        "generation_ms": 40,
        "common_exit_ms": 2,
        "exit": {},
        "stages": [],
        **changes,
    }


def proof(name, kind):
    return {"ref": name, "kind": kind, "sha256": sha256(name.encode())}


def requirements(plan, *, required_actions=(), required_bindings=(), case=CASE):
    return {
        "schema": endpoint.REQUIREMENTS_SCHEMA,
        "plan_sha256": digest(plan),
        "cases": {
            case: {
                "source_sha256": SOURCE,
                "facts": {
                    "required_ids": ["balance", "currency"],
                    "evidence": proof("independent.txt", "independent_requirements"),
                },
                "actions": {
                    "required_ids": list(required_actions),
                    "evidence": proof("independent.txt", "independent_requirements"),
                },
                "bindings": {
                    "required_ids": list(required_bindings),
                    "evidence": proof("independent.txt", "independent_requirements"),
                },
            }
        },
    }


def review(dimension, item=None, *, status="pass", kind=None):
    return {
        "case_id": CASE,
        "source_sha256": SOURCE,
        "artifact_sha256": ARTIFACT,
        "targets": [{"arm": "L4", "checkpoint": "final"}],
        "dimension": dimension,
        "item": item,
        "status": status,
        "evidence": proof(
            f"{dimension}-{item}.txt",
            kind
            or (
                "native_frame_with_trusted_values"
                if dimension == "native_frame"
                else "native_action_trace"
                if dimension == "actions"
                else "independent_review"
            ),
        ),
        "scope_evidence": None,
    }


def ledger(plan, req, checks, **changes):
    return {
        "schema": endpoint.REVIEWS_SCHEMA,
        "plan_sha256": digest(plan),
        "run_sha256": RUN,
        "requirements_sha256": digest(req) if req else None,
        "checks": checks,
        **changes,
    }


def full_reviews():
    return [
        review("facts", "balance"),
        review("facts", "currency"),
        review("native_frame"),
        review("visual"),
    ]


def adjudicate(plan, rows, req=None, grades=None):
    return endpoint.adjudicate(
        plan,
        rows,
        run_sha256=RUN,
        requirements=req,
        reviews=ledger(plan, req, grades) if grades is not None else None,
        estimate_interval=False,
    )


def test_all_assigned_cases_and_matched_time_keep_missing_in_denominator(plan):
    early = result(
        "L5",
        status="stage_rejected",
        failed_stage="geometry",
        first_native=None,
        final_native=None,
        first_technical=False,
        final_technical=False,
        first_native_sha256=None,
        final_native_sha256=None,
        generation_ms=21,
        common_exit_ms=None,
    )
    early.pop("exit")
    interrupted = {
        **early,
        "arm": "L6",
        "status": "transport_unconfirmed",
        "first_technical": None,
        "final_technical": None,
    }
    report = adjudicate(
        plan, [(CASE, result("L4")), (CASE, early), (CASE, interrupted)]
    )
    assert report["pairs"]["assigned_cases"] == 2
    assert report["delivery_count_bounds"]["L4"]["final"] == [0, 2]
    assert report["delivery_count_bounds"]["L5"]["final"] == [0, 1]
    assert report["delivery_count_bounds"]["L6"]["final"] == [0, 2]
    assert report["pairs"]["adjacent"]["L4/L5"]["final_delivery"][
        "right_minus_left"
    ] == [-2, 1]
    assert report["terminal_wall_ms"]["L6"]["observed"] == 0
    assert report["terminal_wall_ms"]["L4"]["p50_ms"] == 42
    assert report["terminal_wall_ms_right_minus_left"]["L4/L5"]["p50_ms"] == -21
    assert report["terminal_wall_ms_right_minus_left"]["L4/L5"]["observed"] == 1
    assert CASE not in json.dumps(report) and OTHER not in json.dumps(report)
    assert not report["execution_verified"]


def test_full_delivery_requires_every_independent_item_and_explicit_exemption(plan):
    rows = [(CASE, result("L4"))]
    req = requirements(plan)
    grades = full_reviews()
    report = adjudicate(plan, rows, req, grades)
    assert report["delivery_count_bounds"]["L4"] == {"first": [0, 2], "final": [1, 2]}
    assert report["dimensions"]["L4"]["final"]["actions"] == {
        "unknown": 1,
        "not_applicable": 1,
    }

    assert adjudicate(plan, rows, req, grades[1:])["delivery_count_bounds"]["L4"][
        "final"
    ] == [0, 2]
    req["cases"][CASE].pop("actions")
    assert adjudicate(plan, rows, req, grades)["delivery_count_bounds"]["L4"][
        "final"
    ] == [0, 2]


def test_visible_card_does_not_verify_action_or_resolve_unknown_technical(plan):
    rows = [(CASE, result("L4", final_technical=None))]
    req = requirements(plan, required_actions=["view"])
    grades = full_reviews()
    positive = review("actions", "view")
    assert adjudicate(plan, rows, req, grades + [positive])["delivery_count_bounds"][
        "L4"
    ]["final"] == [0, 2]
    rows = [(CASE, result("L4"))]
    negative = review("actions", "view", status="fail", kind="independent_adjudication")
    assert adjudicate(plan, rows, req, grades + [negative])["delivery_count_bounds"][
        "L4"
    ]["final"] == [0, 1]
    assert adjudicate(plan, rows, req, grades + [positive])["delivery_count_bounds"][
        "L4"
    ]["final"] == [1, 2]
    invalid = review("actions", "view", kind="independent_adjudication")
    with pytest.raises(ValueError, match="digest or kind"):
        adjudicate(plan, rows, req, grades + [invalid])


def test_native_trace_cannot_be_reused_for_two_required_actions(plan):
    req = requirements(plan, required_actions=["open-log", "open-settings"])
    first = review("actions", "open-log")
    second = review("actions", "open-settings")
    rows = [(CASE, result("L4"))]
    assert adjudicate(plan, rows, req, full_reviews() + [first, second])[
        "delivery_count_bounds"
    ]["L4"]["final"] == [1, 2]
    with pytest.raises(ValueError, match="reused outside"):
        adjudicate(
            plan,
            rows,
            req,
            full_reviews() + [first, {**second, "evidence": first["evidence"]}],
        )


def test_native_route_is_registered_only_for_the_named_action(plan):
    req = requirements(plan, required_actions=["open-log"])
    spec = {
        "handler": {"call": "openLog", "args": {"target": "example"}},
        "destination": {"bundle": "test.example.log", "marker": "Entry"},
    }
    actions = req["cases"][CASE]["actions"]
    actions["routes"] = {"open-log": spec}
    assert adjudicate(plan, [(CASE, result("L4"))], req)["delivery_count_bounds"]["L4"][
        "final"
    ] == [0, 2]
    actions["routes"] = {"other-action": spec}
    with pytest.raises(ValueError, match="independently required actions"):
        adjudicate(plan, [(CASE, result("L4"))], req)


def test_official_native_action_needs_the_scope_route_even_with_a_pinned_file(
    plan,
    tmp_path,
):
    req = requirements(plan, required_actions=["open-log"])
    record = review("actions", "open-log")
    for ref in (req["cases"][CASE]["actions"]["evidence"], record["evidence"]):
        (tmp_path / ref["ref"]).write_bytes(ref["ref"].encode())
    with pytest.raises(
        ValueError, match="independently registered required action route"
    ):
        endpoint._check_proof_files(
            tmp_path,
            req,
            ledger(plan, req, [record]),
            captures=(tmp_path, "c" * 64, {}),
        )


def test_binding_scope_and_same_mount_grade_are_distinct_from_first_frame(plan):
    rows = [(CASE, result("L4"))]
    req = requirements(plan, required_bindings=["/data/balance"])
    grades = full_reviews()
    missing = adjudicate(plan, rows, req, grades)
    assert missing["delivery_count_bounds"]["L4"]["final"] == [0, 2]
    assert missing["dimensions"]["L4"]["final"]["bindings"] == {"unknown": 2}

    update = review("bindings", "/data/balance", kind="native_same_mount_binding_trace")
    passed = adjudicate(plan, rows, req, grades + [update])
    assert passed["delivery_count_bounds"]["L4"]["final"] == [1, 2]
    failure = adjudicate(plan, rows, req, grades + [{**update, "status": "fail"}])
    assert failure["delivery_count_bounds"]["L4"]["final"] == [0, 1]
    with pytest.raises(ValueError, match="digest or kind"):
        first_frame = review(
            "bindings", "/data/balance", kind="native_frame_with_trusted_values"
        )
        adjudicate(plan, rows, req, grades + [first_frame])

    del req["cases"][CASE]["bindings"]
    unspecified = adjudicate(plan, rows, req, grades)
    assert unspecified["delivery_count_bounds"]["L4"]["final"] == [0, 2]
    req["schema"] = "six-arm-confirmation-requirements-v1"
    with pytest.raises(ValueError, match="Requirements do not belong"):
        adjudicate(plan, rows, req, grades)


def test_confirmed_omission_fails_even_if_first_frame_has_the_same_literal(plan):
    surface = "test"
    final = LayoutEngine._native_wire(
        [
            {"createSurface": {"surfaceId": surface}},
            {
                "updateComponents": {
                    "surfaceId": surface,
                    "root": "label",
                    "components": [
                        {"id": "label", "component": "Text", "content": "10%"},
                    ],
                }
            },
            {
                "updateDataModel": {
                    "surfaceId": surface,
                    "path": "/",
                    "value": {"balance": "10%"},
                }
            },
        ],
        "\r\n",
    )
    artifact_sha = sha256(final)
    rows = [
        (
            CASE,
            result("L4", final_native=final.decode(), final_native_sha256=artifact_sha),
        )
    ]
    req = requirements(plan, required_bindings=["/balance"])
    report = adjudicate(plan, rows, req)
    assert report["dimensions"]["L4"]["final"]["bindings"] == {"fail": 1, "unknown": 1}
    assert report["missing_required_binding_references"] == 1
    passing = review("bindings", "/balance", kind="native_same_mount_binding_trace")
    with pytest.raises(ValueError, match="missing artifact reference"):
        adjudicate(plan, rows, req, [{**passing, "artifact_sha256": artifact_sha}])


@pytest.mark.parametrize(
    "key,value",
    [("source_sha256", "a" * 64), ("artifact_sha256", "b" * 64), ("case_id", OTHER)],
)
def test_review_rejects_a_different_source_or_artifact(plan, key, value):
    unrelated = review("visual")
    unrelated[key] = value
    with pytest.raises(ValueError, match="subject|artifact"):
        adjudicate(plan, [(CASE, result("L4"))], requirements(plan), [unrelated])


def test_artifact_commitment_and_precomputed_delivery_cannot_be_substituted(plan):
    tampered = result("L4", final_native=WIRE.decode().replace("blue", "cyan"))
    with pytest.raises(ValueError, match="artifact bytes"):
        adjudicate(plan, [(CASE, tampered)])
    with pytest.raises(ValueError, match="must not contain delivery"):
        adjudicate(plan, [(CASE, result("L4", first_delivery=True))])


def test_evidence_reuse_requires_exact_bytes_and_one_independent_scope(plan):
    forms = [(CASE, result("L4")), (CASE, result("L5")), (OTHER, result("L4"))]
    original = review("visual")
    copied = {**original, "case_id": OTHER}
    with pytest.raises(ValueError, match="reused outside"):
        adjudicate(plan, forms, grades=[original, copied])

    twin = {"arm": "L5", "checkpoint": "first"}
    both = {**original, "targets": [*original["targets"], twin]}
    with pytest.raises(ValueError, match="Unexpected fields"):
        adjudicate(plan, forms, grades=[both])
    both["scope_evidence"] = proof("reuse.json", "independent_scope_adjudication")
    report = adjudicate(plan, forms, grades=[both])
    assert report["dimensions"]["L4"]["final"]["visual"]["pass"] == 1
    assert report["dimensions"]["L5"]["first"]["visual"]["pass"] == 1

    wrong_wire = b'{"operation":"different"}\r\n'
    forms[1] = (
        CASE,
        result(
            "L5",
            first_native=wrong_wire.decode(),
            first_native_sha256=sha256(wrong_wire),
        ),
    )
    with pytest.raises(ValueError, match="checkpoint artifact"):
        adjudicate(plan, forms, grades=[both])


def test_registered_loader_checks_proof_files_and_real_scope(
    tmp_path, monkeypatch, plan
):
    run, evidence = tmp_path / "generated", tmp_path / "independent"
    run.mkdir()
    evidence.mkdir()
    plan["evaluation_sha256"] = formal_prepare.evaluation_signature()
    pid = digest(plan)
    rows = [(CASE, result("L4")), (CASE, result("L5"))]

    def read_completed(directory, plan_sha256, *, run_sha256, include_cache):
        assert (directory, plan_sha256, run_sha256) == (run, pid, RUN)
        assert include_cache
        return {"plan": plan, "transport_origin": "synthetic"}, rows, {}

    monkeypatch.setitem(
        sys.modules,
        endpoint.__package__ + ".formal_execute",
        SimpleNamespace(read_completed=read_completed),
    )

    req, grades = requirements(plan), full_reviews()
    for dim in endpoint.REQUIREMENTS:
        ref = req["cases"][CASE][dim]["evidence"]["ref"]
        (evidence / ref).write_text(ref, encoding="utf-8")
    for item in grades:
        ref = item["evidence"]["ref"]
        (evidence / ref).write_text(ref, encoding="utf-8")
    dual = grades[-1]
    dual["targets"].append({"arm": "L5", "checkpoint": "first"})
    scope = {
        "schema": endpoint.SCOPE_SCHEMA,
        "plan_sha256": pid,
        "run_sha256": RUN,
        **{k: dual[k] for k in endpoint.SUBJECT_FIELDS},
        "evidence_sha256": dual["evidence"]["sha256"],
    }
    scope_bytes = json.dumps(scope).encode()
    (evidence / "reuse.json").write_bytes(scope_bytes)
    dual["scope_evidence"] = {
        "ref": "reuse.json",
        "kind": "independent_scope_adjudication",
        "sha256": sha256(scope_bytes),
    }

    def write(value, name):
        raw = json.dumps(value).encode()
        path = evidence / name
        path.write_bytes(raw)
        return path, sha256(raw)

    req_file = write(req, "requirements.json")
    reviews_file = write(ledger(plan, req, grades), "reviews.json")

    def run_endpoint(rev):
        return endpoint.load_registered_adjudication(
            run,
            plan_sha256=pid,
            run_sha256=RUN,
            evidence_root=evidence,
            requirements=req_file,
            reviews=rev,
            estimate_interval=False,
        )

    report = run_endpoint(reviews_file)
    assert report["execution_verified"] and report["evidence_verified"]
    assert report["comparisons"]["focus"]["state"] == "rehearsal_only"
    no_review = run_endpoint(None)
    assert no_review["comparisons"] is None
    assert no_review["comparisons_status"] == "awaiting_independent_review"
    corrupt_scope = json.dumps({**scope, "source_sha256": "3" * 64}).encode()
    (evidence / "reuse.json").write_bytes(corrupt_scope)
    with pytest.raises(ValueError, match="differs from the independent review ledger"):
        run_endpoint(reviews_file)
    dual["scope_evidence"]["sha256"] = sha256(corrupt_scope)
    updated = write(ledger(plan, req, grades), "reviews.json")
    with pytest.raises(ValueError, match="does not authorize"):
        run_endpoint(updated)


@pytest.mark.parametrize("pin", [None, "3" * 64])
def test_registered_loader_requires_the_frozen_evaluation(
    tmp_path, monkeypatch, plan, pin
):
    run, evidence = tmp_path / "run", tmp_path / "review"
    run.mkdir()
    evidence.mkdir()
    if pin is not None:
        plan["evaluation_sha256"] = pin
    monkeypatch.setitem(
        sys.modules,
        endpoint.__package__ + ".formal_execute",
        SimpleNamespace(
            read_completed=lambda *args, **kwargs: (
                {"plan": plan, "transport_origin": "synthetic"},
                [],
                {},
            )
        ),
    )
    with pytest.raises(ValueError, match="pre-registered freeze"):
        endpoint.load_registered_adjudication(
            run,
            plan_sha256=digest(plan),
            run_sha256=RUN,
            evidence_root=evidence,
        )


@pytest.fixture
def pinned_capture(tmp_path, monkeypatch, plan):
    plan["purpose"] = "confirmation"
    plan["evaluation_sha256"] = formal_prepare.evaluation_signature()
    plan_pin, capture_pin = digest(plan), "3" * 64
    run, evidence = tmp_path / "run", tmp_path / "evidence"
    capture_root = evidence / "captures"
    run.mkdir()
    capture_root.mkdir(parents=True)
    rows = [(case, result(arm)) for case, arm in plan["queue"]]
    capture_rows = [
        {
            "case_id": case,
            "arm": arm,
            "checkpoint": point,
            "source_sha256": SOURCE,
            "artifact_sha256": ARTIFACT,
            "status": "capture_failed",
        }
        for case, arm in plan["queue"]
        for point in endpoint.CHECKPOINTS
    ]
    observed = next(
        row
        for row in capture_rows
        if (row["case_id"], row["arm"], row["checkpoint"]) == (CASE, "L4", "final")
    )
    receipt = b"independently sealed native capture receipt"
    (capture_root / "receipt.json").write_bytes(receipt)
    screenshot = capture_root / "capture.png"
    Image.new("RGB", (4, 4), "navy").save(screenshot)
    observed.update(
        status="verified_capture",
        receipt_ref="receipt.json",
        receipt_sha256=sha256(receipt),
        native_text_state="all_control_text_matches",
        screenshot_ref=screenshot.name,
        screenshot_sha256=sha256(screenshot.read_bytes()),
        tree_sha256="5" * 64,
    )
    manifest = {
        "plan_sha256": plan_pin,
        "run_sha256": RUN,
        "purpose": "confirmation",
        "rows": capture_rows,
    }
    monkeypatch.setattr(
        formal_execute,
        "read_completed",
        lambda *args, **kwargs: (
            {"plan": plan, "transport_origin": "official_http"},
            rows,
            {},
        ),
    )

    def read_captures(path, *, manifest_sha256):
        assert (path, manifest_sha256) == (capture_root, capture_pin)
        return manifest

    monkeypatch.setattr(formal_capture, "read_captures", read_captures)
    native = review("native_frame")
    native["evidence"].update(
        ref="captures/receipt.json", sha256=observed["receipt_sha256"]
    )
    packet_root, binding = tmp_path / "packet", tmp_path / "binding.json"
    packet = formal_visual._publish(
        manifest,
        capture_root,
        packet_root,
        binding,
        capture_pin,
        separate_checkpoints=False,
    )
    (ticket,) = json.loads((packet_root / "manifest.json").read_bytes())["items"]
    submission = tmp_path / "submission.json"
    submission_raw = json.dumps(
        {
            "schema": formal_visual.VOTES_SCHEMA,
            "reviewer_id": "reviewer-a",
            "independent": True,
            "packet_sha256": packet["packet_sha256"],
            "votes": [
                {
                    "id": ticket["id"],
                    "status": "pass",
                    "reason": "",
                    "allow_exact_reuse": False,
                }
            ],
        }
    ).encode()
    submission.write_bytes(submission_raw)
    (visual,) = formal_visual.import_votes(
        packet_root,
        binding,
        submission,
        evidence,
        binding_sha256=packet["binding_sha256"],
        submission_sha256=sha256(submission_raw),
        reviewer_id="reviewer-a",
        requirements_sha256=None,
    )["checks"]
    vote_file = evidence / visual["evidence"]["ref"]
    vote = json.loads(vote_file.read_bytes())

    def collect_other_vote(*, reviewer="reviewer-b", status="pass"):
        other_packet, other_binding = (
            tmp_path / f"packet-{reviewer}",
            tmp_path / f"key-{reviewer}.json",
        )
        other = formal_visual._publish(
            manifest,
            capture_root,
            other_packet,
            other_binding,
            capture_pin,
            separate_checkpoints=False,
        )
        (entry,) = json.loads((other_packet / "manifest.json").read_bytes())["items"]
        submitted = tmp_path / f"response-{reviewer}.json"
        raw = json.dumps(
            {
                "schema": formal_visual.VOTES_SCHEMA,
                "reviewer_id": reviewer,
                "independent": True,
                "packet_sha256": other["packet_sha256"],
                "votes": [
                    {
                        "id": entry["id"],
                        "status": status,
                        "reason": "synthetic observation",
                        "allow_exact_reuse": False,
                    }
                ],
            }
        ).encode()
        submitted.write_bytes(raw)
        imported = formal_visual.import_votes(
            other_packet,
            other_binding,
            submitted,
            evidence,
            binding_sha256=other["binding_sha256"],
            submission_sha256=sha256(raw),
            reviewer_id=reviewer,
            requirements_sha256=None,
        )
        sealed = json.dumps(imported).encode()
        output = evidence / f"review-{reviewer}.json"
        output.write_bytes(sealed)
        return output, sha256(sealed)

    def adjudicate_captures(*, use_pin=True, extra=()):
        vote_bytes = json.dumps(vote).encode()
        vote_file.write_bytes(vote_bytes)
        visual["evidence"]["sha256"] = sha256(vote_bytes)
        review_bytes = json.dumps(ledger(plan, None, [native, visual])).encode()
        review_path = evidence / "reviews.json"
        review_path.write_bytes(review_bytes)
        return endpoint.load_registered_adjudication(
            run,
            plan_sha256=plan_pin,
            run_sha256=RUN,
            evidence_root=evidence,
            reviews=(review_path, sha256(review_bytes)),
            additional_reviews=extra,
            captures=(capture_root, capture_pin) if use_pin else None,
            estimate_interval=False,
        )

    return SimpleNamespace(
        run=adjudicate_captures,
        plan=plan,
        row=observed,
        native=native,
        vote=vote,
        vote_file=vote_file,
        manifest=manifest,
        pin=capture_pin,
        capture_root=capture_root,
        import_folder=vote_file.parent,
        collect_other_vote=collect_other_vote,
    )


def test_formal_native_and_visual_require_pinned_captures_and_keep_failed_slots(
    pinned_capture,
):
    with pytest.raises(ValueError, match="independently pinned capture manifest"):
        pinned_capture.run(use_pin=False)
    report = pinned_capture.run()
    assert report["capture_manifest_sha256"] == pinned_capture.pin
    assert report["dimensions"]["L4"]["first"]["native_frame"] == {"unknown": 2}
    assert report["dimensions"]["L4"]["final"]["native_frame"] == {
        "pass": 1,
        "unknown": 1,
    }
    assert report["dimensions"]["L4"]["final"]["visual"] == {"unknown": 2}
    assert report["visual_review_resolution"]["single_vote"] == 1
    assert report["delivery_count_bounds"]["L4"]["final"] == [0, 2]


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        ("pass", {"pass": 1, "unknown": 1}),
        ("fail", {"unknown": 2}),
    ],
)
def test_independent_visual_manifests_on_one_capture_follow_the_pair(
    pinned_capture, second, expected
):
    extra = pinned_capture.collect_other_vote(status=second)
    report = pinned_capture.run(extra=[extra])
    assert report["dimensions"]["L4"]["final"]["visual"] == expected
    assert report["review_ledger_sha256"][-1] == extra[1]
    assert (
        report["visual_review_resolution"][
            "agreement" if second == "pass" else "disagreement"
        ]
        == 1
    )


def test_third_visual_decision_resolves_disagreement_in_registered_score(
    pinned_capture,
):
    second = pinned_capture.collect_other_vote(status="fail")
    pinned_capture.run(extra=[second])
    (second_vote,) = json.loads(second[0].read_bytes())["checks"]
    decision = review("visual", status="fail", kind="independent_adjudication")
    row = pinned_capture.row
    raw = json.dumps(
        {
            **{
                key: row[key]
                for key in (
                    "case_id",
                    "arm",
                    "checkpoint",
                    "source_sha256",
                    "artifact_sha256",
                    "screenshot_sha256",
                    "tree_sha256",
                )
            },
            "schema": formal_visual_resolution.SCHEMA,
            "plan_sha256": digest(pinned_capture.plan),
            "run_sha256": RUN,
            "requirements_sha256": None,
            "capture_manifest_sha256": pinned_capture.pin,
            "status": "fail",
            "reviewer_id": "reviewer-c",
            "independent": True,
            "reason": "synthetic layout mismatch",
            "vote_evidence_sha256": sorted(
                [
                    sha256(pinned_capture.vote_file.read_bytes()),
                    second_vote["evidence"]["sha256"],
                ]
            ),
        }
    ).encode()
    evidence = pinned_capture.capture_root.parent
    (evidence / "decision.json").write_bytes(raw)
    decision["evidence"].update(ref="decision.json", sha256=sha256(raw))
    sealed = json.dumps(ledger(pinned_capture.plan, None, [decision])).encode()
    decision_path = evidence / "third-review.json"
    decision_path.write_bytes(sealed)
    report = pinned_capture.run(extra=[(decision_path, sha256(sealed)), second])
    assert report["dimensions"]["L4"]["final"]["visual"] == {"fail": 1, "unknown": 1}
    assert report["visual_review_resolution"]["adjudicated"] == 1


def test_separate_blind_manifests_from_one_reviewer_cannot_complete_the_pair(
    pinned_capture,
):
    extra = pinned_capture.collect_other_vote(reviewer="REVIEWER-A")
    with pytest.raises(ValueError, match="reviewer|original"):
        pinned_capture.run(extra=[extra])


def test_formal_visual_rejects_capture_only_proof(pinned_capture):
    for field in (
        "schema",
        "reviewer_id",
        "packet_sha256",
        "binding_sha256",
        "submission_sha256",
        "blind_image_sha256",
    ):
        pinned_capture.vote.pop(field)
    pinned_capture.vote["vote"] = {"status": "pass"}
    with pytest.raises(ValueError, match="sealed blind packet and original submission"):
        pinned_capture.run()


@pytest.mark.parametrize(
    "source", ["packet-manifest.json", "binding.json", "submission.json"]
)
def test_formal_visual_rejects_lost_original_even_with_valid_ticket_proof(
    pinned_capture, source
):
    (pinned_capture.import_folder / source).unlink()
    with pytest.raises(ValueError, match="Visual vote needs its original"):
        pinned_capture.run()


def test_formal_visual_rejects_altered_review_even_when_ticket_proof_is_rehashed(
    pinned_capture,
):
    pinned_capture.vote["reviewer_id"] = "reviewer-b"
    with pytest.raises(ValueError, match="sealed submission or its binding"):
        pinned_capture.run()


def test_formal_visual_rederives_the_blind_image_from_sealed_capture(
    pinned_capture, monkeypatch
):
    original = formal_visual._anonymous_image

    def independently_derived(raw):
        return original(raw) + b"mismatched blind image bytes"

    monkeypatch.setattr(formal_visual, "_anonymous_image", independently_derived)
    with pytest.raises(
        ValueError, match="blind image differs from its verified capture"
    ):
        pinned_capture.run()


def test_formal_native_cannot_override_failed_or_changed_capture(pinned_capture):
    pinned_capture.row["native_text_state"] = "difference_observed"
    with pytest.raises(ValueError, match="Native frame verdict differs"):
        pinned_capture.run()
    pinned_capture.row["status"] = "capture_failed"
    with pytest.raises(ValueError, match="verified capture of its exact checkpoint"):
        pinned_capture.run()


def test_formal_native_requires_the_original_receipt_even_if_an_alias_has_equal_bytes(
    pinned_capture,
):
    directory = pinned_capture.capture_root
    alternative = directory / "different-receipt.json"
    alternative.write_bytes((directory / "receipt.json").read_bytes())
    pinned_capture.native["evidence"]["ref"] = "captures/" + alternative.name
    with pytest.raises(ValueError, match="Native frame verdict differs"):
        pinned_capture.run()


@pytest.mark.parametrize(
    "field",
    [
        "capture_manifest_sha256",
        "capture_subject",
        "capture_image_sha256",
        "capture_tree_sha256",
        "blind_image_sha256",
    ],
)
def test_visual_proof_rejects_other_capture_or_image_even_when_rehashed(
    pinned_capture, field
):
    pinned_capture.vote[field] = "6" * 64
    with pytest.raises(ValueError, match="Visual vote"):
        pinned_capture.run()


def test_formal_capture_requires_the_entire_exact_run(pinned_capture):
    pinned_capture.manifest["rows"].pop()
    with pytest.raises(ValueError, match="omitted an assigned checkpoint"):
        pinned_capture.run()
    pinned_capture.manifest["purpose"] = "rehearsal"
    with pytest.raises(ValueError, match="different sealed run"):
        pinned_capture.run()


def test_formal_visual_reuse_requires_consent_and_identical_capture_at_each_target(
    tmp_path,
):
    original = review("visual")
    original["targets"].append({"arm": "L5", "checkpoint": "final"})
    pin, shot, tree = "3" * 64, "4" * 64, "5" * 64
    vote = {
        "capture_manifest_sha256": pin,
        "capture_subject": {key: original[key] for key in endpoint.SUBJECT_FIELDS},
        "capture_image_sha256": shot,
        "capture_tree_sha256": tree,
        "vote": {"status": "pass", "allow_exact_reuse": False},
    }
    row = {
        "status": "verified_capture",
        "artifact_sha256": ARTIFACT,
        "screenshot_sha256": shot,
        "tree_sha256": tree,
    }
    rows = {(CASE, "L4", "final"): row, (CASE, "L5", "final"): dict(row)}

    def check():
        endpoint._check_capture_proof(
            original, json.dumps(vote).encode(), tmp_path, pin, rows, tmp_path
        )

    with pytest.raises(ValueError, match="Visual vote"):
        check()
    vote["vote"]["allow_exact_reuse"] = True
    check()
    rows[CASE, "L5", "final"]["tree_sha256"] = "6" * 64
    with pytest.raises(ValueError, match="verified screenshot and tree"):
        check()


def test_sealed_executor_result_flows_into_registered_adjudication(
    bundle, tmp_path, monkeypatch
):
    release_pin = release(bundle, "rehearsal")
    prepared, plan = prepare(bundle, release_pin)
    output, answer_root = tmp_path / "run", tmp_path / "answers"
    answer_root.mkdir()
    (answer_root / "private.txt").write_text("independent sentinel", encoding="utf-8")
    calls = 0

    def issue(stage, messages):
        nonlocal calls
        assert "independent sentinel" not in str(messages)
        calls += 1
        return {
            "raw": "synthetic reply",
            "receipt": {
                "stage": stage,
                "returned_model": "fixture",
                "request_id": str(calls),
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        }

    def execute_case(_engine, arm, source, callback):
        stage = "one_shot" if arm == "L1" else "content"
        response = callback(arm, stage, [{"role": "user", "content": source["query"]}])
        row = {
            "stage": stage,
            "model_intents": 1,
            "model": response.model,
            "provider_receipt": response.provider_receipt,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
        }
        return result(arm, source_sha256=digest(source), stages=[row])

    monkeypatch.setattr(runner, "execute_case", execute_case)
    complete = formal_execute.run_registered(
        bundle.engine,
        bundle.root,
        bundle.history_file,
        bundle.release_file,
        output,
        release_sha256=release_pin,
        plan_sha256=prepared["plan_sha256"],
        answers_root=answer_root,
        rehearsal=True,
        issue=issue,
    )
    assert calls == complete["seats"] == len(plan["queue"])
    report = endpoint.load_registered_adjudication(
        output,
        plan_sha256=prepared["plan_sha256"],
        run_sha256=complete["run_sha256"],
        evidence_root=answer_root,
        estimate_interval=False,
    )
    assert report["execution_verified"] and report["transport_origin"] == "synthetic"
    assert not report["evidence_verified"] and report["comparisons"] is None
    assert report["pairs"]["arms"]["L4"]["technical_and_delivery"][
        "final_technical"
    ] == {"pass": 2}
    assert report["delivery_count_bounds"]["L4"]["final"] == [0, 2]
