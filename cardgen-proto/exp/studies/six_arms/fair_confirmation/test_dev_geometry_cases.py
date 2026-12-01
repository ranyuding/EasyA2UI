from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def loader(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms.fair_confirmation import dev_geometry_cases

    return dev_geometry_cases


def test_shared_families_cannot_cross_sizes_or_splits(loader):
    wide = [{"task_id": f"w{i}", "family_id": i, "size": "2x4"} for i in range(7)]
    small = [{"task_id": f"s{i}", "family_id": i, "size": "2x2"} for i in range(14)]
    cohort = loader._select(small + wide)

    assert cohort == loader._select(list(reversed(wide + small)))
    assert len({row["family_id"] for _, row in cohort}) == len(cohort) == 14
    assert Counter((split, row["size"]) for split, row in cohort) == {
        ("calibration", "2x2"): 3,
        ("calibration", "2x4"): 3,
        ("validation", "2x2"): 4,
        ("validation", "2x4"): 4,
    }
    with pytest.raises(ValueError, match="unique-family quota"):
        loader._select(small[:-1] + wide)


def test_receipts_cannot_resolve_to_unregistered_run_or_different_task(
    loader, tmp_path
):
    vault = tmp_path.resolve()
    origin = vault / "dev8_common_geometry_20261130" / "cases"
    args = {
        "payload_sha256": "0" * 64,
        "phase": "structure",
        "origin": "historical",
        "receipt_file": str(origin / "other-task/L5/calls/structure/call.json"),
    }
    with pytest.raises(ValueError, match="outside the registered development calls"):
        loader._structure_receipt(vault, "task", args)

    args["receipt_file"] = str(
        vault / "unregistered/cases/task/L5/calls/structure/call.json"
    )
    with pytest.raises(
        ValueError, match="does not belong to a registered development run"
    ):
        loader._structure_receipt(vault, "task", args)


def test_verified_archive_rejects_byte_changes(loader, tmp_path):
    path = tmp_path / "payload.json"
    initial = b"{}"
    digest = loader._sha256(initial)
    path.write_bytes(initial)
    assert loader._verified(path, digest) == initial

    path.write_bytes(b"{}\n")
    with pytest.raises(ValueError, match="Archived development bytes differ"):
        loader._verified(path, digest)
