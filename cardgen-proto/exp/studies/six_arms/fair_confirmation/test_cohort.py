"""Verify the preflight using synthetic requests and history only."""

import json

import pytest
from six_arms.fair_confirmation.cohort import check_cohort
from six_arms.t06_preflight import query_fingerprint, sha256

FREEZE = "2026-12-01T08:00:00Z"
CAPTURE = "2026-12-01T10:30:00Z"
AVAILABLE = "2026-12-01T11:00:00Z"
ATTESTED = "2026-12-01T13:00:00Z"
QUERY = "合成题，显示活动并查看详情"
ACTION_PATH = "/data/events/0/id"


def write_json(path, value):
    raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
    path.write_bytes(raw)
    return sha256(raw)


def put_case(root, index, *, query=QUERY):
    case_id = f"case-{index}"
    folder = root / "cases" / case_id
    folder.mkdir(parents=True, exist_ok=True)
    request_sha256 = write_json(
        folder / "request.json",
        {
            "content": {
                "userQuery": query,
                "size": "2x2",
                "candidateDataBindings": [
                    {
                        "writeResultTo": "/data/events",
                        "candidateOutputFields": ["/0/title"],
                    },
                ],
                "candidateEventCandidates": [
                    {
                        "action": {
                            "call": "clickToIntent",
                            "args": {"id": {"path": ACTION_PATH}},
                        },
                    },
                ],
            },
        },
    )
    snapshot_sha256 = write_json(
        folder / "snapshot.json",
        {
            "request_sha256": request_sha256,
            "source_kind": "synthetic",
            "capture_ref": f"example-{index}",
            "captured_at_utc": CAPTURE,
            "sample_data": {"data": {"events": [{"title": "练习", "id": index}]}},
        },
    )
    return {
        "case_id": case_id,
        "family_id": "new-family",
        "first_available_to_experiment_at_utc": AVAILABLE,
        "request_sha256": request_sha256,
        "snapshot_sha256": snapshot_sha256,
        "actions_sha256": write_json(
            folder / "actions.json",
            {
                "request_sha256": request_sha256,
                "snapshot_sha256": snapshot_sha256,
                "parameters": {ACTION_PATH: index},
            },
        ),
    }


@pytest.fixture
def package(tmp_path):
    root = tmp_path / "inputs"
    row = put_case(root, 1)
    intake = {
        "schema": "six-arm-cohort-intake-v1",
        "evidence_kind": "synthetic",
        "attestation": {
            "custodian_id": "custodian-fixture",
            "attested_at_utc": ATTESTED,
            "independent_custody": True,
            "no_prior_developer_or_model_exposure": True,
            "family_ids_reconciled_with_history": True,
            "history_covers_declared_runs": True,
            "answers_kept_separate": True,
        },
        "cases": [row],
    }
    history = {
        "schema": "six-arm-cohort-history-v1",
        "runs": [
            {
                "run_id": "prior",
                "cases": [
                    {
                        "family_id": "old-family",
                        "query_fingerprint": query_fingerprint("历史合成题"),
                        "request_sha256": sha256(b"old request"),
                        "snapshot_sha256": sha256(b"old snapshot"),
                        "actions_sha256": sha256(b"old actions"),
                    },
                ],
            },
        ],
    }
    return root, tmp_path / "history.json", intake, history


def inspect(package, **overrides):
    root, history_file, intake, history = package
    pins = {
        "manifest_sha256": write_json(root / "intake.json", intake),
        "history_sha256": write_json(history_file, history),
        "implementation_frozen_at_utc": FREEZE,
        "expected_count": 1,
        "expected_history_run_ids": ["prior"],
    }
    return check_cohort(root, history_file, **(pins | overrides))


def test_synthetic_clean_receipt_is_anonymous_and_never_eligible(package):
    receipt = inspect(package)
    assert receipt["status"] == "synthetic_only"
    assert receipt["cases"] == receipt["families"] == 1
    assert receipt["sizes"] == {"2x2": 1, "2x4": 0}
    assert receipt["known_overlaps"] == []
    assert "case-1" not in json.dumps(receipt)
    assert "new-family" not in json.dumps(receipt)
    assert QUERY not in json.dumps(receipt, ensure_ascii=False)


def test_diagnostic_checks_each_verified_directory_and_reports_anonymous_codes(package):
    root, _, intake, _ = package
    cases = root / "cases"
    for ordinal in range(2, 6):
        intake["cases"].append(put_case(root, ordinal, query=f"合成原始需求 {ordinal}"))
    (cases / "case-1" / "snapshot.json").unlink()
    actions_file = cases / "case-2" / "actions.json"
    actions = json.loads(actions_file.read_bytes())
    actions["parameters"][ACTION_PATH] = "有意不同的样值"
    intake["cases"][1]["actions_sha256"] = write_json(actions_file, actions)
    (cases / "case-3" / "request.json").write_bytes(b"changed after sealing")
    snapshot_file = cases / "case-4" / "snapshot.json"
    snapshot = json.loads(snapshot_file.read_bytes())
    snapshot["sample_data"]["data"]["events"][0].pop("title")
    intake["cases"][3]["snapshot_sha256"] = write_json(snapshot_file, snapshot)

    receipt = inspect(package, expected_count=5, diagnose=True)
    assert receipt["status"] == "rejected_invalid_input"
    assert receipt["cases_with_verified_inputs"] == 1
    assert receipt["input_issues"] == [
        {"case_ordinal": 1, "code": "case_files_invalid"},
        {"case_ordinal": 2, "code": "action_parameter_value_mismatch"},
        {"case_ordinal": 3, "code": "request_file_unverified"},
        {"case_ordinal": 4, "code": "display_value_missing"},
    ]
    public = json.dumps(receipt, ensure_ascii=False)
    assert all(
        value not in public
        for value in ("case-1", QUERY, ACTION_PATH, "有意不同的样值")
    )
    with pytest.raises(ValueError, match="case 1"):
        inspect(package, expected_count=5)


def test_diagnosis_does_not_open_sources_when_case_inventory_is_unregistered(package):
    root, _, _, _ = package
    (root / "cases" / "unexpected-private.txt").write_bytes(b"not an input")
    receipt = inspect(package, diagnose=True)
    assert receipt["status"] == "rejected_invalid_input"
    assert receipt["input_issues"] == [{"code": "case_inventory_invalid"}]
    assert receipt["cases_with_verified_inputs"] == 0


@pytest.mark.parametrize("payload", ["candidate", "snapshot", "business_answer"])
def test_embedded_research_exports_cannot_reach_a_registered_cohort(package, payload):
    root, _, intake, _ = package
    row = intake["cases"][0]
    folder = root / "cases" / row["case_id"]
    request, snapshot, actions = (
        json.loads((folder / filename).read_bytes())
        for filename in ("request.json", "snapshot.json", "actions.json")
    )
    if payload == "candidate":
        request["content"]["candidateDataBindings"][0]["golden_result"] = {
            "secret": "hidden-layout"
        }
    elif payload == "snapshot":
        snapshot["sample_data"]["data"]["events"][0]["reference_artifacts"] = {
            "secret": "hidden-layout"
        }
    else:
        request["content"]["candidateEventCandidates"][0]["action"]["args"][
            "answer"
        ] = "legitimate business input"
    row["request_sha256"] = write_json(folder / "request.json", request)
    snapshot["request_sha256"] = row["request_sha256"]
    row["snapshot_sha256"] = write_json(folder / "snapshot.json", snapshot)
    actions.update(
        request_sha256=row["request_sha256"], snapshot_sha256=row["snapshot_sha256"]
    )
    row["actions_sha256"] = write_json(folder / "actions.json", actions)

    receipt = inspect(package, diagnose=True)
    if payload == "business_answer":
        assert receipt["status"] == "synthetic_only"
        assert receipt["input_issues"] == []
    else:
        assert receipt["status"] == "rejected_invalid_input"
        assert receipt["input_issues"] == [
            {"case_ordinal": 1, "code": "export_metadata_in_input"}
        ]
        assert "hidden-layout" not in json.dumps(receipt)
        with pytest.raises(ValueError, match="Invalid registered input or provenance"):
            inspect(package)


def test_declared_capture_is_conditional_even_when_checks_pass(package):
    root, _, intake, _ = package
    row = intake["cases"][0]
    folder = root / "cases" / row["case_id"]
    snapshot = json.loads((folder / "snapshot.json").read_bytes())
    snapshot["source_kind"] = "actual_capture"
    row["snapshot_sha256"] = write_json(folder / "snapshot.json", snapshot)
    actions = json.loads((folder / "actions.json").read_bytes())
    actions["snapshot_sha256"] = row["snapshot_sha256"]
    row["actions_sha256"] = write_json(folder / "actions.json", actions)
    intake["evidence_kind"] = "actual_capture"
    assert inspect(package)["status"] == "conditional_on_custodian_attestation"


def test_history_excludes_same_family_and_normalized_request(package):
    _, _, intake, history = package
    row = intake["cases"][0]
    historical = history["runs"][0]["cases"][0]
    historical["family_id"] = row["family_id"]
    historical["query_fingerprint"] = query_fingerprint("合成题， 显示活动并查看详情")
    historical["snapshot_sha256"] = row["snapshot_sha256"]
    receipt = inspect(package)
    assert receipt["status"] == "rejected_known_overlap"
    assert receipt["known_overlaps"] == [
        {
            "case_ordinal": 1,
            "run_id": "prior",
            "matches": ["family_id", "query_fingerprint", "snapshot_sha256"],
        },
    ]


def test_two_new_siblings_stay_in_one_family(package):
    root, _, intake, _ = package
    intake["cases"].append(put_case(root, 2, query="合成题，查看第二个活动"))
    receipt = inspect(package, expected_count=2)
    assert receipt["cases"] == 2
    assert receipt["families"] == 1


def test_history_keeps_collisions_even_without_original_snapshots(package):
    _, _, intake, history = package
    old = history["runs"][0]["cases"][0]
    old.update(
        snapshot_sha256=None,
        actions_sha256=None,
        family_id=intake["cases"][0]["family_id"],
    )
    receipt = inspect(package)
    assert receipt["status"] == "rejected_known_overlap"
    assert receipt["known_overlaps"][0]["matches"] == ["family_id"]
    assert receipt["history_fingerprint_coverage"]["prior"] == {
        "cases": 1,
        "family_id": 1,
        "snapshot_sha256": 0,
        "actions_sha256": 0,
    }
    old["request_sha256"] = None
    with pytest.raises(ValueError, match="Invalid historical identity fingerprint"):
        inspect(package)


def test_unmapped_historical_family_remains_unresolved_and_still_matches_exact_inputs(
    package,
):
    _, _, intake, history = package
    old = history["runs"][0]["cases"][0]
    old["family_id"] = None
    receipt = inspect(package)
    assert receipt["status"] == "incomplete_history_family_coverage"
    assert receipt["history_fingerprint_coverage"]["prior"]["family_id"] == 0
    old["request_sha256"] = intake["cases"][0]["request_sha256"]
    receipt = inspect(package)
    assert receipt["status"] == "rejected_known_overlap"
    assert receipt["known_overlaps"][0]["matches"] == ["request_sha256"]


def test_rejects_duplicate_within_new_cohort(package):
    root, _, intake, _ = package
    intake["cases"].append(put_case(root, 2))
    with pytest.raises(ValueError, match="Duplicate normalized request"):
        inspect(package, expected_count=2)


@pytest.mark.parametrize(
    ("field", "error"),
    [
        ("independent_custody", "Incomplete independent custody"),
        ("history_covers_declared_runs", "Incomplete independent custody"),
        ("family_ids_reconciled_with_history", "Incomplete independent custody"),
        ("no_prior_developer_or_model_exposure", "Incomplete independent custody"),
        ("answers_kept_separate", "Incomplete independent custody"),
    ],
)
def test_rejects_missing_independence_attestations(package, field, error):
    package[2]["attestation"][field] = False
    with pytest.raises(ValueError, match=error):
        inspect(package)


def test_rejects_availability_at_freeze(package):
    package[2]["cases"][0]["first_available_to_experiment_at_utc"] = FREEZE
    with pytest.raises(ValueError, match="attested blind window"):
        inspect(package)


def test_rejects_case_path_traversal(package):
    package[2]["cases"][0]["case_id"] = "../history"
    with pytest.raises(ValueError, match="Invalid cohort case"):
        inspect(package)


def test_rejects_answer_entry_and_changed_required_hash(package):
    root, _, intake, _ = package
    folder = root / "cases" / intake["cases"][0]["case_id"]
    forbidden = folder / "answer.json"
    forbidden.write_text("synthetic")
    with pytest.raises(ValueError, match="Invalid registered input"):
        inspect(package)
    forbidden.unlink()
    (folder / "request.json").write_text("{}")
    with pytest.raises(ValueError, match="Invalid registered input"):
        inspect(package)


def test_rejects_action_parameters_from_another_snapshot(package):
    root, _, intake, _ = package
    row = intake["cases"][0]
    actions_file = root / "cases" / row["case_id"] / "actions.json"
    actions = json.loads(actions_file.read_bytes())
    actions["parameters"][ACTION_PATH] = 2
    row["actions_sha256"] = write_json(actions_file, actions)
    with pytest.raises(ValueError, match="Invalid registered input"):
        inspect(package)


def test_requires_declared_run_count_and_matching_pins(package):
    with pytest.raises(ValueError, match="Missing declared history run"):
        inspect(package, expected_history_run_ids=["prior", "another-prior"])
    with pytest.raises(ValueError, match="Registered digest mismatch"):
        inspect(package, history_sha256=sha256(b"wrong history"))
    with pytest.raises(ValueError, match="registered case count"):
        inspect(package, expected_count=3)
