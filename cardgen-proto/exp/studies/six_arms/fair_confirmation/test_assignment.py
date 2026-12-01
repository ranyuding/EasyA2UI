"""Check prospective order coverage without using any experimental case."""

from collections import Counter
from itertools import combinations, groupby

import pytest
from six_arms.fair_confirmation import assignment, runner


def test_one_full_block_controls_positions_all_predecessors_and_every_pair_order():
    sizes = {f"synthetic-{n}": "2x4" for n in range(6)}
    queue, receipt = assignment.assign(sizes)
    orders = [
        tuple(arm for _, arm in seats)
        for _, seats in groupby(queue, key=lambda row: row[0])
    ]
    assert len(orders) == 6
    assert all(set(order) == set(runner.ARMS) and len(order) == 6 for order in orders)
    wide = receipt["balance"]["2x4"]
    assert all(counts == [1] * 6 for counts in wide["position_counts"].values())
    assert len(wide["ordered_transitions"]) == 30
    assert set(wide["ordered_transitions"].values()) == {1}
    for a, b in combinations(runner.ARMS, 2):
        assert sum(order.index(a) < order.index(b) for order in orders) == 3


@pytest.mark.parametrize("small,wide", [(1, 1), (8, 11), (95, 124), (101, 118)])
def test_uneven_sizes_keep_the_primary_comparison_order_and_reproduce(small, wide):
    sizes = {
        f"synthetic-{n}": "2x2" if n < small else "2x4" for n in range(small + wide)
    }
    queue, receipt = assignment.assign(sizes)
    assert (queue, receipt) == assignment.assign(dict(reversed(list(sizes.items()))))
    assert Counter(queue) == {(case, arm): 1 for case in sizes for arm in runner.ARMS}
    for size, wanted in (("2x2", small), ("2x4", wide), ("all", small + wide)):
        row = receipt["balance"][size]
        assert row["cases"] == wanted
        assert abs(row["L4_before_L5"] - row["L5_before_L4"]) <= 1
        if size != "all":
            assert (
                max(row["ordered_transitions"].values())
                - min(row["ordered_transitions"].values())
                <= 1
            )
    assert "synthetic-0" not in repr(receipt)
