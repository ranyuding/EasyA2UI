"""Synthetic evidence commitments and custody checks for confirmation endpoints."""

import json
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest
from six_arms.fair_confirmation import formal_endpoint as endpoint
from six_arms.fair_confirmation import (
    formal_execute,
    formal_prepare,
    runner,
    test_formal_prepare,
)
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


def requirements(plan, *, required_actions=(), case=CASE):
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

    def read_completed(directory, plan_sha256, *, run_sha256):
        assert (directory, plan_sha256, run_sha256) == (run, pid, RUN)
        return {"plan": plan, "transport_origin": "synthetic"}, rows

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
