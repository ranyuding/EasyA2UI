import json
from pathlib import Path

import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import native_local_refresh_probe

    return native_local_refresh_probe


def test_fixtures_have_one_local_handler_and_three_bindings(probe):
    for indexed, path in ((False, "/fixture/level"), (True, "/fixture/items/0/level")):
        target, event, wire = probe.fixture(indexed)
        payload = json.loads(wire.splitlines()[1])["updateComponents"]
        buttons = [n for n in payload["components"] if n["component"] == "Button"]
        assert len(buttons) == 1 and buttons[0]["id"] == target
        assert (
            buttons[0]["onClick"]
            == [event]
            == [{"call": "setDataModel", "args": {"path": path, "value": probe.NEXT}}]
        )
        bindings = {
            c["id"]: c["content"]
            for c in payload["components"]
            if c["component"] == "Text"
        }
        assert bindings["probe_direct"] == {"path": path}
        assert "${" + path + "}" in bindings["probe_pointer"]
        assert "$__dataModel.fixture" in bindings["probe_dot"]
        assert bindings["probe_control"] == {"path": "/fixture/control"}


def test_activity_markers_are_limited_to_target_process_and_time(probe):
    log = (
        "1796102970.001 123 API onClick triggered: componentId=probe, handlers=1\n"
        "1796102970.116 999 API local function is not registered: setDataModel\n"
        "1796102970.116 123 API onClick triggered: componentId=probe, handlers=10\n"
        "1796102970.117 123 API onClick triggered: componentId=other, handlers=1\n"
        "1796102970.118 123 API onClick triggered: componentId=probe, handlers=1\n"
        "1796102970.119 123 API local function is not registered: setDataModel\n"
        '1796102970.121 123 API A2UI_RUN {"state":"RECEIVED"}'
    )
    assert probe.action_markers(log, "probe", "123", 1796102970115, 1796102970120) == [
        (1796102970118, "verified_synthetic_click"),
        (1796102970119, "setter_not_registered"),
    ]
