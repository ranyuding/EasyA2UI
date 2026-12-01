"""Verify historical action receipt reuse with synthetic callbacks and tap windows."""

import json

import pytest
from six_arms import formal_action_receipt_reuse as reuse


def callback(level):
    return {"event": "synthetic.open", "arguments": {"level": level, "suffix": "day"}}


def test_candidate_ordinal_requires_the_complete_payload():
    request = {
        "candidateEventCandidates": [
            {"action": callback(True)},
            {"action": callback(1)},
            {"action": {"event": "synthetic.open", "arguments": {"level": 1}}},
        ]
    }
    assert reuse.candidate_ordinal(request, callback(1)) == "A2"


@pytest.mark.parametrize("choices", [[callback(True)], [callback(1), callback(1)]])
def test_candidate_ordinal_rejects_missing_or_duplicate_exact_match(choices):
    request = {"candidateEventCandidates": [{"action": action} for action in choices]}
    with pytest.raises(ValueError, match="one registered candidate"):
        reuse.candidate_ordinal(request, callback(1))


def tap_receipt(*markers):
    return {
        "before_ms": 100,
        "host_markers": [{"tag": tag, "ms": time} for tag, time in markers],
        "polls": [{"device_ms": 150}, {"device_ms": 200}],
    }


def test_only_confirmed_in_window_handler_rejection_changes_disposition():
    receipt = tap_receipt(("target_onclick", 120), ("unregistered_handler", 160))
    assert reuse.disposition(receipt, False) == "destination_not_observed"
    assert reuse.disposition(receipt, True) == "handler_rejection_observed"


@pytest.mark.parametrize(
    "markers",
    [
        [("target_onclick", 120)],
        [("unregistered_handler", 120), ("target_onclick", 160)],
        [("target_onclick", 160), ("unregistered_handler", 120)],
        [("target_onclick", 99), ("unregistered_handler", 160)],
        [("target_onclick", 120), ("unregistered_handler", 201)],
    ],
    ids=[
        "missing-marker",
        "swapped-tags",
        "reversed-time",
        "before-tap",
        "after-window",
    ],
)
def test_rejection_claim_requires_ordered_same_tap_markers(markers):
    with pytest.raises(ValueError, match="measured tap window"):
        reuse.disposition(tap_receipt(*markers), True)


def native_updates(*nodes):
    return (
        "\n".join(
            json.dumps({"updateComponents": {"components": [node]}}) for node in nodes
        )
    ).encode()


def test_native_callback_matches_the_named_node_only():
    expected = callback(1)
    clicked = {"id": "clicked", "onClick": [expected]}
    sibling = {"id": "sibling", "onClick": [callback(True)]}
    native = native_updates(clicked, sibling)
    reuse.check_native_callback(native, "clicked", expected)
    with pytest.raises(ValueError, match="Archived callback changed"):
        reuse.check_native_callback(native, "sibling", expected)
    with pytest.raises(ValueError, match="Archived callback changed"):
        reuse.check_native_callback(
            native_updates(clicked, clicked), "clicked", expected
        )
