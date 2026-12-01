"""Exercise T06 intake using synthetic local evidence only."""

import json
import sys
from pathlib import Path

import pytest
from six_arms import t06_preflight as study

UTC = "2026-12-01T08:00:00Z"
BOUND_ID = "/data/events/0/id"
DESIGN = {
    "arms": ["L5", "L5b", "L5c", "L6"],
    "runs_per_case": 1,
    "primary": "paired_l6_minus_l5_technical_passes",
    "allow_content_drop": False,
}
ROLES = (
    "shared_plan",
    "arms",
    "candidate_catalog",
    "geometry",
    "fonts",
    "renderer",
    "scoring",
)


def write_json(path, doc):
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
    path.write_bytes(raw)
    return study.sha256(raw)


def case_documents(index):
    request = {
        "content": {
            "userQuery": f"合成题 {index:02d}，显示活动名并查看详情",
            "size": "2x2" if index % 2 else "2x4",
            "candidateDataBindings": [
                {
                    "capabilityId": "TestEvents",
                    "writeResultTo": "/data/events",
                    "candidateOutputFields": ["/0/title"],
                }
            ],
            "candidateEventCandidates": [
                {
                    "capabilityId": "TestEventDetail",
                    "action": {
                        "call": "clickToIntent",
                        "args": {"id": {"path": BOUND_ID}, "mode": "detail"},
                    },
                }
            ],
        }
    }
    snapshot = {
        "source_kind": "synthetic",
        "captured_at_utc": UTC,
        "capture_ref": f"synthetic-{index:02d}",
        "sample_data": {"data": {"events": [{"title": f"活动{index}", "id": 0}]}},
    }
    return request, snapshot, {"parameters": {BOUND_ID: 0}}


def write_case(folder, row, request, snapshot, actions):
    row["request_sha256"] = write_json(folder / "request.json", request)
    snapshot["request_sha256"] = row["request_sha256"]
    row["snapshot_sha256"] = write_json(folder / "snapshot.json", snapshot)
    actions["request_sha256"] = row["request_sha256"]
    actions["snapshot_sha256"] = row["snapshot_sha256"]
    row["actions_sha256"] = write_json(folder / "actions.json", actions)


@pytest.fixture
def package(tmp_path):
    inputs = tmp_path / "inputs"
    answers = tmp_path / "answers"
    controls = tmp_path / "controls"
    for folder in (inputs, answers, controls):
        folder.mkdir()
    examples = []
    for index in range(20):
        row = {
            "case_id": f"t06-{index:02d}",
            "family_id": f"fresh-{index:02d}",
            "parent_family_id": None,
            "variant": "same_domain",
        }
        folder = inputs / "cases" / row["case_id"]
        folder.mkdir(parents=True)
        write_case(folder, row, *case_documents(index))
        examples.append(row)
    locked = []
    for role in ROLES:
        file = controls / f"{role}.json"
        locked.append(
            {
                "role": role,
                "path": file.name,
                "sha256": write_json(file, {"synthetic": role}),
            }
        )
    intake = {
        "schema": "t06-intake-v1",
        "evidence_kind": "synthetic",
        "custodian": {"approved_by": "fixture-custodian", "approved_at_utc": UTC},
        "design": DESIGN.copy(),
        "controls": locked,
        "cases": examples,
    }
    history = tmp_path / "history.json"
    old_query = study.query_fingerprint("历史合成题，查看旧活动")
    history_sha256 = write_json(
        history,
        {
            "schema": "t06-history-v1",
            "query_fingerprints": [old_query],
            "family_ids": ["historical-01"],
        },
    )
    return inputs, answers, controls, history, history_sha256, intake


def register(package):
    inputs, answers, controls, history, history_sha256, intake = package
    intake_sha256 = write_json(inputs / "intake.json", intake)
    return study.build_registration(
        inputs,
        answers,
        controls,
        history,
        intake_sha256=intake_sha256,
        history_sha256=history_sha256,
    )


def replace_first_case(package, request, snapshot, actions):
    inputs, *_, intake = package
    row = intake["cases"][0]
    write_case(inputs / "cases" / row["case_id"], row, request, snapshot, actions)


def test_synthetic_registration_resolves_bound_and_literal_args_without_opening_answers(
    package, monkeypatch
):
    _, answers, *_ = package
    expected_not_to_be_read = answers / "answer.json"
    expected_not_to_be_read.write_text("synthetic blind answer", encoding="utf-8")
    original_open = Path.open

    def guard(self, *args, **kwargs):
        assert not self.is_relative_to(answers), (
            "preflight attempted to open blind content"
        )
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    result = register(package)
    assert result["assigned"] == 20
    assert result["families"] == 20
    assert result["eligible_for_real_run"] is False


@pytest.mark.parametrize("index", [1, None])
def test_rejects_new_or_historical_query_duplicates(package, index):
    request, snapshot, actions = case_documents(0)
    query = (
        case_documents(index)[0]["content"]["userQuery"]
        if index is not None
        else "历史合成题，查看旧活动"
    )
    request["content"]["userQuery"] = query
    replace_first_case(package, request, snapshot, actions)
    with pytest.raises(ValueError):
        register(package)


def test_rejects_duplicate_original_utterance_despite_new_generated_query(package):
    request, snapshot, actions = case_documents(0)
    request["utterance"] = {"original": "历史合成题，查看旧活动"}
    replace_first_case(package, request, snapshot, actions)
    with pytest.raises(ValueError, match="previously observed original query"):
        register(package)


def test_rejects_two_new_family_ids_for_one_historical_parent(package):
    *_, intake = package
    for row in intake["cases"][:2]:
        row.update(variant="reworded", parent_family_id="historical-01")
    with pytest.raises(ValueError):
        register(package)


def test_rejects_unknown_historical_parent(package):
    *_, intake = package
    intake["cases"][0].update(variant="reworded", parent_family_id="not-on-record")
    with pytest.raises(ValueError):
        register(package)


def test_related_variants_count_as_one_family(package):
    *_, intake = package
    for row in intake["cases"][:2]:
        row.update(
            variant="reworded", family_id="one-family", parent_family_id="historical-01"
        )
    assert register(package)["families"] == 19


@pytest.mark.parametrize("value", [None, "  "])
def test_rejects_present_but_empty_candidate_sample(package, value):
    request, snapshot, actions = case_documents(0)
    snapshot["sample_data"]["data"]["events"][0]["title"] = value
    replace_first_case(package, request, snapshot, actions)
    with pytest.raises(ValueError, match="Missing concrete sample"):
        register(package)


def test_cli_seals_and_rechecks_synthetic_registration(package, monkeypatch, capsys):
    inputs, answers, controls, history, history_sha256, intake = package
    seal = inputs.parent / "registration.private.json"
    intake_sha256 = write_json(inputs / "intake.json", intake)
    flags = [
        "--input-root",
        str(inputs),
        "--answers-root",
        str(answers),
        "--controls-root",
        str(controls),
        "--history-file",
        str(history),
        "--registration",
        str(seal),
        "--intake-sha256",
        intake_sha256,
        "--history-sha256",
        history_sha256,
    ]
    monkeypatch.setattr(sys, "argv", ["t06_preflight", "seal", *flags])
    study.main()
    original = json.loads(capsys.readouterr().out)
    assert original["provider_intents"] == 0
    assert not original["eligible_for_real_run"]
    verify = ["t06_preflight", "check", *flags, "--registration-sha256"]
    monkeypatch.setattr(sys, "argv", [*verify, original["registration_sha256"]])
    study.main()
    assert json.loads(capsys.readouterr().out) == original
    monkeypatch.setattr(sys, "argv", [*verify, "0" * 64])
    with pytest.raises(ValueError, match="approved registration"):
        study.main()


def test_rejects_candidate_display_field_without_sample(package):
    request, snapshot, actions = case_documents(0)
    del snapshot["sample_data"]["data"]["events"][0]["title"]
    replace_first_case(package, request, snapshot, actions)
    with pytest.raises(ValueError):
        register(package)


@pytest.mark.parametrize("value", [1, False, "0"])
def test_rejects_different_snapshot_action_value_or_type(package, value):
    request, snapshot, actions = case_documents(0)
    actions["parameters"][BOUND_ID] = value
    replace_first_case(package, request, snapshot, actions)
    with pytest.raises(ValueError):
        register(package)


def test_rejects_missing_bound_action_parameter(package):
    request, snapshot, actions = case_documents(0)
    actions["parameters"] = {}
    replace_first_case(package, request, snapshot, actions)
    with pytest.raises(ValueError):
        register(package)


def test_rejects_tampered_raw_bytes_even_if_document_unchanged(package):
    inputs, *_, intake = package
    case = intake["cases"][0]
    request = inputs / "cases" / case["case_id"] / "request.json"
    request.write_bytes(request.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        register(package)


def test_rejects_extra_answer_file_in_input_package(package):
    inputs, *_, intake = package
    case = intake["cases"][0]
    write_json(inputs / "cases" / case["case_id"] / "answer.json", {"synthetic": True})
    with pytest.raises(ValueError):
        register(package)


def test_rejects_colocated_input_and_answers_directories(package):
    inputs, _, *rest = package
    answers = inputs / "answers"
    answers.mkdir()
    with pytest.raises(ValueError):
        register((inputs, answers, *rest))


def test_rejects_control_path_traversing_outside_approved_root(package):
    _, _, controls, *_, intake = package
    outside = controls.parent / "other.json"
    control_sha = write_json(outside, {"synthetic": True})
    intake["controls"][0].update(path="../other.json", sha256=control_sha)
    with pytest.raises(ValueError):
        register(package)
