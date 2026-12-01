"""The continuation may send only unstarted seats."""

import pytest
from six_arms.fair_confirmation.dev_continue import remaining
from six_arms.fair_confirmation.dev_run import sha, write_new


def fixture(tmp_path, *, error="ConnectTimeout", http_status=None):
    queue = [["dev", "L4"], ["dev", "L5"]]
    seed = tmp_path / "seats" / "dev" / "L4"
    call = seed / "calls" / "structure"
    call.mkdir(parents=True)
    write_new(
        seed / "result.json",
        {
            "arm": "L4",
            "source_sha256": "source",
            "status": "transport_unconfirmed",
            "failed_stage": "structure",
        },
    )
    write_new(
        call / "call.json",
        {"error_class": error, "http_status": http_status, "request_id": None},
    )
    write_new(
        call / "seal.json",
        {"state": "failed", "receipt_sha256": sha(call / "call.json")},
    )
    summary = tmp_path / "summary.json"
    write_new(
        summary, {"seats_observed": 1, "stop_reason": {"http_status": http_status}}
    )
    return {"queue": queue, "roster": {"dev": {"source_sha256": "source"}}}, summary


@pytest.mark.parametrize("kind", ["ConnectTimeout", "ConnectError"])
def test_a_connection_failure_leaves_only_never_started_seats(tmp_path, kind):
    plan, summary = fixture(tmp_path, error=kind)
    previous, residual = remaining(tmp_path, plan, sha(summary))
    assert len(previous) == 1 and previous[0][1]["status"] == "transport_unconfirmed"
    assert residual == [["dev", "L5"]]


@pytest.mark.parametrize("error,status", [("ReadTimeout", None), ("ValueError", 401)])
def test_a_different_transport_failure_cannot_be_resumed(tmp_path, error, status):
    plan, summary = fixture(tmp_path, error=error, http_status=status)
    with pytest.raises(ValueError):
        remaining(tmp_path, plan, sha(summary))


def test_an_already_started_seat_cannot_be_reissued(tmp_path):
    plan, summary = fixture(tmp_path)
    (tmp_path / "seats" / "dev" / "L5").mkdir()
    with pytest.raises(ValueError, match="already has a directory"):
        remaining(tmp_path, plan, sha(summary))
