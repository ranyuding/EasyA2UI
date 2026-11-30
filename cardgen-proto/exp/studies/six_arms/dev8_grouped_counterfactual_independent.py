"""Bounded offline search with independent row/column choices for each owned record."""

import argparse
import hashlib
import itertools
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import dev8_grouped_counterfactual_replay as prior
from six_arms import dev8_grouped_counterfactual_trees as family
from six_arms.fixed_content_repeats import check
from six_arms.formal_web_geometry import encode, write_once
from six_arms.paired_delivery_bounds import verified

PARENT = "3d2fdfc83ecad610569ec252a699939cb1d45295caaa451ccb05c95f1c6205de"
LIMIT = 20000
TABLE = prior.ROOT / "dev8_grouped_counterfactual_independent.json"


@cache
def shapes(ids, parent=None):
    if len(ids) == 1:
        return (ids[0],)
    all_shapes = []
    for axis in ("row", "column"):
        if axis == parent:
            continue
        for count in range(len(ids), 1, -1):
            for cuts in itertools.combinations(range(1, len(ids)), count - 1):
                bounds = (0, *cuts, len(ids))
                blocks = [shapes(ids[a:b], axis) for a, b in itertools.pairwise(bounds)]
                all_shapes.extend((axis, parts) for parts in itertools.product(*blocks))
    return tuple(all_shapes)


def make_tree(shape, leaves):
    if isinstance(shape, int):
        return leaves[shape]
    axis, children = shape
    return {"kind": axis, "children": [make_tree(s, leaves) for s in children]}


def menus(content):
    groups = family.entities(content)
    internals = []
    for g in groups.values():
        leaves = [family.leaf("text", x) for x in g["primary"] + g["support"]]
        leaves.extend(family.leaf("button", x) for x in g["action"])
        internals.append(
            [make_tree(s, leaves) for s in shapes(tuple(range(len(leaves))))]
        )
    check(bool(content["title"]), "Expected frozen title")
    outlines = [
        s
        for s in shapes(tuple(range(len(groups) + 1)))
        if not (s[0] == "column" and s[1][0] == 0)
    ]
    return outlines, internals


def proposals(content):
    outlines, internals = menus(content)
    count = 0
    for blocks in itertools.product(*internals):
        leaves = (family.leaf("text", "title"), *blocks)
        for outer in outlines:
            if count == LIMIT:
                return
            yield {"root": make_tree(outer, leaves)}
            count += 1


def seal(vault):
    previous = vault / "dev8_grouped_counterfactual_20261130"
    data = json.loads(verified(previous / "registration.private.json", PARENT))
    verified(Path(prior.__file__), data["driver_source_sha256"])
    verified(Path(family.__file__), data["family_source_sha256"])
    case = next(c for c in data["cases"] if c["case"] == "C08")
    content, _ = prior.shared(vault, case)
    digest = hashlib.sha256()
    seen = set()
    for tree in proposals(content):
        family.verify_structure(content, tree)
        fingerprint = hashlib.sha256(family.encode_tree(tree)).digest()
        check(fingerprint not in seen, "Duplicate tree")
        seen.add(fingerprint)
        digest.update(fingerprint)
    out = vault / "dev8_independent_entity_20261130"
    out.mkdir(exist_ok=True)
    outer, inner = menus(content)
    reg = {
        "schema": "development-independent-entity-tree-search-v1",
        "parent_sha256": PARENT,
        "driver_sha256": prior.sha(Path(__file__).read_bytes()),
        "case": case,
        "eligible_internal_counts": [len(g) for g in inner],
        "eligible_exterior_count": len(outer),
        "budget": LIMIT,
        "planned": len(seen),
        "ordered_tree_digest": digest.hexdigest(),
        "scope": "Selected post hoc as the sole remaining case with a physical fit under the independent optimistic bound. Title is a distinct leaf and can share the width with one or more entire records; a full-width title-only first row is excluded. Each entity, its actions and all role/reference ordering are conserved. Enumerate all reduced ordered row/column trees for each entity independently, then separately all reduced ordered compositions of the title and entities. Each individual reduced tree suppresses nested like axes, but entity boundaries are preserved even when the exterior uses the same axis. Same-role and entity order are fixed. No tree supplies widths or styles. Stop at first complete unchanged pilot.fit certificate, exhaustive family, or registered numerical cap; for deterministic waves up to 64 already-dispatched trials can complete. No tuning, physical calls or device capture.",
    }
    write_once(out / "registration-v2.private.json", encode(reg))
    return out, reg


def init_worker(vault, case):
    global PILOT, CONTENT, SOURCE
    _, _, PILOT = prior.observations(vault)
    CONTENT, SOURCE = prior.shared(vault, case)


def score(tree):
    family.verify_structure(CONTENT, tree)
    fingerprint = prior.sha(family.encode_tree(tree))
    try:
        raw = PILOT.fit(tree, CONTENT, SOURCE)
    except ValueError as exc:
        return fingerprint, prior.failed_kind(str(exc)), str(exc), None
    return fingerprint, "passed", "", PILOT.native_bytes(raw)


def collect(vault, out, reg):
    case = reg["case"]
    content, _ = prior.shared(vault, case)
    generated = iter(proposals(content))
    counts, trace = Counter(), []
    witness = None
    with ProcessPoolExecutor(
        max_workers=4, initializer=init_worker, initargs=(vault, case)
    ) as pool:
        while witness is None and (batch := list(itertools.islice(generated, 64))):
            for tree, (digest, status, err, raw) in zip(
                batch, pool.map(score, batch, chunksize=8), strict=True
            ):
                counts[status] += 1
                trace.append({"tree_sha256": digest, "outcome": status, "reason": err})
                if raw is not None and witness is None:
                    write_once(out / "first_tree.private.json", encode(tree))
                    write_once(out / "first_native.jsonl", raw)
                    witness = {
                        "ordinal": len(trace),
                        "tree_sha256": digest,
                        "native_sha256": prior.sha(raw),
                    }
    write_once(out / "trace.private.json", encode(trace))
    if witness:
        write_once(out / "witness.private.json", encode(witness))
    result = {
        "schema": "development-independent-entity-tree-search-result-v1",
        "case": case["case"],
        "size": case["size"],
        "registration_sha256": prior.sha(encode(reg)),
        "rule": reg["scope"],
        "registered_cap": reg["budget"],
        "eligible_internal_counts": reg["eligible_internal_counts"],
        "eligible_exterior_count": reg["eligible_exterior_count"],
        "planned": reg["planned"],
        "attempted": len(trace),
        "outcomes": dict(sorted(counts.items())),
        "first_acceptable_ordinal": witness["ordinal"] if witness else None,
        "new_model_calls": 0,
        "new_device_calls": 0,
    }
    write_once(TABLE, encode(result))
    print(json.dumps(result, sort_keys=True), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("register", "collect"))
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--registration-sha256")
    args = parser.parse_args()
    out, reg = seal(args.vault)
    sha = prior.sha(encode(reg))
    print(
        sha,
        reg["planned"],
        reg["eligible_internal_counts"],
        reg["eligible_exterior_count"],
        flush=True,
    )
    if args.mode == "collect":
        check(args.registration_sha256 == sha, "Register before scoring")
        collect(args.vault, out, reg)


if __name__ == "__main__":
    main()
