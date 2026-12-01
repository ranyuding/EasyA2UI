"""Use the same fixed-tree geometry search for archived L5 and program trees."""

import argparse
import hashlib
import importlib
import importlib.util
import json
import sys
from collections import defaultdict
from functools import partial
from pathlib import Path
from time import perf_counter

from . import dev92_width_pixels as pixels
from . import dev_fixed_tree_fit as fixed
from . import web_geometry_browser as web
from .dev92_width_replay import PINS, detached_fit
from .packing_projection.dev8_capacity_bounds import save_once, verified

ARCHIVED_PIXEL_PASS = "86f87d98e84a0279447dfac3a7643fb80e326c8cc8fcce883531f7fac0a5ce7a"


def remember(tree, *, trees, ordinary):
    trees.append(tree)
    return ordinary(tree)


def collect(vault, output):
    base = vault / "layout_4arm_dev92_20261201"
    for name, digest in PINS.items():
        verified(base / name, digest)
    sys.path.insert(0, str(base / "runner"))
    original = importlib.import_module("replay_program_v2")
    run = original.run
    roster, registration = run.registration()
    if registration != run.read(base / "runner/registration.private.json"):
        raise ValueError("Development source pins changed")
    complete = run.read(run.OUT / "completed.private.json")["cases"]
    if len(complete) != 92:
        raise ValueError("Expected the full 92-case development roster")
    stage = run.pilot.stage
    sizing_fit = detached_fit(run.pilot)
    stage._measure()
    output.mkdir()
    candidates = output / "new_candidates"
    candidates.mkdir()
    seats = []
    for case, task in zip(complete, roster, strict=True):
        if (
            case["task_id"] != task["task_id"]
            or case["input_sha256"] != task["raw_sha256"]
        ):
            raise ValueError("Different input or roster order")
        key = case["task_id"]
        ready = case["plan"]["layout_ready"]
        folder = run.OUT / "cases" / key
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
            ordinary = partial(run.pilot.fit, content=content, source=source)

        for arm in ("L5", "L6"):
            origin = folder / arm if arm == "L5" else base / "program_v2_verified" / key
            previous = (
                case["arms"][arm]
                if arm == "L5" or not ready
                else run.read(origin / "result.json")
            )
            seat = {
                "task": key,
                "family": task["family_id"],
                "arm": arm,
                "size": task["size"],
                "baseline": previous["verdict"],
                "original_sha256": previous["native_sha256"],
                "trees": 0,
                "new_sha256": [],
                "baseline_replayed": False,
                "sizing_ms": None,
            }
            seats.append(seat)
            if not ready:
                continue
            trees = []
            if arm == "L5" and (origin / "structure.json").exists():
                tree = run.read(origin / "structure.json")
                archived = run.read(origin / "result.json")
                if archived != previous:
                    raise ValueError(
                        "Model seat receipt differs from the completed run"
                    )
                (receipt,) = previous["phase_calls"]
                path = Path(receipt["receipt_file"]).resolve()
                if receipt["phase"] != "structure" or not path.is_relative_to(vault):
                    raise ValueError("Model tree has no registered development receipt")
                verified(path, receipt["receipt_sha256"])
                reply = verified(path.with_name("response.txt"), receipt["raw_sha256"])
                decoded = run.pilot.model._load(reply.decode("utf-8").strip())
                if (
                    run.pilot.model._tree("structure", decoded, source, content, None)
                    != tree
                ):
                    raise ValueError("Archived model tree differs from its reply")
                trees.append(tree)
                try:
                    native = ordinary(tree)
                except ValueError as exc:
                    if previous["verdict"] != "fail" or str(exc) != previous["reason"]:
                        raise
                    native = None
            elif arm == "L6":
                original_result = run.l6.search(
                    key,
                    content,
                    original.layout_options(content, source),
                    partial(remember, trees=trees, ordinary=ordinary),
                )
                native = original_result["native"]
                attempted = [
                    (a["tree_sha256"], a["status"]) for a in original_result["attempts"]
                ]
                if attempted != [
                    (a["tree_sha256"], a["status"]) for a in previous["attempts"]
                ]:
                    raise ValueError(
                        "Program tree menu differs from the archived search"
                    )
            else:
                if previous["verdict"] == "pass":
                    raise ValueError("Archived model success is missing its tree")
                continue

            old_bytes = run.pilot.native_bytes(native) if native else None
            old_hash = hashlib.sha256(old_bytes).hexdigest() if old_bytes else None
            if old_hash != previous["native_sha256"]:
                raise ValueError("Existing outcome changed before sizing intervention")
            if old_hash and old_bytes != verified(origin / "native.jsonl", old_hash):
                raise ValueError("Existing artifact did not replay byte for byte")
            seat.update(trees=len(trees), baseline_replayed=True)
            if previous["verdict"] != "fail":
                continue
            started = perf_counter()
            emitted = {}
            for index, geometry in fixed.candidates(stage, trees, content):
                try:
                    artifact = run.pilot.native_bytes(
                        sizing_fit(geometry, content, source)
                    )
                except ValueError:
                    continue
                digest = hashlib.sha256(artifact).hexdigest()
                emitted.setdefault(digest, {"sha256": digest, "tree_index": index})
                run.put(candidates / f"{digest}.jsonl", artifact)
            seat["sizing_ms"] = (perf_counter() - started) * 1000
            seat["new_sha256"] = list(emitted.values())
    save_once(output / "seats.private.json", seats)
    return seats


def audit_pixels(vault, output, seats):
    archive = vault / "dev92_alternate_width_20261201"
    approved = json.loads(
        verified(
            archive / "pixel_audit/qualified_additions.private.json",
            ARCHIVED_PIXEL_PASS,
        )
    )
    evidence = {
        name: verified(vault / name, sha) for name, sha in pixels.PIXEL_PINS.items()
    }
    phase = {Path(name).name: name for name in evidence}
    scratch = output / "pixels"
    scratch.mkdir()
    (scratch / "stage.js").write_bytes(evidence[phase["stage.js"]])
    spec = importlib.util.spec_from_file_location(
        "archived_pixel_audit", vault / phase["audit.py"]
    )
    meter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(meter)
    meter.D = scratch
    meter.source_program = vault / phase["measure.py"]
    cards, controls, subjects = {}, {}, defaultdict(set)

    def register(size, digest, folder):
        key = f"{size}:{digest}"
        cards[key] = verified(folder / f"{digest}.jsonl", digest)
        return key

    for seat in seats:
        options = seat["new_sha256"]
        if not options:
            continue
        for option in options:
            key = register(seat["size"], option["sha256"], output / "new_candidates")
            subjects[key].add((seat["task"], seat["arm"]))
    (wide_clean,) = {
        approved[s["task"]]
        for s in seats
        if s["size"] == "2x4" and s["task"] in approved
    }
    controls[register("2x4", wide_clean, archive / "new_candidates")] = True
    clipped = register(
        "2x4",
        pixels.WIDE_POSITIVE,
        vault / "layout_4arm_dev92_20261201/posthoc_v2_capacity_diagnostic",
    )
    controls[clipped] = False
    template = web.legacy()
    keys = list(cards)
    prepared = [
        web.prepare({"key": k, "size": k.split(":", 1)[0], "a2ui": cards[k]}, template)
        for k in keys
    ]
    nodes, images, runtime = meter.meter(keys, prepared)
    if runtime != json.loads(evidence[phase["summary.private.json"]])["runtime"]:
        raise ValueError("Browser runtime differs from the archived comparison")
    grouped = defaultdict(list)
    for node in nodes:
        grouped[node["key"]].append(node)
    outcomes = {
        k: pixels.clean(grouped[k], len(item[1]))
        for k, item in zip(keys, prepared, strict=True)
    }
    if any(outcomes[k] != expected for k, expected in controls.items()):
        raise ValueError("Browser pixel controls failed checks")
    passed = sorted({seat for k in subjects if outcomes[k] for seat in subjects[k]})
    save_once(
        scratch / "audit.private.json",
        {"outcomes": outcomes, "nodes": nodes, "images": images, "runtime": runtime},
    )
    save_once(scratch / "passed.private.json", passed)
    return {
        "candidate_images": len(subjects),
        "passing_candidate_images": sum(outcomes[k] for k in subjects),
        "cases_with_passing_candidate": {
            arm: sum(a == arm for _, a in passed) for arm in ("L5", "L6")
        },
        "control_images": len(controls),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--pixels-only", action="store_true")
    args = parser.parse_args()
    vault, output = args.vault.resolve(), args.out.resolve()
    if output.parent != vault:
        parser.error("Expected a new private output directory under the vault")
    if args.pixels_only:
        seats = json.loads((output / "seats.private.json").read_bytes())
        print(json.dumps(audit_pixels(vault, output, seats)))
        return
    seats = collect(vault, output)
    for arm in ("L5", "L6"):
        selected = [s for s in seats if s["arm"] == arm]
        print(
            arm,
            "replayed",
            sum(s["baseline_replayed"] for s in selected),
            "new cases",
            sum(bool(s["new_sha256"]) for s in selected),
            "candidates",
            sum(len(s["new_sha256"]) for s in selected),
        )


if __name__ == "__main__":
    main()
