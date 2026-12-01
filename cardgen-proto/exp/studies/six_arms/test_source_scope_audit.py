from copy import deepcopy

from six_arms.source_scope_audit import audit_missing_owners


def fixture():
    snapshot = {"feed": {"entries": [{"title": "甲", "n": 0}, {"n": 1}], "n": 2}}
    paths = (
        ("/feed/entries/0/title", "甲"),
        ("/feed/entries/0/n", 0),
        ("/feed/entries/1/n", 1),
        ("/feed/n", 2),
    )
    content = {
        "items": [
            {"id": "f1", "path": paths[0][0], "entity": "甲"},
            *[
                {"id": f"f{i}", "path": path, "entity": ""}
                for i, (path, _) in enumerate(paths[1:], 2)
            ],
            {"id": "f5", "literal": "列表", "entity": ""},
        ],
        "actions": [{"id": "a1", "path": paths[1][0], "entity": ""}],
    }
    wire = {
        "data_capabilities": [
            {
                "writeResultTo": "/feed",
                "candidateOutputFields": [
                    path.removeprefix("/feed") for path, _ in paths
                ],
            }
        ],
        "fields": [
            {"path": path, "has_sample": True, "value": value} for path, value in paths
        ],
    }
    return content, wire, snapshot


def test_separate_records_aggregate_and_missing_static_or_action_owner():
    content, wire, snapshot = fixture()
    original = deepcopy(content)
    evidence = audit_missing_owners(content, wire, snapshot)
    assert [(row["ref"], row.get("record_path")) for row in evidence] == [
        ("f2", "/feed/entries/0"),
        ("f3", "/feed/entries/1"),
        ("f4", None),
        ("f5", None),
        ("a1", None),
    ]
    assert [row.get("binding_index") for row in evidence] == [0, 0, 0, None, None]
    assert content == original


def test_overlap_and_changed_or_missing_samples_keep_owner_unknown():
    content, wire, snapshot = fixture()
    wire["data_capabilities"].append(
        {"writeResultTo": "/feed/entries", "candidateOutputFields": ["/0/n"]}
    )
    wire["fields"][2]["value"] = True
    wire["fields"][3]["has_sample"] = False
    evidence = audit_missing_owners(content, wire, snapshot)
    assert [row["status"] for row in evidence] == [
        "producer_not_unique",
        "sample_not_verified",
        "sample_not_verified",
        "no_selected_binding",
        "no_selected_binding",
    ]
