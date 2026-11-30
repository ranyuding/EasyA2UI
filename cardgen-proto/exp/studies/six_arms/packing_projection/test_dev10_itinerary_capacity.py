import json
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from six_arms.packing_projection import dev10_itinerary_capacity

    return dev10_itinerary_capacity


def leaf(audit, states):
    area, w, h = audit.minimum_area_box(states, 4)
    return {
        "min_extended_area_units": area,
        "width_units_at_minimum": w,
        "height_vp_at_minimum": h,
    }


def test_row_and_column_use_one_internal_gap_and_preserve_boundary(audit):
    q = audit.bounds.Q
    rows = [leaf(audit, [(6 * q, 8)]), leaf(audit, [(6 * q, 8)])]
    assert not audit.area_summary(rows, 16, 8, 0, 4)["excluded_by_area"]
    assert not audit.area_summary(rows, 6, 20, 0, 4)["excluded_by_area"]
    assert audit.area_summary(rows, 16, 7, 0, 4)["inner_height_lower_vp"] == 8
    rows[0] = leaf(audit, [(6 * q + 1, 8)])
    assert audit.area_summary(rows, 16, 8, 0, 4)["inner_height_lower_vp"] == 9


def test_choose_minimum_extended_area_across_all_wraps(audit):
    q = audit.bounds.Q
    assert leaf(audit, [(50 * q, 12), (18 * q, 24)])["width_units_at_minimum"] == 18 * q


def test_anonymous_leaf_table_recomputes_exactly_and_detects_changed_area(audit):
    path = (
        Path(__file__).resolve().parents[5]
        / "paper/out/tables/dev10_itinerary_capacity.json"
    )
    table = json.loads(path.read_bytes())
    audit.verify_table(table)
    roles = [(r["role"], r["size_fp"], r["weight"]) for r in table["anonymous_leaves"]]
    assert roles.count(("title", 12, 500)) == 1
    assert roles.count(("primary", 20, 700)) == 11
    assert roles.count(("support", 14, 400)) == 1
    assert table["area_certificate"]["outer_height_lower_vp"] == 308
    assert (
        table["area_certificate"]["minimum_combined_extended_area_units"] == 21_192_000
    )
    table["anonymous_leaves"][0]["min_extended_area_units"] += 1
    with pytest.raises(ValueError, match="Wrong leaf area"):
        audit.verify_table(table)
