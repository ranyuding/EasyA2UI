"""Seal the original six-arm executable inputs before any stability draws.

The schedule decides the cases. This builder reads only the corresponding
request/registry files, with independent links to the original assignment.
The P8 fingerprint binds a custodian-supplied receipt; it does not authenticate
the person or grant dispatch authority.
"""

import argparse
import importlib.util
import json
import os
import platform
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import ImageFont, _imagingft, features

if __package__:
    from . import endpoint_stability_schedule as schedule
    from . import endpoint_stability_scores as score
    from .fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
else:
    import endpoint_stability_schedule as schedule
    import endpoint_stability_scores as score
    from fixed_content_repeats import FORMAL_PLAN, canonical, check, digest

STUDY = "d190058ca024821f2f34c425ee06f1f9317723c701a64c2c599dc8274bab386a"


def checked(path, expected):
    data = Path(path).read_bytes()
    check(digest(data) == expected, f"Changed frozen input: {Path(path).name}")
    return data


def load_runtime(study):
    # Authenticate the original import closure before loading the old entrypoint.
    study = Path(study).resolve()
    old = json.loads(checked(study.parent / "plan.json", score.DEV_PLAN))[
        "specification"
    ]
    checked(study, STUDY)
    paths = {**old["frozen_staged_dependencies"], **old["inputs_and_code_sha256"]}
    for name, sha in paths.items():
        checked(name, sha)
    spec = importlib.util.spec_from_file_location("sealed_stability_study", study)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    runtime = module.engine
    bound_modules = (
        runtime,
        module.queue,
        module.trans,
        runtime.trial,
        runtime.model,
        runtime.program,
        runtime.entry_repair,
        runtime.native,
        runtime.exit_audit,
        runtime.native.fidelity,
        runtime.trial.CONDITIONS,
    )
    for imported in bound_modules:
        resolved = str(Path(imported.__file__).resolve())
        check(resolved in paths, f"Unsealed module was imported: {Path(resolved).name}")
    for path in runtime.program.DEPENDENCIES:
        check(str(path.resolve()) in paths, "Geometry or theme dependency not frozen")
    check(
        canonical(module.WIRE) == canonical(schedule.JOB_WIRE)
        and module.trans.API == score.ENDPOINT,
        "Original provider or decoding options differ",
    )
    return module, paths


def first_prompt(module, arm, source, registry):
    # Stop before any transport code. Capture the actual stage and serialized
    # input at the sole callback, including differences in dictionary order.
    class Captured(BaseException):
        pass

    def capture(phase, messages):
        raise Captured(phase, module.trans.wire(messages))

    try:
        module.engine.execute_case(arm, source, capture, registry_case=registry)
    except Captured as captured:
        phase, wire = captured.args
        expected = "one_shot" if arm == "L1" else "content"
        check(phase == expected, "Actual first model phase changed")
        check(
            wire
            == module.trans.wire(module.engine.model.build_messages(expected, source)),
            "Actual first call differs from the frozen prompt builder",
        )
        return digest(wire)
    raise ValueError("The arm never reached its initial model callback")


def metadata(batch, plan_sha, locations):
    spec_raw = checked(batch / "plan.json", plan_sha)
    schedule.verify_receipts(spec_raw, plan_sha, [])
    spec = json.loads(spec_raw)["specification"]
    roster = checked(locations["roster"]["path"], locations["roster"]["sha256"])
    p8 = checked(locations["p8"]["path"], locations["p8"]["sha256"])
    meta = json.loads(roster)
    if spec["evidence_mode"] == "custodian_schedule_only":
        check(
            locations["assignment"]["sha256"] == FORMAL_PLAN,
            "Not the original formal assignment",
        )
        rebuilt = schedule.private_plan(roster, digest(roster), p8, digest(p8))
    else:
        check(
            spec["evidence_mode"] == "synthetic_dry_run"
            and meta["split"] == "synthetic"
            and meta["p8_receipt_sha256"] == digest(p8),
            "Not a synthetic fixture",
        )
        rebuilt = schedule.make_plan(
            meta["cases"], "synthetic_dry_run", spec["metadata_source"]
        )
    check(
        canonical(json.loads(spec_raw)) == canonical(rebuilt),
        "Selected cases, strata, or registered order differ",
    )
    return spec, meta["cases"]


def indexed(rows):
    by_id = {r["id"]: r for r in rows}
    check(len(rows) == len(by_id) == 219, "Expected all 219 original task identities")
    return by_id


def assemble(batch, plan_sha, locations, runner, study):
    spec, roster = metadata(batch, plan_sha, locations)
    assignment = json.loads(
        checked(locations["assignment"]["path"], locations["assignment"]["sha256"])
    )
    official = indexed(assignment["assignment"]["cases"])
    check(
        {m["task"]: m["size"] for m in roster}
        == {k: r["size"] for k, r in official.items()},
        "Full 219-case metadata roster differs from original identities or sizes",
    )
    package = Path(locations["package"])
    manifest = json.loads(
        checked(
            package / "manifest.private.json",
            assignment["dependencies"]["package_manifest"],
        )
    )
    packaged = indexed(manifest["cases"])
    check(
        manifest["case_count"] == len(packaged) and set(packaged) == set(official),
        "Different source roster",
    )
    module, deps = load_runtime(study)
    check(
        all(
            deps.get(k) == h
            for k, h in assignment["dependencies"].items()
            if Path(k).is_absolute()
        ),
        "Historical formal stage dependencies differ from the running implementation",
    )
    selected, sources, registry = [], {}, {}
    for item in spec["selected"]:
        t = item["task"]
        member, entry = official[t], packaged[t]
        fid = digest(t.encode())
        check(
            entry["file_id"] == member["file_id"] == fid
            and set(member["arms"]) == set(schedule.ARMS)
            and len(member["arms"]) == 6,
            "Case or arm assignment differs",
        )
        raw = checked(package / "requests" / (fid + ".json"), entry["request_sha256"])
        reg = json.loads(
            checked(package / "registry" / (fid + ".json"), entry["registry_sha256"])
        )
        subject = module.queue.as_subject(t, raw, reg)
        check(
            all(member[k] == v for k, v in subject.items())
            and subject["size"] == item["size"],
            "Original request, registry, or scheduled size differs",
        )
        src = module.engine.trial.source_for(json.loads(raw), reg["data_model"])
        sources[t] = module.trans.wire(src)
        registry[t] = reg
        selected.append(
            {
                **item,
                "original_request_sha256": digest(raw),
                "source_sha256": digest(sources[t]),
                "source_canonical_sha256": digest(canonical(src)),
                "registry_sha256": subject["registry_sha256"],
                "initial_prompt_sha256": {
                    a: first_prompt(module, a, src, reg) for a in schedule.ARMS
                },
            }
        )
    lock = {
        "schema": "endpoint-stability-execution-freeze-v1",
        "evidence_mode": spec["evidence_mode"],
        "plan_sha256": plan_sha,
        "runner_sha256": digest(Path(runner).read_bytes()),
        "original_study_sha256": STUDY,
        "official_endpoint": module.trans.API,
        "payload_except_messages": module.WIRE,
        "selected": selected,
        "custody_inputs": locations,
        "dependencies": deps,
        "max_model_phase_calls": 10
        * len(selected)
        * sum(
            1
            if a == "L1"
            else sum(
                module.engine.trial.CONDITIONS.CONDITIONS[a][p].startswith("model")
                for p in module.engine.trial.PHASES
            )
            for a in schedule.ARMS
        ),
        "environment": {
            "python": sys.version,
            "system": platform.system(),
            "machine": platform.machine(),
            "httpx": module.httpx.__version__,
            "pillow": features.version("pil"),
            "freetype": features.version("freetype2"),
            "imagefont_sha256": digest(Path(ImageFont.__file__).read_bytes()),
            "freetype_wrapper_sha256": digest(Path(_imagingft.__file__).read_bytes()),
        },
        "freeze_tool_sha256": digest(Path(__file__).read_bytes()),
        "schedule_tool_sha256": digest(Path(schedule.__file__).read_bytes()),
        "score_tool_sha256": digest(Path(score.__file__).read_bytes()),
    }
    return lock, sources, module.trans.wire({"cases": registry})


def receipt(lock, freeze_sha):
    return {
        "plan_sha256": lock["plan_sha256"],
        "execution_freeze_sha256": freeze_sha,
        "jobs": len(lock["selected"]) * 6 * 10,
        "new_model_requests_at_freeze": 0,
        "evidence_mode": lock["evidence_mode"],
    }


def write_once(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        check(path.read_bytes() == data, "Existing frozen file has different bytes")
        return
    with NamedTemporaryFile(dir=path.parent, prefix=".freeze-", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except OSError:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        # A concurrent prepare can win but cannot be silently overwritten.
        try:
            os.link(temp, path)
        except FileExistsError:
            check(path.read_bytes() == data, "Concurrent freeze used different bytes")
    finally:
        temp.unlink(missing_ok=True)


def prepare(
    batch,
    plan_sha,
    sources,
    registry,
    runner,
    study,
    *,
    roster,
    roster_sha,
    p8,
    p8_sha,
    assignment,
    assignment_sha,
    package,
):
    batch = Path(batch)
    check(
        not any(
            (batch / name).exists()
            for name in ("seats", "dispatch_start.json", "complete.json")
        ),
        "Execution has already started; cannot freeze retrospectively",
    )
    locations = {
        k: {"path": str(Path(p).resolve()), "sha256": sha}
        for k, p, sha in (
            ("roster", roster, roster_sha),
            ("p8", p8, p8_sha),
            ("assignment", assignment, assignment_sha),
        )
    }
    locations["package"] = str(Path(package).resolve())
    lock, files, reg = assemble(batch, plan_sha, locations, runner, study)
    for task, data in files.items():
        write_once(Path(sources) / (task + ".json"), data)
    write_once(registry, reg)
    blob = canonical(lock)
    write_once(batch / "execution_freeze.json", blob)
    write_once(batch / "freeze_receipt.json", canonical(receipt(lock, digest(blob))))
    return digest(blob)


def verify(batch, plan_sha, freeze_sha, sources, registry, runner, study):
    batch = Path(batch)
    blob = checked(batch / "execution_freeze.json", freeze_sha)
    locked = json.loads(blob)
    expected, files, reg = assemble(
        batch, plan_sha, locked["custody_inputs"], runner, study
    )
    check(
        blob == canonical(expected),
        "Different runner, environment, prompts, or custody material",
    )
    for t, raw in files.items():
        check(
            (Path(sources) / (t + ".json")).read_bytes() == raw,
            "Normalized source bytes changed",
        )
    check(Path(registry).read_bytes() == reg, "Normalized registry changed")
    check(
        (batch / "freeze_receipt.json").read_bytes()
        == canonical(receipt(expected, freeze_sha)),
        "Freeze receipt differs",
    )
    return expected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest="command", required=True)
    for name in ("prepare", "verify"):
        sub = cmd.add_parser(name)
        for arg in ("batch", "plan-sha", "sources", "registry", "runner", "study"):
            sub.add_argument("--" + arg, required=True)
        extra = (
            (
                "roster",
                "roster-sha",
                "p8",
                "p8-sha",
                "assignment",
                "assignment-sha",
                "package",
            )
            if name == "prepare"
            else ("freeze-sha",)
        )
        for arg in extra:
            sub.add_argument("--" + arg, required=True)
    args = vars(p.parse_args())
    if args.pop("command") == "prepare":
        print(prepare(**args))
    else:
        print("Verified", verify(**args)["evidence_mode"])


if __name__ == "__main__":
    main()
