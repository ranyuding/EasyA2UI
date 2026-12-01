"""Synthetic T06 regression cases using the tracked staged-call ledger."""

import json
from types import SimpleNamespace

import httpx
import pytest
from six_arms import t06_plan_intake as intake
from six_arms import t06_preflight as preflight
from six_arms import t06_shared_plan_run as study
from six_arms import test_t06_plan_intake as base
from six_arms.content_choice import transport

package = base.package
sealed = base.sealed
local_planner = base.local_planner


def layout_body(messages, runtime):
    return {
        "model": runtime.MODEL,
        "messages": messages,
        "temperature": 0,
        "thinking": {"type": "disabled"},
        "stream": False,
        "max_tokens": 8192,
    }


def reject_official(*args, **kwargs):
    raise AssertionError("A rehearsal must not access the official provider")


@pytest.fixture
def plan_queue(sealed, local_planner, monkeypatch, tmp_path):
    def build(*, actual=False):
        args = sealed()
        adapter, old, source_for = intake.load_planner(args["frozen_planner"])
        make_payload = adapter.make_payload
        adapter.PROMPT = preflight.sha256(old.prompt().encode())

        def frozen_payload(old, raw, source):
            wire, body = make_payload(old, raw, source)
            return wire, {
                **layout_body(body["messages"], transport),
                "response_format": {"type": "json_object"},
            }

        adapter.make_payload = frozen_payload

        def frozen_source(raw, sample_tree):
            return {"size": raw["size"], **source_for(raw, sample_tree)}

        monkeypatch.setattr(
            intake, "load_planner", lambda _: (adapter, old, frozen_source)
        )

        def project(case_dir, output_dir, raw):
            assert output_dir is None
            if raw == "INVALID":
                return {"state": "failed", "layout_ready": False}
            source = json.loads((case_dir / "source.json").read_bytes())
            return {
                "state": "strict",
                "layout_ready": True,
                "content": {"size": source["size"], "plan": json.loads(raw)},
                "selected_source": source,
                "plan_audit": {"strict": True},
            }

        runtime = {
            "transport": transport,
            "calls": SimpleNamespace(
                layout_body=layout_body,
                body_key=lambda body, _: preflight.sha256(preflight.canonical(body)),
                issue_plan=reject_official,
            ),
            "projector": SimpleNamespace(
                adapters=lambda: (old, adapter), project=project
            ),
        }
        monkeypatch.setattr(study, "load_runtime", lambda *args: runtime)
        monkeypatch.setattr(httpx, "Client", reject_official)
        result = intake.prepare(**args)
        pin = result["manifest_sha256"]
        if actual:
            manifest = args["output"] / intake.MANIFEST
            fixture = json.loads(manifest.read_bytes())
            fixture.update(evidence_kind="actual_capture", eligible_for_real_run=True)
            raw = study.document(fixture)
            manifest.write_bytes(raw)
            pin = preflight.sha256(raw)
        root = tmp_path / "execution"
        locations = {name: str(tmp_path / f"{name}.py") for name in study.PINS}
        queue_receipt = study.prepare(args["output"], pin, locations, root)
        queue_pin = queue_receipt["queue_sha256"]
        queue = json.loads((root / study.QUEUE_FILE).read_bytes())
        return root, queue_pin, queue

    return build


def replies(root, pin, queue, response_map):
    value = {
        "schema": "t06-synthetic-plan-replies-v1",
        "queue_sha256": pin,
        "replies": {
            row["task_id"]: {
                "messages_sha256": row["messages_sha256"],
                **status,
            }
            for row, status in zip(queue["cases"], response_map, strict=False)
        },
    }
    path = root.parent / "synthetic-replies.json"
    return path, base.write_json(path, value)


def test_verified_projection_stops_at_fixture_prefix_and_reuses_exact_receipt(
    plan_queue,
):
    root, pin, queue = plan_queue()
    initial = study.verify(root, pin)
    assert initial["summary"]["states"] == {"not_started": 20}
    evidence = replies(
        root,
        pin,
        queue,
        [
            {"status": "ok", "raw": "{}"},
            {"status": "ok", "raw": "INVALID"},
        ],
    )
    first = study.run(root, pin, fixtures=evidence)
    assert first["states"] == {"strict": 1, "failed": 1, "not_started": 18}
    assert first["layout_ready"] == 1 and first["provider_intents"] == 0
    assert first["new_intents"] == 2 and first["execution_origin"] == "synthetic"
    assert not first["official_dispatch_authorized"]
    replay = study.run(root, pin, fixtures=evidence)
    assert replay == {**first, "new_intents": 0}
    verified = study.verify(root, pin)
    good = verified["cases"]["t06-00"]
    assert good["layout_ready"] and good["plan_sha256"] == preflight.sha256(b"{}")
    assert good["input_source_sha256"] == queue["cases"][0]["source_sha256"]
    shared = root / "cases/t06-00/shared"
    assert good["selected_source_sha256"] == study.digest(
        shared / "selected_source.json"
    )
    assert good["content_sha256"] == study.digest(shared / "content.json")
    assert good["phase_calls"][0]["receipt_sha256"]
    assert not (root / "cases/t06-02").exists()
    raw_path = root / "cases/t06-00/calls/plan/response.txt"
    raw_path.unlink()
    with pytest.raises(ValueError, match="missing entries"):
        study.verify(root, pin)
    assert study.run(root, pin, fixtures=evidence)["new_intents"] == 0
    assert raw_path.read_bytes() == b"{}"
    (shared / "content.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="differ from offline projection"):
        study.verify(root, pin)


@pytest.mark.parametrize(
    "status, http", [("unknown", None), ("unauthorized", 401), ("payment", 402)]
)
def test_unconfirmed_transport_is_sealed_without_retry_or_later_attempt(
    plan_queue, status, http
):
    root, pin, queue = plan_queue()
    evidence = replies(
        root,
        pin,
        queue,
        [
            {"status": status},
            {"status": "ok", "raw": "{}"},
        ],
    )
    report = study.run(root, pin, fixtures=evidence)
    assert report["states"] == {"transport_unconfirmed": 1, "not_started": 19}
    assert report["new_intents"] == 1 and report["provider_intents"] == 0
    assert not (root / "cases/t06-01").exists()
    assert study.run(root, pin, fixtures=evidence)["new_intents"] == 0
    verified = study.verify(root, pin)["cases"]["t06-00"]
    assert not verified["layout_ready"]
    assert verified["phase_calls"][0]["http_status"] == http


def test_input_and_queue_path_changes_are_rejected_before_execution(plan_queue):
    root, pin, _ = plan_queue()
    clone = root.with_name("clone")
    clone.mkdir()
    (clone / study.QUEUE_FILE).write_bytes((root / study.QUEUE_FILE).read_bytes())
    with pytest.raises(ValueError, match="queue changed"):
        study.verify(clone, pin)
    source = root.parent / "plan-a/cases/t06-00/source.json"
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Registered digest mismatch"):
        study.verify(root, pin)


def test_pending_intent_survives_interrupted_process_without_retry(
    plan_queue, monkeypatch
):
    root, pin, queue = plan_queue()
    evidence = replies(root, pin, queue, [{"status": "ok", "raw": "{}"}])

    def simulate_process_exit(*args):
        def interrupted(*args):
            raise KeyboardInterrupt

        return interrupted

    monkeypatch.setattr(study, "issue_synthetic", simulate_process_exit)
    with pytest.raises(KeyboardInterrupt):
        study.run(root, pin, fixtures=evidence)
    result = study.verify(root, pin)
    assert result["summary"]["states"] == {
        "transport_unconfirmed": 1,
        "not_started": 19,
    }
    assert result["cases"]["t06-00"]["phase_calls"][0]["state"] == "pending"
    assert study.run(root, pin, fixtures=evidence)["new_intents"] == 0
    assert not (root / "cases/t06-01").exists()


def test_actual_queue_requires_explicit_matching_custodian_release(plan_queue):
    root, pin, queue = plan_queue(actual=True)
    evidence = replies(root, pin, queue, [{"status": "ok", "raw": "{}"}])
    with pytest.raises(ValueError, match="separate approval"):
        study.run(root, pin, fixtures=evidence)
    with pytest.raises(ValueError, match="separate approval"):
        study.run(root, pin, dispatch=True)
    path = root.parent / "release.json"
    release = {
        "schema": study.RELEASE_SCHEMA,
        "queue_sha256": pin,
        "execution_root_sha256": "0" * 64,
        "provider_and_input_transfer_authorized": True,
        "approved_by": "fixture",
        "approved_at_utc": "2026-12-01T08:00:00Z",
    }
    sha = base.write_json(path, release)
    with pytest.raises(ValueError, match="execution root"):
        study.run(root, pin, dispatch=True, release=(path, sha))
    assert not (root / study.SESSION_FILE).exists()
    assert study.verify(root, pin)["summary"]["states"] == {"not_started": 20}


def test_synthetic_queue_cannot_dispatch_or_adopt_wrong_wire(plan_queue):
    root, pin, queue = plan_queue()
    evidence, sha = replies(root, pin, queue, [{"status": "ok", "raw": "{}"}])
    with pytest.raises(ValueError, match="local synthetic replies"):
        study.run(root, pin, dispatch=True, release=(evidence, sha))
    value = json.loads(evidence.read_bytes())
    value["replies"]["t06-00"]["messages_sha256"] = "0" * 64
    sha = base.write_json(evidence, value)
    with pytest.raises(ValueError, match="unregistered"):
        study.run(root, pin, fixtures=(evidence, sha))
    assert not (root / study.SESSION_FILE).exists()
