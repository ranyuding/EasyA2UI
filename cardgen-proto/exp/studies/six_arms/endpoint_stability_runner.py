"""Run a frozen endpoint-stability schedule, or replay archived development replies offline."""

import argparse
import json
import os
import re
import sqlite3
import stat
import tempfile
import threading
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from . import endpoint_stability_scores as scores
from .endpoint_stability_freeze import load_runtime, verify
from .fixed_content_repeats import canonical, check, digest, read


def folder_for(batch, job):
    return batch / "seats" / job["task"] / job["arm"] / f"rep{job['rep']:02}"


def verify_terminal(folder, identity, selected, spec, seen):
    record = read(folder / "outcome.json")
    check(all(record.get(k) == v for k, v in identity.items()), "Unbound terminal seat")
    run = record["execution"]
    arm = identity["job"]["arm"]
    check(
        run["arm"] == arm
        and digest(canonical(run)) == record["execution_sha256"]
        and run["source_canonical_sha256"] == selected["source_canonical_sha256"],
        "Execution or source digest differs",
    )
    scores.receipts(folder, run, selected["initial_prompt_sha256"][arm], spec, seen)
    scores.observations(folder, run)
    return run["status"]


def ledger_check(study, folder, terminal, ids):
    """Inspect physical intents before issuing anything, including after a process crash."""
    rows = study.trans.physical_ledger(folder)["records"]
    phases = {row["stage"] for row in rows}
    actual = {p.name for p in (folder / "calls").glob("*/") if p.is_dir()}
    check(actual <= phases, "Found an unregistered stage without its physical ledger")
    if terminal:
        check(phases == actual, "Terminal stage archive is incomplete")
    for row in rows:
        receipt = row["receipt"]
        check(
            row["origin"] == "official_http", "Non-official call in the physical ledger"
        )
        for kind, value in (
            ("local", row["local_request_id"]),
            ("provider", receipt.get("request_id")),
        ):
            if value:
                check(
                    value not in ids[kind],
                    "Request identity reused across scheduled draws",
                )
                ids[kind].add(value)
        check(
            row["state"] != "pending",
            "Pending intent: delivery unknown; automatic redispatch stopped",
        )
        check(
            receipt.get("http_status") not in {401, 402}
            and not (
                receipt.get("http_status") == 200
                and (
                    receipt.get("returned_model") != study.WIRE["model"]
                    or not receipt.get("request_id")
                )
            ),
            "Archived service refusal or model identity mismatch; dispatch stopped",
        )
        if terminal:
            seal = read(folder / "calls" / row["stage"] / "seal.json")
            check(
                all(
                    seal[k] == row[k]
                    for k in (
                        "local_request_id",
                        "state",
                        "messages_sha256",
                        "receipt_sha256",
                        "raw_sha256",
                    )
                ),
                "Physical ledger and terminal seal disagree",
            )


def inventory(batch, study, spec, locked, binding):
    statuses = Counter()
    terminal_ids, physical_ids = defaultdict(set), defaultdict(set)
    dirs = {folder_for(batch, j) for j in spec["order"]}
    check(set((batch / "seats").glob("*/*/*")) <= dirs, "Unregistered seat on disk")
    for job in spec["order"]:
        folder = folder_for(batch, job)
        if not folder.exists():
            continue
        if not (folder / "started.json").exists():
            # export() writes this temporary file before recording started.json;
            # transport cannot create an intent until that rename has succeeded.
            check(
                all(
                    re.fullmatch(r"\.started\.json\.[0-9a-f]{32}\.tmp", p.name)
                    and stat.S_ISREG(p.lstat().st_mode)
                    for p in folder.iterdir()
                ),
                "Existing evidence has no frozen start identity",
            )
            continue
        identity = {**binding, "job": job}
        check(
            read(folder / "started.json") == identity,
            "Seat start belongs to another freeze",
        )
        terminal = (folder / "outcome.json").is_file()
        ledger_check(study, folder, terminal, physical_ids)
        if terminal:
            statuses[
                verify_terminal(
                    folder, identity, locked[job["task"]], spec, terminal_ids
                )
            ] += 1
    if (batch / "complete.json").exists():
        scores.verify_completion(
            read(batch / "complete.json"),
            binding["plan_sha256"],
            spec["total_seats"],
            statuses,
            binding["execution_freeze_sha256"],
        )
    return statuses, terminal_ids


def generate(study, folder, job, source, registry, issue):
    caller = study.trans.make_caller(folder, issue, origin="official_http")
    run = study.engine.execute_case(job["arm"], source, caller, registry_case=registry)
    study.queue.materialize(folder, run)
    return run


def require_live(mode, expected_p8, given_p8):
    check(
        mode == "custodian_schedule_only",
        "Synthetic schedules cannot issue official requests",
    )
    check(
        expected_p8 and given_p8 == expected_p8,
        "Supply the independently authenticated custodian P8 receipt digest",
    )


def dispatch(
    batch,
    plan_sha,
    freeze_sha,
    sources,
    registry,
    runner,
    study_path,
    *,
    live=False,
    p8=None,
):
    check(
        digest(Path(__file__).read_bytes()) == digest(runner.read_bytes()),
        "Running a different dispatcher",
    )
    freeze = verify(batch, plan_sha, freeze_sha, sources, registry, runner, study_path)
    spec = {
        **read(batch / "plan.json")["specification"],
        "official_endpoint": scores.ENDPOINT,
    }
    study, _ = load_runtime(study_path)
    locked = {row["task"]: row for row in freeze["selected"]}
    binding = {"plan_sha256": plan_sha, "execution_freeze_sha256": freeze_sha}
    if not live:
        statuses, _ = inventory(batch, study, spec, locked, binding)
        return {
            "mode": freeze["evidence_mode"],
            "verified_terminal": sum(statuses.values()),
            "assigned": spec["total_seats"],
            "new_model_requests": 0,
            "stopped": (batch / "stopped.json").exists(),
        }
    require_live(
        freeze["evidence_mode"],
        spec["metadata_source"].get("p8_receipt_bytes_sha256"),
        p8,
    )
    with study.trans.seat_lock(batch):
        check(
            not (batch / "stopped.json").exists(),
            "Archived service stop; dispatch remains suspended",
        )
        statuses, seen = inventory(batch, study, spec, locked, binding)
        if (batch / "complete.json").is_file():
            return read(batch / "complete.json")
        # Keep verified source bytes in memory for the duration of the queue.
        registry_rows = read(registry)["cases"]
        inputs = {}
        for task, row in locked.items():
            blob = (sources / f"{task}.json").read_bytes()
            check(
                digest(blob) == row["source_sha256"]
                and digest(canonical(registry_rows[task])) == row["registry_sha256"],
                "Input changed",
            )
            inputs[task] = json.loads(blob)
        remaining = [
            j
            for j in spec["order"]
            if not (folder_for(batch, j) / "outcome.json").exists()
        ]
        if remaining:
            _run_remaining(
                study,
                batch,
                remaining,
                inputs,
                registry_rows,
                locked,
                binding,
                spec,
                statuses,
                seen,
                p8,
            )
        marker = {
            **binding,
            "terminal_seats": sum(statuses.values()),
            "statuses": dict(statuses),
        }
        scores.verify_completion(
            marker, plan_sha, spec["total_seats"], statuses, freeze_sha
        )
        study.write(batch / "complete.json", marker)
        return marker


def _run_remaining(
    study, batch, jobs, inputs, registry, locked, binding, spec, statuses, seen, p8
):
    import httpx

    require_live(
        spec["evidence_mode"],
        spec["metadata_source"].get("p8_receipt_bytes_sha256"),
        p8,
    )
    token = os.getenv("FUSION_OFFICIAL_API_KEY")
    check(bool(token), "Configured official transport credential unavailable")
    stopped = threading.Event()
    with httpx.Client(
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
        timeout=httpx.Timeout(180, connect=15),
        follow_redirects=False,
    ) as client:
        sender = study.Sender(client, stopped)
        study.write(batch / "dispatch_start.json", {**binding, "concurrency": 1})
        for job in jobs:
            task = job["task"]
            folder = folder_for(batch, job)
            folder.mkdir(parents=True, exist_ok=True)
            identity = {**binding, "job": job}
            study.write(folder / "started.json", identity)
            run = generate(
                study, folder, job, inputs[task], registry[task], sender.send
            )
            if stopped.is_set():
                study.write(batch / "stopped.json", identity)
                raise ValueError(
                    "Provider stop; retained physical receipt, subsequent draws suspended"
                )
            ledger_check(study, folder, True, defaultdict(set))
            # Validate before publishing the terminal receipt, so corrupt partial runs remain unknown.
            checkpoint = {
                **identity,
                "execution": run,
                "execution_sha256": digest(canonical(run)),
            }
            check(
                run["arm"] == job["arm"]
                and run["source_canonical_sha256"]
                == locked[task]["source_canonical_sha256"],
                "Generated result differs from frozen arm or input",
            )
            scores.receipts(
                folder,
                run,
                locked[task]["initial_prompt_sha256"][job["arm"]],
                spec,
                seen,
            )
            scores.observations(folder, run)
            study.write(folder / "outcome.json", checkpoint)
            statuses[run["status"]] += 1


def development_replay(study_path, limit):
    """Regenerate from copied SQLite receipts. A missing historical reply cannot contact a provider."""
    study, _ = load_runtime(study_path)
    archive = study_path.parent
    plan_bytes = (archive / "plan.json").read_bytes()
    check(
        digest(plan_bytes) == scores.DEV_PLAN,
        "Expected the original two-task development archive",
    )
    spec = json.loads(plan_bytes)["specification"]
    check(spec == study.make_plan(), "Historical source, adapter or dependency differs")
    selected = scores.verify_roster(spec, 2)
    check(
        1 <= limit <= spec["total_seats"],
        "Limit outside registered development draw count",
    )
    _, _, sources, registry = study.data()
    seen, stages, artifacts = defaultdict(set), 0, 0

    def offline_only(*_args):
        raise AssertionError("Archive is missing a replayable stage")

    with tempfile.TemporaryDirectory() as scratch:
        for job in spec["order"][:limit]:
            prior = folder_for(archive, job)
            target = folder_for(Path(scratch), job)
            task, arm = job["task"], job["arm"]
            prior_record = read(prior / "outcome.json")
            original = prior_record["execution"]
            check(
                prior_record["job"] == job
                and prior_record["plan_sha256"] == scores.DEV_PLAN
                and digest(canonical(original)) == prior_record["execution_sha256"],
                "Invalid original seat",
            )
            scores.receipts(
                prior,
                original,
                selected[task]["initial_prompt_sha256"][arm],
                spec,
                seen,
            )
            ledger_check(study, prior, True, defaultdict(set))
            (target / "calls").mkdir(parents=True)
            database = prior / "calls/ledger.sqlite3"
            with (
                closing(
                    sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
                ) as old,
                closing(sqlite3.connect(target / "calls/ledger.sqlite3")) as copied,
            ):
                old.backup(copied)
            replay = generate(
                study, target, job, sources[task], registry[task], offline_only
            )
            check(
                replay["status"] == original["status"]
                and scores.observations(target, replay)
                == scores.observations(prior, original)
                and study.trans.physical_ledger(target)
                == study.trans.physical_ledger(prior),
                "Offline replay changed the generated endpoints or historical ledger",
            )
            stages += len(study.trans.physical_ledger(target)["records"])
            artifacts += sum(
                replay.get(f"{phase}_native") is not None
                for phase in ("first", "final")
            )
    return {
        "mode": "archived_development_replay",
        "replayed_seats": limit,
        "matched_stage_receipts": stages,
        "matched_raw_artifacts": artifacts,
        "new_model_requests": 0,
        "formal_scores": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "run"):
        p = commands.add_parser(name)
        for field in ("batch", "sources", "registry", "runner", "study"):
            p.add_argument("--" + field, type=Path, required=True)
        for field in ("plan-sha", "freeze-sha"):
            p.add_argument("--" + field, required=True)
        if name == "run":
            p.add_argument("--authenticated-p8-sha", required=True)
    p = commands.add_parser("replay-development")
    p.add_argument("--study", type=Path, required=True)
    p.add_argument("--limit", type=int, default=120)
    args = parser.parse_args()
    if args.command == "replay-development":
        result = development_replay(args.study.resolve(), args.limit)
    else:
        result = dispatch(
            args.batch,
            args.plan_sha,
            args.freeze_sha,
            args.sources,
            args.registry,
            args.runner,
            args.study.resolve(),
            live=args.command == "run",
            p8=getattr(args, "authenticated_p8_sha", None),
        )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
