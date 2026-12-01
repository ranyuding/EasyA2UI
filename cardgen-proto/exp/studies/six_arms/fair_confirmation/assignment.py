"""Balance six conditions by position and immediate predecessor within card size."""

import random
from collections import Counter, defaultdict
from itertools import pairwise, permutations

from .runner import ARMS

SCHEME = "six-arm-size-stratified-v1"
SEED = 20261124
SIZES = ("2x2", "2x4")
# Reversal equals a shift by three. All five nonzero shifts occur between neighbors.
WILLIAMS = (0, 1, 5, 2, 4, 3)


def _paired_orders(rng, labels, l4_first):
    shifts = [0, 1, 2]
    rng.shuffle(shifts)
    orders = []
    for shift in shifts:
        sequence = tuple(
            labels[(position + shift) % len(ARMS)] for position in WILLIAMS
        )
        if (sequence.index("L4") < sequence.index("L5")) != l4_first:
            sequence = sequence[::-1]
        orders.extend((sequence, sequence[::-1]))
    return orders


def assign(sizes):
    """Return a deterministic paired queue and an anonymous balance report."""
    if not sizes or any(size not in SIZES for size in sizes.values()):
        raise ValueError("Assignment requires registered 2x2 or 2x4 cases")
    by_size = defaultdict(list)
    for case, size in sorted(sizes.items()):
        by_size[size].append(case)

    assigned = []
    primary_delta = 0
    for size in SIZES:
        cases = by_size[size]
        rng = random.Random(f"{SCHEME}:{SEED}:{size}")
        rng.shuffle(cases)
        labels = list(ARMS)
        rng.shuffle(labels)
        for start in range(0, len(cases), len(ARMS)):
            l4_first = primary_delta < 0 if primary_delta else rng.choice((True, False))
            orders = _paired_orders(rng, labels, l4_first)
            for case, order in zip(cases[start : start + len(ARMS)], orders):
                primary_delta += 1 if order.index("L4") < order.index("L5") else -1
                assigned.append((case, order))

    random.Random(f"{SCHEME}:{SEED}:joint").shuffle(assigned)
    balance = {}
    for size in (*SIZES, "all"):
        orders = [
            order for case, order in assigned if size == "all" or sizes[case] == size
        ]
        positions = Counter(
            (arm, position) for order in orders for position, arm in enumerate(order)
        )
        predecessors = Counter(pair for order in orders for pair in pairwise(order))
        transitions = {
            f"{a}->{b}": predecessors[a, b] for a, b in permutations(ARMS, 2)
        }
        cells = {
            arm: [positions[arm, position] for position in range(len(ARMS))]
            for arm in ARMS
        }
        l4_first = sum(order.index("L4") < order.index("L5") for order in orders)
        if abs(2 * l4_first - len(orders)) > 1:
            raise ValueError("The primary comparison order is not balanced")
        full_blocks, remainder = divmod(len(orders), len(ARMS))
        if size != "all" and any(
            not full_blocks <= count <= full_blocks + bool(remainder)
            for count in (
                *transitions.values(),
                *(cell for arm in cells.values() for cell in arm),
            )
        ):
            raise ValueError(
                "Positions or immediate predecessors are not balanced within size"
            )
        balance[size] = {
            "cases": len(orders),
            "L4_before_L5": l4_first,
            "L5_before_L4": len(orders) - l4_first,
            "position_counts": cells,
            "ordered_transitions": transitions,
        }
    return [(case, arm) for case, order in assigned for arm in order], {
        "scheme": SCHEME,
        "seed": SEED,
        "balance": balance,
    }
