"""Paired layout outcomes by the frozen size and selected-content strata."""

import argparse
import json
from collections import Counter
from pathlib import Path

from six_arms import fixed_content_sampling as sampling
from six_arms.public_layout_distributions import CELLS, POLICIES

PAIR_SHA = "67442c8bd70bb82a85b85a86d61208c801a4c5364ed1157ce9da5cb45a954651"
STRATEGIES = (
    "original",
    "legacy_compatible",
    "strict_model_native_order",
    "strict_original_order",
)


def paired_cells(rows, strategy):
    left, right = POLICIES[strategy]
    counts = Counter()
    for row in rows:
        a, b = row[left], row[right]
        sampling.require(type(a) is bool and type(b) is bool, "Missing paired verdict")
        counts[a, b] += 1
    return dict(
        zip(
            CELLS,
            (
                counts[key]
                for key in ((True, True), (True, False), (False, True), (False, False))
            ),
            strict=True,
        )
    )


def analyze(batch, request_index, originals_root=None):
    population = sampling.read_population(batch, request_index, originals_root)
    selection = json.loads(
        sampling.checked_bytes(
            batch / "fixed_content_repeat12_20261128/selection.private.json",
            sampling.SELECTION_SHA,
        )
    )
    sampling.require(
        sampling.digest(sampling.canonical(population))
        == selection["projected_pool_sha256"],
        "Fixed-content population differs from the frozen sampling pool",
    )
    original_draw, strata = sampling.draw(population)
    sampling.require(
        strata == selection["strata"] and original_draw == selection["cases"],
        "Strata or sampling population changed",
    )

    pairs = sampling.index_unique(
        json.loads(
            sampling.checked_bytes(
                batch / "same_content_l56_followup/paired187.private.json", PAIR_SHA
            )
        ),
        "task",
    )
    sampling.require(
        set(pairs) == {r["task"] for r in population}, "Pairing cohort differs"
    )
    for r in population:
        paired = pairs[r["task"]]
        sampling.require(
            all(paired[k] == r[k] for k in ("size", "family", "content_sha256")),
            "Cannot pair size, family, and selected content",
        )

    bands = []
    for size in sampling.SIZES:
        for _, band, members in sampling.size_bands(population, size):
            outcomes = [pairs[r["task"]] for r in members]
            bands.append(
                {
                    "size": size,
                    "band": band,
                    "load_range": [
                        min(r["load"] for r in members),
                        max(r["load"] for r in members),
                    ],
                    "tasks": len(members),
                    "families": len({r["family"] for r in members}),
                    "with_at_least_one_selected_action": sum(
                        r["n_actions"] > 0 for r in members
                    ),
                    "paired": {s: paired_cells(outcomes, s) for s in STRATEGIES},
                }
            )
    totals = {s: paired_cells(pairs.values(), s) for s in STRATEGIES}
    for s, cells in totals.items():
        sampling.require(
            all(sum(b["paired"][s][c] for b in bands) == cells[c] for c in CELLS),
            "Size-load partitions do not reproduce overall cells",
        )
    return {
        "scope": "Post-hoc descriptive comparison on fixed L5-selected content. Strata are those of the previously frozen repeat-sampling design. Rendered and human acceptance are separate endpoints.",
        "load": "Number of selected information items plus selected actions in the shared input; includes neither layout labels nor unselected candidates.",
        "allocated_tasks": 219,
        "fixed_contents": len(pairs),
        "without_fixed_content": 219 - len(pairs),
        "original_groups_in_fixed_content": len({r["family"] for r in population}),
        "source_sha256": {
            "paired_outcomes": PAIR_SHA,
            "strata_receipt": sampling.SELECTION_SHA,
            "request_index": sampling.REQUEST_INDEX_SHA,
        },
        "bands": bands,
        "totals": totals,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal_root", type=Path)
    parser.add_argument("request_index", type=Path)
    parser.add_argument("--originals-root", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            analyze(args.formal_root, args.request_index, args.originals_root), indent=2
        )
    )
