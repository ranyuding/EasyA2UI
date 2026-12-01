from six_arms.formal_clock_readout import closed_source, request_class


def test_clock_requirement_does_not_count_negated_or_date_only_requests():
    assert request_class("做一张卡片，展示当前时间和星期") == "explicit"
    assert request_class("不要显示当前时间，只显示日期") == "screened_only"
    assert request_class("显示当前日期、时间和星期") == "explicit"
    assert request_class("显示当前日期和星期") == "outside"


def test_closed_clock_witness_excludes_unmapped_or_literal_clock_values():
    date = "/data/time/currentDate"
    text = {"component": "Text", "id": "label", "content": {"path": date}}
    graph = {"components": [text]}
    assert closed_source(graph, {date: "示例"}) == {"label": "Text"}
    assert closed_source(graph, {date: "周一 8:10"}) is None
    for value in ("8:10", "十点半", "Ten o’clock", {"path": "/data/time/currentTime"}):
        text["content"] = value
        assert closed_source(graph, {date: "示例"}) is None
