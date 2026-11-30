import importlib
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent))
    return importlib.import_module("dev80_input_eligibility")


def test_excludes_families_of_real_pilot_and_simulated_parents(audit):
    families = {"a": 1, "b": 1, "c": 2, "d": 2, "e": 3}
    old = [{"task_id": "a", "source": "dev"}, {"task_id": "sim-z", "source": "sim"}]
    assert audit.eligible(families, old, {"c"}, families) == ["e"]


def test_first_item_fixture_cannot_supply_other_indices(audit):
    schema = {"type": "array", "items": {"properties": {"n": {"sampleValue": 0}}}}
    assert audit.sampled(schema, ("0", "n")) == ("registry_first_item_fixture", 0)
    assert audit.sampled(schema, ("1", "n")) == ("index_without_concrete_sample", None)
    concrete = {"sampleValue": [{"n": 1}, {"n": 2}]}
    assert audit.sampled(concrete, ("1", "n")) == ("registry_sampleValue", 2)


def test_frame_source_wins_and_action_only_id_stays_out_of_display(audit):
    binding = {
        "capabilityId": "Read",
        "writeResultTo": "/data/events",
        "candidateOutputFields": ["/name"],
    }
    card = {
        "content": {
            "candidateDataBindings": [binding],
            "initialData": {"data": {"events": {"name": "N"}}},
            "candidateEventCandidates": [
                {"action": {"args": {"id": {"path": "/data/events/id"}}}}
            ],
        }
    }
    versions = {
        "v": {
            "Read": {
                "properties": {
                    "id": {"sampleValue": 0},
                    "name": {"sampleValue": "other"},
                }
            }
        }
    }
    display, hidden = audit.case_fields(card, ["v"], versions)
    assert display["source"] == "original_value:initialData" and display["value"] == "N"
    assert (
        hidden["action_reference"]
        and not hidden["display_candidate"]
        and hidden["value"] == 0
    )


def test_ambiguous_registry_and_age_of_clock_are_preserved(audit):
    binding = {"capabilityId": "X", "writeResultTo": "/data"}
    caps = {
        name: {"X": {"properties": {"v": {"sampleValue": value}}}}
        for name, value in (("a", 1), ("b", 2))
    }
    assert audit.resolve({"content": {}}, "/data/v", binding, list(caps), caps) == (
        "versions_disagree",
        None,
    )
    source = {"deviceInfo": {"time": "20261130000000000"}}
    assert (
        audit.clock_value(source, {"capabilityId": "GetCurrentTime"}, ("currentDate",))
        == "2026-11-30"
    )
    assert (
        audit.clock_value(source, {"capabilityId": "GetCurrentTime"}, ("updatedAt",))
        is None
    )
