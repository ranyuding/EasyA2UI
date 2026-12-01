"""Offline stage compatibility on the historical 8+2 development archive."""

import argparse
import json
import os
import re
from collections import Counter
from functools import partial
from hashlib import sha256
from pathlib import Path

from . import acceptance, prompts, runner

_DEV = Path("runs/dev_v2")
_PINS = {
    Path(
        "inputs/manifest.json"
    ): "b941abc60f1296638d3a8e3a7c924fb05163ecab03ee5b93ec8a8342d3696061",
    _DEV
    / "freeze.json": "7129a537a90d49aa6a9e3f5572d457f2d23fb1c11d7ab2e75d9355e8948b88ca",
    Path(
        "results_v2/attempt_summary.json"
    ): "75bf5a4e29e100acd8de681e787a2b9938283ec3f58109b826345fd87169322e",
}
_KINDS = {"historical": 8, "simulated": 2}
_MODEL = "deepseek-flash"
_ARCHIVE_SHA256 = "5312e3e9087a13c17f612e63bedd1c7f36e1d3bd4ace6770badf3baddb9ea629"


def _verify(condition, reason):
    if not condition:
        raise ValueError(reason)


class _Archive:
    def __init__(self, root):
        self.root = root.resolve(strict=True)
        self.hashes = {}

    def read(self, relative, expected=None):
        path = (self.root / relative).resolve(strict=True)
        _verify(
            path.is_relative_to(self.root),
            "Archive entry escapes the development archive",
        )
        data = path.read_bytes()
        checksum = sha256(data).hexdigest()
        name = relative.as_posix()
        _verify(
            expected is None or checksum == expected, "Frozen development bytes differ"
        )
        _verify(
            self.hashes.setdefault(name, checksum) == checksum,
            "Development bytes changed during replay",
        )
        return data

    def json(self, relative, expected=None):
        return json.loads(self.read(relative, expected))


def _load(root):
    archive = _Archive(root)
    manifest, freeze, summary = (archive.json(path, pin) for path, pin in _PINS.items())
    _verify(
        summary["run_sha256"] == _PINS[_DEV / "freeze.json"],
        "Attempt summary for another run",
    )
    cases = {row["id"]: row for row in manifest["cases"]}
    _verify(
        len(cases) == len(manifest["cases"])
        and Counter(row["type"] for row in cases.values()) == _KINDS
        and all(re.fullmatch(r"T-[0-9a-f]{16}", task) for task in cases)
        and cases.keys() == freeze["source_hashes"].keys(),
        "Wrong development roster",
    )
    seats = {(row["task"], row["arm"]): row for row in summary["rows"]}
    _verify(
        len(seats) == len(summary["rows"])
        and seats.keys() == {(task, arm) for task in cases for arm in runner.ARMS}
        and set(seats) == {tuple(pair) for pair in freeze["queue"]},
        "Wrong frozen development seats",
    )
    calls = {(row["task"], row["arm"], row["stage"]): row for row in summary["calls"]}
    _verify(
        len(calls) == len(summary["calls"]) == 149
        and all(
            (task, arm) in seats and stage in (*runner.STAGES, "one_shot")
            for task, arm, stage in calls
        ),
        "Wrong archived call inventory",
    )
    for task, case in cases.items():
        archive.read(Path("inputs") / f"{task}.json", case["input_sha"])
    sources = {
        task: archive.json(_DEV / "sources" / f"{task}.json", sha)
        for task, sha in freeze["source_hashes"].items()
    }
    return archive, cases, seats, calls, sources


def _stages(archive, engine, seats, calls, cases):
    seen_calls = set()
    for (task, arm), row in seats.items():
        path = _DEV / task / arm
        receipt = archive.json(path / "receipt.json")
        _verify(
            all(
                row[key] == receipt[key]
                for key in ("source_sha256", "status", "stages_completed")
            )
            and row["source_sha256"]
            == archive.hashes[(_DEV / "sources" / f"{task}.json").as_posix()],
            "Development seat metadata differs",
        )
        if row.get("artifact_sha256"):
            archive.read(path / "card.a2ui.jsonl", row["artifact_sha256"])
        stages = ("one_shot",) if arm == "L1" else runner.STAGES
        completed = receipt["stages_completed"]
        _verify(
            list(stages[: len(completed)]) == completed,
            "Invalid historical stage prefix",
        )
        content = prior = None
        for stage in stages:
            call_key = (task, arm, stage)
            call = calls.get(call_key)
            archived_product = (
                archive.json(path / f"{stage}.json") if stage in completed else None
            )
            owner = (
                "one_shot"
                if arm == "L1"
                else engine.trial.CONDITIONS.CONDITIONS[arm][stage]
            )
            messages = raw = model_reply = None
            if call is not None:
                _verify(
                    owner == "one_shot" or owner.startswith("model_"),
                    "Archived model call at a program stage",
                )
                directory = path / stage
                call_receipt = archive.json(directory / "call.json")
                _verify(
                    all(call[key] == value for key, value in call_receipt.items())
                    and call["returned_model"] == call["requested_model"] == _MODEL
                    and call["http_status"] == 200
                    and call["physical_attempts"] == 1,
                    "Archived model receipt differs",
                )
                messages = archive.json(directory / "messages.json")
                raw = archive.read(directory / "response.txt").decode("utf-8")
                usage = call["usage"]
                model_reply = runner.ModelReply(
                    raw,
                    call["returned_model"],
                    call["request_id"],
                    usage["prompt_tokens"],
                    usage["completion_tokens"],
                )
                seen_calls.add(call_key)
            elif owner == "one_shot" or owner.startswith("model_"):
                _verify(archived_product is None, "Archived model product lacks a call")
            if (
                call
                or archived_product is not None
                or receipt.get("first_error", "").startswith(stage + ":")
            ):
                yield (
                    cases[task]["type"],
                    task,
                    arm,
                    stage,
                    owner,
                    content,
                    prior,
                    archived_product,
                    messages,
                    model_reply,
                )
            if archived_product is None:
                break
            if stage == "content":
                content = archived_product
            elif stage not in ("one_shot", "emit"):
                prior = archived_product
    _verify(
        seen_calls == calls.keys(), "Archived attempts would be omitted during replay"
    )


def _recorded(expected, reply, old_messages, bucket, arm, stage, messages):
    if reply is None or (arm, stage) != expected:
        raise RuntimeError("Unexpected replay model call")
    bucket[
        "archived_prompt_same"
        if messages == old_messages
        else "archived_prompt_changed"
    ] += 1
    return reply


def evaluate(engine, archive_root):
    """Check archived model replies and fresh local program stages on old inputs."""
    archive, cases, seats, calls, sources = _load(archive_root)
    observations = list(_stages(archive, engine, seats, calls, cases))
    archive_sha256 = runner.digest(archive.hashes)
    _verify(
        archive_sha256 == _ARCHIVE_SHA256,
        "Raw archive does not match the previously registered fingerprint",
    )
    counts = {}
    parser = partial(prompts.parse_output, engine.model)
    for (
        kind,
        task,
        arm,
        stage,
        owner,
        content,
        prior,
        old_product,
        old_messages,
        reply,
    ) in observations:
        source = sources[task]
        bucket = (
            counts.setdefault(kind, {}).setdefault(arm, {}).setdefault(stage, Counter())
        )
        bucket["checks"] += 1
        if old_product is not None:
            bucket["historical_stage_completed"] += 1

        output, current = runner.execute_stage(
            engine,
            arm,
            stage,
            source,
            partial(_recorded, (arm, stage), reply, old_messages, bucket),
            content=content,
            prior=prior,
        )
        _verify(current["owner"] == owner, "Stage ownership changed during replay")
        if current["status"] != "parsed":
            bucket[current["status"]] += 1
            continue
        if old_product is not None:
            bucket["same_product" if output == old_product else "changed_product"] += 1
        accepted = acceptance.check_stage(
            engine,
            stage,
            output,
            source,
            content=content,
            prior=prior,
            parse_output=parser,
        )
        bucket["contract_" + accepted["status"]] += 1
    return {
        "scope": "historical development stage compatibility on archived upstream products",
        "cases": _KINDS,
        "assigned_historical_seats": len(seats),
        "archived_model_calls": len(calls),
        "new_model_requests": 0,
        "archive_sha256": archive_sha256,
        "raw_replies_originally_hashed_in_call_receipts": False,
        "measurement_sha256": {
            key: sha256(path.read_bytes()).hexdigest()
            for key, path in engine.program.measurement_files().items()
        },
        "per_provenance_arm_stage": counts,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--regular", type=Path, required=True)
    cli.add_argument("--bold", type=Path, required=True)
    args = cli.parse_args()
    os.environ["SIX_ARMS_FONT_REGULAR"] = str(args.regular.resolve(strict=True))
    os.environ["SIX_ARMS_FONT_BOLD"] = str(args.bold.resolve(strict=True))
    from ..portable_layout_engine import load_engine

    report = evaluate(load_engine(), args.archive)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))


if __name__ == "__main__":
    main()
