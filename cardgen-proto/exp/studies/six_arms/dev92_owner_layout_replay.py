"""Replay independent, ordered whole-record layouts on the frozen DEV92 roster."""

import argparse
import hashlib
import importlib
import json
import sys
from pathlib import Path
from time import perf_counter

from . import dev_fixed_tree_fit, dev_owner_layouts, dev_width_search
from .dev92_width_replay import PINS, detached_fit
from .packing_projection.dev8_capacity_bounds import save_once, verified


def replay(vault, output):
    base = vault / "layout_4arm_dev92_20261201"
    for name, digest in PINS.items():
        verified(base / name, digest)
    sys.path.insert(0, str(base / "runner"))
    run = importlib.import_module("replay_program_v2").run
    roster, registration = run.registration()
    if registration != run.read(base / "runner/registration.private.json"):
        raise ValueError("Original dependency registration differs")
    cases = run.read(run.OUT / "completed.private.json")["cases"]
    if len(cases) != 92:
        raise ValueError("Expected 92 development subjects")
    stage = run.pilot.stage
    fit = detached_fit(run.pilot)
    stage._measure()
    output.mkdir()
    directory = output / "candidates"
    directory.mkdir()
    receipts = []
    for case, row in zip(cases, roster, strict=True):
        task = case["task_id"]
        if task != row["task_id"] or case["input_sha256"] != row["raw_sha256"]:
            raise ValueError("Roster mismatch")
        ready = case["plan"]["layout_ready"]
        record = {
            "task": task,
            "size": row["size"],
            "content_sha256": case["content_sha256"],
            "ready": ready,
            "trees": 0,
            "candidates": [],
            "search_ms": None,
        }
        receipts.append(record)
        if not ready or row["size"] != "2x4":
            continue
        folder = run.OUT / "cases" / task / "shared"
        content = json.loads(verified(folder / "content.json", case["content_sha256"]))
        source = json.loads(
            verified(folder / "selected_source.json", case["selected_source_sha256"])
        )
        started = perf_counter()
        structures = list(dev_owner_layouts.candidates(stage, content))
        record["trees"] = len(structures)
        seen_geometries, emitted = set(), {}
        variants = [
            (
                name,
                dev_fixed_tree_fit.candidates(
                    stage, structures, content, protect_values=protect
                ),
            )
            for name, protect in (
                ("owner_bands", False),
                ("value_width_in_owner_bands", True),
            )
        ]
        if structures:
            variants.extend(
                (
                    "value_width_in_existing_search",
                    enumerate(
                        dev_width_search.candidates(
                            stage, content, spare_width=allocation, protect_values=True
                        )
                    ),
                )
                for allocation in ("balanced", "left", "right")
            )
        for name, index, geometry in (
            (name, index, geometry)
            for name, candidates in variants
            for index, geometry in candidates
        ):
            geometry_key = json.dumps(geometry, sort_keys=True)
            if geometry_key in seen_geometries:
                continue
            seen_geometries.add(geometry_key)
            try:
                raw = run.pilot.native_bytes(fit(geometry, content, source))
            except ValueError:
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if digest in emitted:
                continue
            emitted[digest] = {"sha256": digest, "index": index, "method": name}
            run.put(directory / f"{digest}.jsonl", raw)
        record["search_ms"] = (perf_counter() - started) * 1000
        record["candidates"] = list(emitted.values())
    save_once(output / "receipts.private.json", receipts)
    return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    vault, output = args.vault.resolve(), args.out.resolve()
    if output.parent != vault:
        parser.error("Expected a new private output directory under the vault")
    receipts = replay(vault, output)
    print(
        json.dumps(
            {
                "subjects": len(receipts),
                "eligible_subjects": sum(bool(r["trees"]) for r in receipts),
                "subjects_with_candidates": sum(
                    bool(r["candidates"]) for r in receipts
                ),
                "candidates": sum(len(r["candidates"]) for r in receipts),
            }
        )
    )


if __name__ == "__main__":
    main()
