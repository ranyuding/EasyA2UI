"""Compare the relaxed solver with brute-force shape/order enumeration."""

import itertools
import unittest

from six_arms.packing_projection.dev8_capacity_bounds import (
    GAP,
    PAD,
    Q,
    area_height,
    capacity,
)
from six_arms.packing_projection.dev8_capacity_ownership import owner_fronts


def enumerate_shapes(sequence):
    if len(sequence) == 1:
        return set(sequence[0])
    boxes = set()
    for cut in range(1, len(sequence)):
        for w, h in enumerate_shapes(sequence[:cut]):
            for x, y in enumerate_shapes(sequence[cut:]):
                boxes.update(((max(w, x), h + GAP + y), (w + GAP * Q + x, max(h, y))))
    return boxes


def minimum(boxes, width, height):
    return min(
        (h + 2 * PAD for w, h in boxes if w <= width and h <= height), default=None
    )


class CapacityTests(unittest.TestCase):
    def test_unpruned_exhaustive_trees_match_all_constraints(self):
        leaves = (
            ((18 * Q, 20),),
            ((20 * Q + 1, 43), (45 * Q, 24)),
            ((10 * Q, 34), (25 * Q, 16)),
            ((20 * Q + 1, 43), (45 * Q, 24)),
        )
        free = set()
        for seq in itertools.permutations(leaves):
            free.update(enumerate_shapes(seq))
        title = set()
        for body in itertools.permutations(leaves[1:]):
            for w, h in enumerate_shapes(body):
                title.add((max(w, leaves[0][0][0]), h + GAP + leaves[0][0][1]))
        for canvas_width in (45, 80, 95, 150):
            width = (canvas_width - 2 * PAD) * Q
            for canvas_height in (60, 87, 150):
                height = canvas_height - 2 * PAD
                bounds = capacity(leaves, canvas_width, canvas_height)
                self.assertEqual(
                    bounds["free_min_if_fits_vp"], minimum(free, width, height)
                )
                self.assertEqual(
                    bounds["title_own_row_min_if_fits_vp"],
                    minimum(title, width, height),
                )
                self.assertEqual(
                    bounds["input_order_min_vp"],
                    minimum(enumerate_shapes(leaves), width, float("inf")),
                )
                optimistic = area_height(leaves, width)
                for w, h in free:
                    if w <= width:
                        self.assertLessEqual(optimistic, h)

    def test_infeasible_leaf_excludes_without_dropping_the_ref(self):
        bound = capacity((((Q * 8, 20),), ()), 150, 150)
        self.assertTrue(bound["free_excluded"])
        self.assertTrue(bound["title_own_row_excluded"])
        self.assertTrue(bound["input_order_excluded"])

    def test_limit_includes_exactly_full_canvas_and_fractional_widths(self):
        leaves = (((60 * Q + 1, 130),), ((66 * Q - 1, 130),))
        self.assertEqual(capacity(leaves, 150, 150)["free_min_if_fits_vp"], 150)
        self.assertTrue(capacity(leaves, 149, 150)["free_excluded"])
        self.assertTrue(capacity(leaves, 150, 149)["free_excluded"])

    def test_owner_groups_contain_both_their_facts_and_their_action(self):
        content = {
            "items": [{"id": "x", "entity": "X"}, {"id": "y", "entity": "Y"}],
            "actions": [{"id": "op", "entity": "X"}],
        }
        leaves = [
            {"ref": ref, "frontier_units": [(22 * Q, 20)]}
            for ref in ("title", "x", "y", "op")
        ]

        def subtrees(node):
            if node[0] == "leaf":
                return [{node[1]}]
            a, b = subtrees(node[1]), subtrees(node[2])
            return a + b + [a[-1] | b[-1]]

        grouped, headed = owner_fronts(content, leaves, 80 * Q, 80)
        self.assertTrue(grouped and headed)
        for _, _, tree in (*grouped, *headed):
            seen = subtrees(tree)
            self.assertIn({"x", "op"}, seen)
            self.assertEqual(seen[-1], {"title", "x", "y", "op"})
        for _, _, tree in headed:
            self.assertEqual(tree[0], "column")
            self.assertEqual(tree[1][:2], ("leaf", "title"))


if __name__ == "__main__":
    unittest.main()
