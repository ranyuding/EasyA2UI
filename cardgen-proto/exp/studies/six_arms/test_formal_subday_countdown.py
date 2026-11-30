import json
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import formal_subday_countdown

    return formal_subday_countdown


def test_literal_screen_needs_a_positive_display_instruction(study):
    assert (
        study.request_status("显示剩余天数，同时展示时分秒的实时倒数。") == "explicit"
    )
    assert study.request_status("不需要同时展示时分秒的实时倒数。") == "screened_only"
    assert study.request_status("标题写时分秒，每秒刷新天气。") == "screened_only"
    assert study.request_status("当天会议持续几分钟？") == "outside"


def test_complete_day_numbers_and_time_labels_do_not_supply_a_value(study):
    nodes = [
        {"id": "root", "component": "Column", "children": ["a", "b"]},
        {"id": "a", "component": "Text", "content": "day"},
        {"id": "b", "component": "Text", "content": "unit"},
    ]
    assert (
        study.inspect_text(nodes, {"a": "15 天", "b": "时分秒倒数"})
        == "time_label_only"
    )
    assert (
        study.inspect_text(nodes, {"a": "15 天", "b": "开学倒计时"}) == "no_time_value"
    )
    for b in ("01:27:08", "3小时零八秒", "五分十秒", "9"):
        assert study.inspect_text(nodes, {"a": "15 天", "b": b}) == "unconfirmed"
    assert study.inspect_text(nodes, {"a": "15天"}) == "unconfirmed"
    assert (
        study.inspect_text(
            nodes + [{"id": "c", "component": "Timer"}], {"a": "15天", "b": "时分秒"}
        )
        == "unconfirmed"
    )
    nodes[1]["styles"] = {"backgroundImage": "clock"}
    assert study.inspect_text(nodes, {"a": "15天", "b": "时分秒"}) == "unconfirmed"


def test_public_reconciles_both_populations_and_rejects_reuse_as_independent(study):
    result = json.loads(study.TABLE.read_bytes())
    study.verify_public(result)
    assert result["cohorts"]["219/raw_first"]["direct_with_first_frame_omission"][
        "total"
    ] == {"pass": 0, "fail": 379, "unknown": 935}
    assert (
        result["cohorts"]["217/after_common_repair"][
            "direct_with_first_frame_omission"
        ]["total"]["fail"]
        == 378
    )
    result["capture_units_by_verdict"]["time_label_only"] += 1
    with pytest.raises(ValueError, match="Distinct"):
        study.verify_public(result)
