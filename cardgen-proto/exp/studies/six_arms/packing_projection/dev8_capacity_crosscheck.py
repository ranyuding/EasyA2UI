"""Check all leaf breakpoints against the frozen 37-task prover and rerun
ownership minima without a 150vp height cutoff on cases not already excluded.
"""

import argparse
import importlib.util
import json
from pathlib import Path

if __package__:
    from . import dev8_capacity_bounds as base
    from .dev8_capacity_ownership import owner_fronts
else:
    import dev8_capacity_bounds as base
    from dev8_capacity_ownership import owner_fronts


def compare(vault_cert, shared, common, old_file):
    reg = json.loads(
        base.verified(common / "registration-v2.private.json", base.REGISTRATION)
    )
    base.verified(old_file, base.SOURCE37)
    spec = importlib.util.spec_from_file_location("dev8_original_37_prover", old_file)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    stage = old.ex.engine.program
    base.verified(Path(stage.__file__), reg["source_pins"]["program_stages"])
    base.verified(stage.SNAPSHOT / "measure.py", base.MEASURE)
    base.verified(stage.REGULAR, base.REGULAR)
    base.verified(stage.BOLD, base.BOLD)
    cases = json.loads(vault_cert.read_bytes())
    if reg["cases"] != [r["case"] for r in cases] or (old.PAD, old.GAP, old.Q) != (
        base.PAD,
        base.GAP,
        base.Q,
    ):
        raise ValueError("Incompatible registration or normalization")
    rows = []
    total = 0
    for r in cases:
        c = r["case"]
        folder = shared / "cases" / c["task_id"] / "shared"
        content = json.loads(
            base.verified(folder / "content.json", c["content_sha256"])
        )
        base.verified(folder / "selected_source.json", c["selected_source_sha256"])
        width, height = stage._canvas(c["size"])
        if height != old.MAX_HEIGHT:
            raise ValueError("Legacy proof assumes a 150vp-high canvas")
        old.WIDTH = (width - 2 * old.PAD) * old.Q
        entries, action_refs = stage._index(content)
        if [row["ref"] for row in r["leaves"]] != list(entries):
            raise ValueError("Mismatched references")
        all_states = []
        for row in r["leaves"]:
            ref = row["ref"]
            node = {"ref": ref, "kind": "button" if ref in action_refs else "text"}
            states = tuple((w, h) for w, h, _ in old.leaf_states(node, entries))
            if (
                states != tuple(map(tuple, row["frontier_units"]))
                or row["kind"] != node["kind"]
            ):
                raise ValueError("Independent wrap calculations differ")
            all_states.append(states)
            total += 1
        bounds = base.capacity(tuple(all_states), width, height)
        if bounds != r["bounds"]:
            raise ValueError("Stale capacity certificate")
        if not bounds["free_excluded"]:
            free, title = owner_fronts(content, r["leaves"], old.WIDTH, float("inf"))
            rows.append(
                {
                    "size": c["size"],
                    "leaves": len(entries),
                    "entity_blocks_min_outer_height_vp": min(
                        (h + 2 * old.PAD for _, h, _ in free), default=None
                    ),
                    "entity_blocks_with_title_lane_min_outer_height_vp": min(
                        (h + 2 * old.PAD for _, h, _ in title), default=None
                    ),
                }
            )
    return {
        "registered_cases": len(cases),
        "leaf_frontiers_matching_original_37_prover": total,
        "basis": "Every retained wrap breakpoint and height; actual case width. No height cap on composite ownership minima; original per-leaf maxLines retained.",
        "owner_block_minima_for_cases_not_excluded_by_free_bound": sorted(
            rows, key=lambda r: (r["size"], r["leaves"])
        ),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("certificates", "shared", "common", "old-prover", "public-out"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    table = compare(args.certificates, args.shared, args.common, args.old_prover)
    base.save_once(args.public_out, table)
    print(table["leaf_frontiers_matching_original_37_prover"])


if __name__ == "__main__":
    main()
