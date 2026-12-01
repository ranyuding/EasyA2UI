"""Reevaluate all frozen development seats and try width allocation on L6 rejections."""

import argparse
import importlib
import json
import sys
from collections import Counter
from functools import partial
from pathlib import Path
from time import perf_counter
from types import FunctionType, SimpleNamespace

from . import dev_width_search, titled_program_catalog
from . import four_layout_development as comparison
from .packing_projection.dev8_capacity_bounds import verified

PINS = {
    "runner/run.py": "e01868733a6dd1164786ff9ac7a09deb04a0a10aeb0ba56b055f598bd1cdca21",
    "runner/merge_rounds.py": "d75d2b2e5ba446c3d9a2472660f2ab0b3cdb4448091f58d5c9db6806aca7d730",
    "runner/census.py": "aa96dd6ede56a3000f325f04460333ddc1c551253d3bd283d393eb6fa030ca9e",
    "runner/replay_program_v2.py": "f44245f90dbccba18654fd78568fd80190ce44b79d434eb6698d873a196c1268",
    "runner/registration.private.json": "98ce2dd415487d851c59a2b6362b24fc17b02ef857c1e456fac32c83a1a7914b",
    "runner/output/completed.private.json": "fca4df03be4b10b47cb8e619057f5825ca1001df8c92a5fffe16aaf24676104d",
    "program_v2_verified/summary.json": "b891e758dc8b95eb990f8f58afe0c92fc257e0a63d9fad81b2f787b12ce4be1c",
    "posthoc_titled_peers_bc/output/delta.private.json": "e570f8159d5002156b4b5ef4c6ec4aa5ec9cab18d8bb1a8529bd66684bf3c692",
}


def detached_fit(pilot):
    # Run the frozen downstream code with the new boxes, leaving the engine
    # and its geometry entry point untouched for all the ordinary comparisons.
    stage = SimpleNamespace(**vars(pilot.stage))
    stage.program_geometry = lambda geometry, content: geometry
    return FunctionType(pilot.fit.__code__, {**pilot.fit.__globals__, "stage": stage})


def trial_catalog(run, menu, content, source):
    extended = titled_program_catalog.extend_menu(menu, content, source)
    observed = []
    for option in extended[len(menu) :]:
        try:
            raw = run.pilot.native_bytes(run.pilot.fit(option["tree"], content, source))
        except ValueError:
            continue
        observed.append(run.sha(raw))
    return {
        "added": len(extended) - len(menu),
        "added_feasible_sha256": sorted(set(observed)),
    }


def replay(base, output, *, try_alternate_widths=False):
    for name, digest in PINS.items():
        verified(base / name, digest)
    sys.path.insert(0, str(base / "runner"))
    merge = importlib.import_module("merge_rounds")
    old = importlib.import_module("replay_program_v2")
    run = old.run
    roster, spec = run.registration()
    if spec != run.read(base / "runner/registration.private.json"):
        raise ValueError("Original dependency registration differs")
    prior = merge.report(base / "program_v2_verified")
    full = run.read(base / "runner/output/completed.private.json")
    delta = run.read(base / "posthoc_titled_peers_bc/output/delta.private.json")
    changes = {(r["task_id"], r["arm"]): r for r in delta["replaced_seats"]}
    stage = run.pilot.stage
    stage._measure()
    fit = detached_fit(run.pilot)
    receipts, notes = [], Counter()
    output.mkdir(parents=True, exist_ok=False)

    for case, row in zip(full["cases"], roster, strict=True):
        task = row["task_id"]
        if case["task_id"] != task or case["input_sha256"] != row["raw_sha256"]:
            raise ValueError("Different roster or ordering")
        folder = run.OUT / "cases" / task
        ready = case["plan"]["layout_ready"]
        if ready:
            content = json.loads(
                verified(folder / "shared/content.json", case["content_sha256"])
            )
            source = json.loads(
                verified(
                    folder / "shared/selected_source.json",
                    case["selected_source_sha256"],
                )
            )
        for arm in comparison.ARMS:
            seat = case["arms"][arm]
            origin = folder / arm
            options = []
            if (task, arm) in changes:
                seat = changes[task, arm]
                origin = base / "posthoc_titled_peers_bc/output/cases" / task / arm
            if arm == "L6":
                origin = base / "program_v2_verified" / task
                seat = run.read(origin / "result.json")
            artifact = seat["native_sha256"]
            if artifact:
                frozen = verified(origin / "native.jsonl", artifact)
            started = perf_counter()
            accepted_at = None
            artifacts = {}
            if arm == "L6" and ready:
                standard = run.l6.search(
                    task,
                    content,
                    old.layout_options(content, source),
                    partial(run.pilot.fit, content=content, source=source),
                )
                raw = (
                    run.pilot.native_bytes(standard["native"])
                    if standard["native"]
                    else None
                )
                if (raw is not None) != bool(artifact) or (artifact and raw != frozen):
                    raise ValueError("L6 lost or changed a past artifact")
                notes["L6_existing_byte_identical" if raw else "L6_same_rejection"] += 1
                if not artifact and seat["verdict"] == "fail":
                    distributions = (
                        ("balanced", "left", "right")
                        if try_alternate_widths
                        else ("balanced",)
                    )
                    geometries = (
                        geometry
                        for distribution in distributions
                        for geometry in dev_width_search.candidates(
                            stage, content, spare_width=distribution
                        )
                    )
                    for geometry in geometries:
                        try:
                            native = run.pilot.native_bytes(
                                fit(geometry, content, source)
                            )
                        except ValueError as exc:
                            options.append({"reason": str(exc).split(":", 1)[0]})
                            continue
                        digest = run.sha(native)
                        if digest in artifacts:
                            continue
                        options.append({"sha256": digest})
                        artifacts[digest] = native
                        if accepted_at is None:
                            accepted_at = perf_counter()
            elif artifact:
                raw = run.pilot.native_bytes(
                    run.pilot.fit(run.read(origin / "structure.json"), content, source)
                )
                if raw != frozen:
                    raise ValueError("Model artifact failed byte-identical replay")
                notes[arm + "_existing_byte_identical"] += 1
            elif ready and (origin / "structure.json").is_file():
                try:
                    run.pilot.fit(run.read(origin / "structure.json"), content, source)
                except ValueError:
                    notes[arm + "_same_rejection"] += 1
                else:
                    raise ValueError("Frozen rejection replays as a success")
            finished_at = perf_counter()
            for digest, native in artifacts.items():
                run.put(output / "new_candidates" / (digest + ".jsonl"), native)
            usage = [
                (e["usage"] or {}).get("total_tokens") for e in seat["phase_calls"]
            ]
            previous = {
                **old.observation(seat),
                "reason_code": seat["status"],
                "model_calls": len(usage) if ready else None,
                "total_tokens": sum(usage)
                if ready and all(n is not None for n in usage)
                else None,
            }
            receipts.append(
                {
                    "task_id": task,
                    "arm": arm,
                    "size": row["size"],
                    "previous": previous,
                    "candidates": options,
                    "replay_layout_ms": ((accepted_at or finished_at) - started) * 1000
                    if ready
                    else None,
                    "replay_all_candidates_ms": (finished_at - started) * 1000
                    if ready and arm == "L6"
                    else None,
                }
            )
            if ready and arm == "L5c":
                catalog = {
                    "prior_distinct_feasible": seat["distinct_feasible_count"],
                    **trial_catalog(
                        run, list(old.layout_options(content, source)), content, source
                    ),
                }
                receipts[-1]["catalog_diagnostic"] = catalog

    run.put(
        output / "roster.private.json",
        [
            {
                "task_id": r["task_id"],
                "family_id": r["family_id"],
                "size": r["size"],
                "input_sha256": r["raw_sha256"],
            }
            for r in roster
        ],
    )
    run.put(output / "receipts.private.json", receipts)
    notes["L6_new_fit_cases"] = sum(
        any("sha256" in o for o in r["candidates"]) for r in receipts
    )
    notes["L6_new_fit_candidates"] = sum(
        sum("sha256" in o for o in r["candidates"]) for r in receipts
    )
    # New artifacts remain provisional until the independent pixel check.
    run.put(output / "baseline.public.json", prior)
    run.put(output / "replay_stats.json", dict(notes))
    print(json.dumps(notes, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--try-alternate-widths", action="store_true")
    args = parser.parse_args()
    base, output = args.base.resolve(), args.out.resolve()
    if output.is_relative_to(base) or output.is_relative_to(
        Path(__file__).resolve().parents[4]
    ):
        parser.error(
            "Replay output must use a new private directory outside the baseline and repo"
        )
    replay(base, output, try_alternate_widths=args.try_alternate_widths)


if __name__ == "__main__":
    main()
