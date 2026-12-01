"""Exercise the development tuning queue with synthetic provider replies only."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

PLAN = "registered-plan"


@pytest.fixture
def local_round(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms.fair_confirmation import dev_geometry_tuning as tuning

    cases = [
        {"case_id": key, "size": "2x2", "split": split, "structure": {}}
        for key, split in (
            ("cal-1", "calibration"),
            ("cal-2", "calibration"),
            ("val-1", "validation"),
        )
    ]
    frozen = {
        case["case_id"]: (
            {},
            {},
            {
                variant: [
                    {"role": "user", "content": f"{case['case_id']}/{variant}"},
                ]
                for variant in tuning.VARIANTS
            },
        )
        for case in cases
    }
    calls = []

    def _program_pair(reference, structure):
        return {
            "same_solution": True,
            "status": "fit",
            "solver_ms_median": {variant: 0.0 for variant in tuning.VARIANTS},
        }

    monkeypatch.setattr(tuning, "_program_pair", _program_pair)
    monkeypatch.setattr(
        tuning.geometry,
        "evaluate_model_response",
        lambda *args: {"status": "fit", "geometry": None},
    )

    def run(split, *, plan_pin=PLAN, stop_at=None, stop_http=401):
        def issue(stage, messages):
            calls.append(messages[0]["content"])
            if calls[-1] == stop_at:
                raise tuning.transport.TransportUncertain(
                    "synthetic stop", {"http_status": stop_http}
                )
            return {
                "raw": "synthetic response",
                "receipt": {
                    "stage": stage,
                    "http_status": 200,
                    "returned_model": "synthetic",
                    "request_id": str(len(calls)),
                },
            }

        issue.transport_origin = "synthetic"
        return tuning.execute_split(
            SimpleNamespace(model=object()),
            cases,
            frozen,
            tmp_path,
            split,
            issue,
            plan_pin,
        )

    return SimpleNamespace(
        run=run, calls=calls, output=tmp_path, transport=tuning.transport
    )


def test_validation_requires_complete_calibration_of_the_same_plan(local_round):
    receipt = local_round.output / "calibration.receipt.json"
    with pytest.raises(FileNotFoundError):
        local_round.run("validation")
    for pin, complete in ((PLAN, False), ("different-plan", True)):
        receipt.write_text(
            json.dumps({"all_model_seats_accounted": complete, "plan_sha256": pin}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="Seal all calibration attempts"):
            local_round.run("validation")

    assert not local_round.calls
    assert not (local_round.output / "validation.receipt.json").exists()


def test_completed_same_plan_opens_validation_and_neither_split_reissues(local_round):
    calibration = local_round.run("calibration")
    assert calibration["all_model_seats_accounted"]
    assert calibration["accounted_model_seats"] == 4
    assert local_round.run("validation")["accounted_model_seats"] == 2
    original_calls = local_round.calls.copy()
    assert original_calls[-2:] == ["val-1/baseline", "val-1/tuned"]

    for split in ("calibration", "validation"):
        receipt_path = local_round.output / f"{split}.receipt.json"
        before = receipt_path.read_bytes()
        with pytest.raises(ValueError, match="Development split already sealed"):
            local_round.run(split)
        assert receipt_path.read_bytes() == before
    assert local_round.calls == original_calls


@pytest.mark.parametrize("status", [401, 402, 403, 429])
def test_stop_retains_attempted_seat_and_full_denominator(local_round, status):
    result = local_round.run("calibration", stop_at="cal-1/baseline", stop_http=status)
    assert local_round.calls == ["cal-1/baseline"]
    assert result["stopped_http_status"] == status
    assert result["assigned_cases"] == 2
    assert result["assigned_model_seats"] == 4
    assert result["accounted_model_seats"] == 1
    assert not result["all_model_seats_accounted"]
    assert result["aggregate"]["model_status"]["baseline"] == {
        "transport_unconfirmed": 1
    }
    ledger = local_round.transport.physical_ledger(
        local_round.output / "calibration/cal-1/baseline"
    )
    assert ledger["unique_local_intents"] == 1
    assert ledger["records"][0]["receipt"]["http_status"] == status
    assert not (local_round.output / "calibration/cal-1/tuned").exists()
    assert not (local_round.output / "calibration/cal-2").exists()


def test_stop_on_last_calibration_seat_still_blocks_validation(local_round):
    result = local_round.run("calibration", stop_at="cal-2/baseline")
    assert result["all_model_seats_accounted"]
    assert result["stopped_http_status"] == 401
    with pytest.raises(ValueError, match="calibration"):
        local_round.run("validation")
    assert len(local_round.calls) == 4
