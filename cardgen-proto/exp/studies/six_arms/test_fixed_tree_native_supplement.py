import json
from pathlib import Path

import pytest
from PIL import Image
from six_arms.fixed_tree_native import archive_tail
from six_arms.fixed_tree_native_supplement import (
    REGISTRATION,
    collect_one,
    compact,
    digest,
    first_warning,
    target_roster,
)


def test_targets_are_matched_by_case_and_bytes():
    pairs = [
        {"task": name, "program": {"first": value, "final": value}}
        for name, value in (("a", b"same"), ("b", b"same"), ("c", None))
    ]
    assert list(target_roster(pairs, {("a", digest(b"same")): [1]})) == ["b"]
    pairs[1]["program"]["first"] = b"different"
    with pytest.raises(ValueError, match="Different native artifacts"):
        target_roster(pairs, {})


def test_archive_relative_path_survives_relocation_and_rejects_traversal():
    path = Path("c") / "file" / "attempt-001" / "receipt.json"
    assert archive_tail("X:/custody/archive/" + path.as_posix(), 4, "c") == path
    with pytest.raises(ValueError, match="Unexpected archive"):
        archive_tail("X:/custody/../archive/" + path.as_posix(), 4, "c")


def test_only_first_complete_warning_is_classified():
    first = {
        "code": "ERROR_CODE_INVALID_VALUE",
        "itemType": "component",
        "itemName": "Text",
        "message": "Property content contains an invalid expression reference",
    }
    prefix = '2001: {"type":"schemaWarning","warningCount":4,"warnings":['

    def classify(fragment):
        return first_warning(
            {"state": "READY_WITH_WARNINGS", "warnings": [prefix + fragment]}
        )

    assert classify(json.dumps(first) + ',{"code":') == (
        "text_content_invalid_expression_reference",
        4,
    )
    assert classify(json.dumps(first)[:-2]) == ("unknown", 4)
    assert classify("{}," + json.dumps(first)) == ("unknown", 4)
    assert first_warning({"state": "READY", "warnings": []}) == ("none", None)


def test_partial_coverage_is_distinct_from_a_failed_paired_check():
    checks = {"both": 1, "neither": 0, "unresolved": 1}
    report = compact(
        {
            "coverage": {"both_artifacts": 3, "both_image_and_tree": 2},
            "paired_checks": {"boxes_inside": checks},
            "native_text_evidence_gaps_among_incomplete_paired_cards": {},
        }
    )
    assert report["pairs_without_both_image_and_tree"] == 1
    assert report["paired_checks"]["boxes_inside"] == checks


def test_raw_receipt_matching_and_crop_tampering(tmp_path):
    def save(name, data):
        (tmp_path / name).write_bytes(data)
        return digest(data)

    def payload(value):
        return json.dumps(value).encode()

    host = {"window_name": "test"}
    messages = [
        {},
        {
            "updateComponents": {
                "components": [
                    {"id": "root", "component": "Text", "content": "example"}
                ]
            }
        },
        {"updateDataModel": {"path": "/", "value": {}}},
    ]
    raw_hash = save("received-input.jsonl", b"\n".join(map(payload, messages)))
    tree = {
        "attributes": {"id": "a2ui_capture_root", "bounds": "[1,1][7,7]"},
        "children": [
            {
                "attributes": {
                    "id": "root",
                    "bounds": "[2,2][4,4]",
                    "type": "Text",
                    "visible": "true",
                    "opacity": "1",
                    "text": "example",
                }
            }
        ],
    }
    tree_hash = save("native-layout.json", payload(tree))
    pic = Image.new("RGB", (8, 8), "blue")
    pic.save(tmp_path / "screen.jpeg")
    with Image.open(tmp_path / "screen.jpeg") as src:
        src.crop((1, 1, 7, 7)).save(tmp_path / "card.png")
    row = {"task": "a", "vp": [150, 150], "input_sha256": raw_hash}
    record = {
        **row,
        "host": host,
        "arm": "same-tree-program-geometry",
        "clicks_executed": 0,
        "registration_sha256": REGISTRATION,
        "run_id": "test-run",
        "status": "captured",
        "foreground": {"window": "test"},
        "started": "2026-11-20T10:00:00+00:00",
        "captured_utc": "2026-11-20T10:00:02+00:00",
        "terminal": {
            "state": "READY",
            "runId": "test-run",
            "widthVp": 150,
            "heightVp": 150,
            "cropPx": {"left": 1, "top": 1, "width": 6, "height": 6},
        },
        "tree_sha256": tree_hash,
        "screen_px": [8, 8],
        "full_sha256": digest((tmp_path / "screen.jpeg").read_bytes()),
        "screenshot_sha256": digest((tmp_path / "card.png").read_bytes()),
        "input_return_sha256": raw_hash,
    }
    save("receipt.json", payload(record))
    _, _, evidence, metrics = collect_one(tmp_path, row, host, {})
    assert evidence["leaves"] == [{"state": "match"}] and all(metrics.values())
    tree["attributes"]["bounds"] = "[0,0][7,7]"
    record["tree_sha256"] = save("native-layout.json", payload(tree))
    save("receipt.json", payload(record))
    assert collect_one(tmp_path, row, host, {})[2:] == (None, None)
    with pytest.raises(ValueError, match="Capture differs"):
        collect_one(tmp_path, {**row, "task": "b"}, host, {})
    Image.new("RGB", (6, 6), "red").save(tmp_path / "card.png")
    record["screenshot_sha256"] = digest((tmp_path / "card.png").read_bytes())
    save("receipt.json", payload(record))
    with pytest.raises(ValueError, match="exact host crop"):
        collect_one(tmp_path, row, host, {})
