from six_arms.formal_three_day_forecast import classify_request, explicit_date_absence


def test_does_not_treat_three_day_rain_summary_as_daily_series():
    samples = {"/data/weather/daily/0/condition": "晴"}
    assert (
        classify_request("展示当前天气和未来3天预报", samples)[0] == "single_source_day"
    )
    assert (
        classify_request("显示未来三天的降雨概率", samples)[0]
        == "unassessed_request_or_registry"
    )
    assert (
        classify_request("不要展示当前天气和未来三天的预报", samples)[0]
        == "unassessed_request_or_registry"
    )


def test_literal_date_omission_must_exclude_alternate_readouts():
    dates = {(9, 1), (9, 2), (9, 3)}
    paths = {f"/data/weather/daily/{i}/rainProbabilityPercent" for i in range(3)}
    leaves = {
        "date": {
            "component": "Text",
            "content": {"path": "/data/weather/daily/0/date"},
        },
        "event": {
            "component": "Text",
            "content": {"path": "/data/calendar/events/0/dtStart"},
        },
    }
    assert explicit_date_absence(
        {"date": "8月16日 20%", "event": "日程 14:00"}, leaves, dates, paths
    )
    assert not explicit_date_absence(
        {"date": "9月2日 20%", "event": "日程 14:00"}, leaves, dates, paths
    )
    assert not explicit_date_absence(
        {"date": "明天 20%", "event": "日程 14:00"}, leaves, dates, paths
    )
    assert not explicit_date_absence(
        {"date": "8月16日 20%", "event": "14"}, leaves, dates, paths
    )
