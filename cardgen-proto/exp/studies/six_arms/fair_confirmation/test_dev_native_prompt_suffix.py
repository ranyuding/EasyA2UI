import pytest
from six_arms.content_choice import transport
from six_arms.fair_confirmation.dev_native_prompt_suffix import suffix
from six_arms.fair_confirmation.dev_run import sha, write_new


@pytest.fixture
def previous_auth_stop(tmp_path):
    targets = [
        {
            "index": 1,
            "stage": "one_shot",
            "order": ("control", "native"),
            "messages": {"control": [{"role": "user", "content": "fixture"}]},
        },
        {"index": 2, "stage": "emit", "order": ("native", "control")},
    ]
    row = {
        "index": 1,
        "variant": "control",
        "assessment": {"status": "transport_unconfirmed"},
        "usage": None,
    }
    seat = tmp_path / "seats/01/control"
    stage = seat / "calls/one_shot"
    stage.mkdir(parents=True)
    write_new(seat / "result.json", row)
    write_new(
        tmp_path / "summary.json",
        {"assigned": 4, "accounted": 1, "rows": [row], "stop": {"http_status": 401}},
    )
    write_new(stage / "call.json", {"http_status": 401})
    write_new(
        stage / "seal.json",
        {
            "state": "failed",
            "receipt_sha256": sha(stage / "call.json"),
            "messages_sha256": transport.sha(
                transport.wire(targets[0]["messages"]["control"])
            ),
        },
    )
    return tmp_path, {"max_initial_intents": 4}, targets, sha(tmp_path / "summary.json")


def test_auth_suffix_preserves_all_and_only_unstarted_calls(previous_auth_stop):
    pending = suffix(*previous_auth_stop)
    assert [(t["index"], variant) for t in pending for variant in t["order"]] == [
        (1, "native"),
        (2, "native"),
        (2, "control"),
    ]


def test_auth_suffix_refuses_any_evidence_of_a_later_attempt(previous_auth_stop):
    root, *_ = previous_auth_stop
    (root / "seats/01/native").mkdir()
    with pytest.raises(ValueError, match="already has a receipt"):
        suffix(*previous_auth_stop)
