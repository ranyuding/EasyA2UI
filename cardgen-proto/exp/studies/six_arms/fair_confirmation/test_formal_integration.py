"""Run the registered queue, artifact ledger and endpoint on two synthetic cards."""

import json
from pathlib import Path

from six_arms.fair_confirmation import (
    formal_endpoint,
    formal_execute,
    resource_costs,
    runner,
    test_formal_prepare,
)
from six_arms.fair_confirmation.test_cohort import write_json
from six_arms.fair_confirmation.test_formal_prepare import prepare, release
from six_arms.fair_confirmation.test_runner import fixture_callback
from six_arms.portable_layout_engine import load_engine
from six_arms.portable_layout_smoke import samples
from six_arms.t06_preflight import sha256

bundle = test_formal_prepare.bundle


def _exercise(engine, bundle, output, evidence):
    fixtures = {}
    for row, (source, content) in zip(bundle.rows, samples(engine), strict=True):
        folder = bundle.root / "cases" / row["case_id"]
        request = write_json(folder / "request.json", {"content": source["request"]})
        snapshot = json.loads((folder / "snapshot.json").read_bytes())
        snapshot.update(request_sha256=request, sample_data=source["sample_data"])
        snapshot_sha = write_json(folder / "snapshot.json", snapshot)
        row.update(
            request_sha256=request,
            snapshot_sha256=snapshot_sha,
            actions_sha256=write_json(
                folder / "actions.json",
                {
                    "request_sha256": request,
                    "snapshot_sha256": snapshot_sha,
                    "parameters": {},
                },
            ),
        )
        fixtures[source["size"]] = fixture_callback(engine, source, content)
    bundle.engine = engine
    release_pin = release(bundle, "rehearsal")
    receipt, plan = prepare(bundle, release_pin)
    issued = []

    def issue(stage, messages):
        issued.append(messages)
        payload = json.loads(messages[-1]["content"].removeprefix("本次输入："))
        reply = fixtures[payload["source"]["size"]]("fixture", stage, messages)
        return {
            "raw": reply.text,
            "receipt": {
                "stage": stage,
                "returned_model": reply.model,
                "request_id": f"offline-{len(issued)}",
                "usage": {
                    "prompt_tokens": reply.input_tokens,
                    "completion_tokens": reply.output_tokens,
                },
            },
        }

    collected = formal_execute.run_registered(
        engine,
        bundle.root,
        bundle.history_file,
        bundle.release_file,
        output,
        release_sha256=release_pin,
        plan_sha256=receipt["plan_sha256"],
        answers_root=evidence,
        rehearsal=True,
        issue=issue,
    )
    assert collected["seats"] == 12 and len(issued) == 32
    assert "answers-vault-marker" not in json.dumps(issued)
    return plan, collected["run_sha256"]


def _review_one_checkpoint(output, evidence, plan, run_sha256):
    plan_sha256 = runner.digest(plan)
    execution, rows = formal_execute.read_completed(
        output, plan_sha256, run_sha256=run_sha256
    )
    assert execution["plan"] == plan
    assert all(row["final_technical"] is True for _, row in rows), rows
    for _, row in rows:
        assert sha256(row["final_native"].encode()) == row["final_native_sha256"]
        first = load_engine()._native_wire(row["first_native"], "\r\n")
        assert sha256(first) == row["first_native_sha256"]
    case, row = next((case, row) for case, row in rows if row["arm"] == "L4")

    def proof(ref, kind):
        raw = f"simulated evidence marker for {ref}".encode()
        (evidence / ref).write_bytes(raw)
        return {"ref": ref, "sha256": sha256(raw), "kind": kind}

    requirements = {
        "schema": formal_endpoint.REQUIREMENTS_SCHEMA,
        "plan_sha256": plan_sha256,
        "cases": {
            case: {
                "source_sha256": row["source_sha256"],
                "facts": {
                    "required_ids": ["sensor-reading"],
                    "evidence": proof(
                        "facts-requirement.txt", "independent_requirements"
                    ),
                },
                "actions": {
                    "required_ids": ["open-log"],
                    "evidence": proof(
                        "action-requirement.txt", "independent_requirements"
                    ),
                },
                "bindings": {
                    "required_ids": ["/sensor/North"],
                    "evidence": proof(
                        "bindings-requirement.txt", "independent_requirements"
                    ),
                },
            },
        },
    }
    reviews = {
        "schema": formal_endpoint.REVIEWS_SCHEMA,
        "plan_sha256": plan_sha256,
        "run_sha256": run_sha256,
        "requirements_sha256": runner.digest(requirements),
        "checks": [
            {
                "case_id": case,
                "source_sha256": row["source_sha256"],
                "artifact_sha256": row["final_native_sha256"],
                "targets": [{"arm": "L4", "checkpoint": "final"}],
                "dimension": dimension,
                "item": item,
                "status": "pass",
                "evidence": proof(dimension + ".txt", kind),
                "scope_evidence": None,
            }
            for dimension, item, kind in (
                ("facts", "sensor-reading", "independent_review"),
                ("actions", "open-log", "native_action_trace"),
                ("bindings", "/sensor/North", "native_same_mount_binding_trace"),
                ("native_frame", None, "native_frame_with_trusted_values"),
                ("visual", None, "independent_review"),
            )
        ],
    }
    req = evidence / "requirements.json"
    rev = evidence / "reviews.json"
    return formal_endpoint.load_registered_adjudication(
        output,
        plan_sha256=plan_sha256,
        run_sha256=run_sha256,
        evidence_root=evidence,
        requirements=(req, write_json(req, requirements)),
        reviews=(rev, write_json(rev, reviews)),
        estimate_interval=False,
    )


def test_real_engine_offline_queue_reaches_paired_endpoint(bundle, tmp_path: Path):
    engine = load_engine(native_alignment=True)
    output, evidence = tmp_path / "generated", tmp_path / "answers"
    evidence.mkdir()
    (evidence / "sentinel.txt").write_text("answers-vault-marker", encoding="utf-8")
    plan, run_sha256 = _exercise(engine, bundle, output, evidence)
    report = _review_one_checkpoint(output, evidence, plan, run_sha256)
    assert report["execution_verified"] and report["evidence_verified"]
    assert report["pairs"]["assigned_cases"] == 2
    assert all(arm["assigned"] == 2 for arm in report["pairs"]["arms"].values())
    assert report["delivery_count_bounds"]["L4"]["final"] == [1, 2]
    assert report["cache_diagnostics"]["official"] is False
    assert report["cache_diagnostics"]["all"]["missing_cache_usage"] == 32
    req, rev = evidence / "requirements.json", evidence / "reviews.json"
    costs = resource_costs.replay(
        output,
        runner.digest(plan),
        run_sha256,
        evidence_root=evidence,
        requirements=(req, sha256(req.read_bytes())),
        reviews=(rev, sha256(rev.read_bytes())),
    )
    assert costs["adjudication_sha256"] == runner.digest(report)
    assert costs["origin"] == "synthetic" and costs["price_card"] is None
    assert sum(v["request_intents"] for v in costs["by_arm"].values()) == 32
    assert all("uniform_tariff_nanodollars" not in v for v in costs["by_arm"].values())
    assert (
        report["terminal_diagnostics"]["by_arm"]["L4"]["terminal_by_final_delivery"][
            "pass"
        ]["observed"]
        == 1
    )
    assert report["comparisons"]["focus"]["state"] == "rehearsal_only"
    deadlines = report["comparisons"]["secondary_executor_deadlines"]
    assert deadlines["assigned_cases"] == 2
    assert deadlines["curve"][0]["cutoff_ms"] == 3000
    assert deadlines["curve"][-1]["cutoff_ms"] == 10000
    for point in deadlines["curve"]:
        assert len(point["right_minus_left_counts"]) == 15
        assert all(
            sum(arm[s] for s in ("pass", "fail", "unknown")) == 2
            for arm in point["arms"].values()
        )
    assert not any(case in json.dumps(report) for case in plan["roster"])
    assert not any(case in json.dumps(costs) for case in plan["roster"])
