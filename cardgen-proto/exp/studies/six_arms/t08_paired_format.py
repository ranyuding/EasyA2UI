"""Interleave the two T08 formats on the eight registered development requests."""

import argparse
import hashlib
import importlib.util
import json
import random
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter

from . import format_ablation as controlled
from .formal_format_burden import shape, wire_shape

ARMS = ("direct", "controlled_text")
SEED = 31415927
PILOT = "t08_text_format_dev8_20261201"
PINS = {
    "run.py": "f6314da27b4a3da4baca1b00945fb6861e062da3ce1f15caefcf3a28115624f4",
    "registration.private.json": "f4f10d4a3a98080ab22a4e3a42452c7a6bc77ede7a7ff5d3b1be7c76dd0afff0",
    "completion.private.json": "689be1771607113e3fb9a493e33475d37356fe1734ddcbd41bb7f47dc9194a4f",
}
PROFILE = {
    "model": "deepseek-flash",
    "url": "https://api.deepseek.com/chat/completions",
    "temperature": 0,
    "thinking": {"type": "disabled"},
    "stream": False,
    "max_tokens": 8192,
}
KEY_VARIABLE = "FUSION_OFFICIAL_API_KEY"
TOKEN_FIELDS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f"Registered dependency changed: {path.name}")
    return data


def balanced_order(sizes, seed=SEED):
    """Shuffle pairs and balance which format goes first within both sizes."""
    rng = random.Random(seed)
    if Counter(sizes.values()) != {"2x2": 4, "2x4": 4}:
        raise ValueError("Expected four real development inputs at each card size")
    order = []
    for size in ("2x2", "2x4"):
        block = sorted(task for task, value in sizes.items() if value == size)
        rng.shuffle(block)
        order.extend(
            (task, ARMS if i < 2 else ARMS[::-1]) for i, task in enumerate(block)
        )
    rng.shuffle(order)
    return [{"task": task, "arms": list(arms)} for task, arms in order]


def load(vault):
    folder = vault / PILOT
    pinned = {name: verify(folder / name, expected) for name, expected in PINS.items()}
    previous = json.loads(pinned["registration.private.json"])
    for name, expected in previous["source_files"].items():
        verify(Path(name), expected)
    spec = importlib.util.spec_from_file_location(
        "registered_t08_pilot", folder / "run.py"
    )
    pilot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pilot)
    if (pilot.transport.API, pilot.transport.MODEL) != (
        PROFILE["url"],
        PROFILE["model"],
    ):
        raise ValueError("Registered endpoint or model changed")
    cases = pilot.data()
    if pilot.registration(cases) != previous:
        raise ValueError("Historical pilot registration changed")
    tasks, entries = {}, {}
    for task, (kind, source, _history, original, text) in cases.items():
        if kind != "historical":
            continue
        direct = pilot.stage.model.build_messages("one_shot", source)
        if (
            len(direct) != 2
            or len(text) != 2
            or direct[1] != text[1]
            or direct[0] == text[0]
        ):
            raise ValueError("The two prompts did not isolate the response format")
        messages = dict(zip(ARMS, (direct, text), strict=True))
        tasks[task] = (source, messages)
        entries[task] = {
            "size": source["size"],
            "source_sha256": original["source_canonical_sha256"],
            "business_message_sha256": digest(pilot.wire(direct[1])),
            "messages_sha256": {
                arm: digest(pilot.wire(message)) for arm, message in messages.items()
            },
        }
    registration = {
        "scope": "T08 developer pilot, two formats interleaved in one single-request queue",
        "design": "Adjacent same-input pairs with two direct-first and two controlled-first per size",
        "seed": SEED,
        "provider_payload_without_messages": PROFILE,
        "pilot_sha256": PINS,
        "runner_sha256": digest(Path(__file__).read_bytes()),
        "maximum_provider_intents": 16,
        "stop_rule": "Stop after the first absent, pending or rejected provider receipt. Never repost a registered intent.",
        "pairs": balanced_order(
            {task: entry["size"] for task, entry in entries.items()}
        ),
        "cases": entries,
    }
    return pilot, tasks, registration


def assignment_shape(raw, model):
    """Count explicit assignment keys plus JSON keys and deepest value written by the model."""
    lines = raw.strip().splitlines()
    values = [shape(model._load(lines[-1].strip().removeprefix("样值 = ")))]
    fields = 1
    for line in lines[:-1]:
        if match := controlled.ASSIGNMENT.fullmatch(line.strip()):
            fields += 1
            values.append(shape(model._load(match[3])))
    return fields + sum(keys for keys, _ in values), max(depth for _, depth in values)


def seat_ledger(transport, root, expected_prompt):
    (ledger,) = transport.physical_ledger(root)["records"]
    if (
        ledger["messages_sha256"] != expected_prompt
        or ledger["origin"] != "official_http"
    ):
        raise ValueError(
            "Seat ledger did not preserve the registered prompt and provider"
        )
    verify(root / "calls/one_shot/messages.json", expected_prompt)
    if ledger["state"] == "completed":
        receipt = ledger["receipt"]
        if (
            receipt["returned_model"],
            receipt["physical_attempts"],
            receipt["http_status"],
        ) != (
            PROFILE["model"],
            1,
            200,
        ):
            raise ValueError("Completed request has unexpected model or attempt count")
        verify(root / "calls/one_shot/response.txt", ledger["raw_sha256"])
    return ledger


def observe(pilot, root, task, arm, task_data, entry, issue):
    transport = pilot.transport
    source, messages = task_data
    root.mkdir(parents=True, exist_ok=True)
    archived = root / "result.private.json"
    if archived.is_file():
        row = json.loads(archived.read_bytes())
        if (row["task"], row["arm"], row["input"]) != (task, arm, entry):
            raise ValueError("Archived result has a different task, format or input")
        if row["ledger"] != seat_ledger(transport, root, entry["messages_sha256"][arm]):
            raise ValueError("Archived result disagrees with the request ledger")
        return row
    already_registered = bool(transport.physical_ledger(root)["records"])
    caller = transport.make_caller(root, issue)
    observed = {"format_decoded": None, "compile_ms": None, "wire_shape": None}

    def callback(phase, native_messages):
        if phase != "one_shot" or native_messages != messages["direct"]:
            raise ValueError("Common gate requested different input")
        reply = caller(phase, messages[arm])
        raw = reply["raw"]
        if arm == "direct":
            observed["wire_shape"] = wire_shape(raw, phase, pilot.stage.model)
            observed["format_decoded"] = observed["wire_shape"] is not None
            result = reply
        else:
            started = perf_counter()
            try:
                native = controlled.compile_text(raw)
                result = {
                    **reply,
                    "raw": "\n".join(pilot.stage.model._json(m) for m in native),
                }
            except (TypeError, ValueError, RecursionError):
                observed["format_decoded"] = False
                raise
            finally:
                observed["compile_ms"] = round((perf_counter() - started) * 1000, 4)
            observed["format_decoded"] = True
            observed["wire_shape"] = assignment_shape(raw, pilot.stage.model)
        return result

    evaluation = pilot.stage.execute_case("L1", source, callback)
    if evaluation["source_canonical_sha256"] != entry["source_sha256"]:
        raise ValueError("Shared evaluator used a different raw business source")
    ledger = seat_ledger(transport, root, entry["messages_sha256"][arm])
    complete = ledger["state"] == "completed"
    if evaluation["stages"][0]["status"] == "completed":
        items = [shape(value) for value in evaluation["stages"][0]["product"]]
        observed["native_json_shape"] = (
            sum(keys for keys, _ in items),
            max(depth for _, depth in items),
        )
    row = {
        "task": task,
        "arm": arm,
        "input": entry,
        "provider_completed": complete,
        "ledger": ledger,
        "format": observed,
        "evaluation": evaluation,
        "live_execution_ms": evaluation["elapsed_ms"]
        if not already_registered
        else None,
    }
    transport.export(archived, transport.wire(row))
    return row


def med(values):
    usable = [value for value in values if value is not None]
    return median(usable) if usable else None


def summarize(rows, planned=8):
    arms = {}
    verified_ids = set()
    for arm in ARMS:
        assigned = [row for row in rows if row["arm"] == arm]
        replies = [row for row in assigned if row["provider_completed"]]
        usages = []
        for row in replies:
            receipt = row["ledger"]["receipt"]
            uid = receipt.get("request_id")
            if uid and uid in verified_ids:
                raise ValueError("Duplicate provider response identity")
            if uid:
                verified_ids.add(uid)
            usage = receipt.get("usage")
            if isinstance(usage, dict) and all(
                type(usage.get(k)) is int for k in TOKEN_FIELDS
            ):
                if not (
                    usage["prompt_tokens"] + usage["completion_tokens"]
                    == usage["total_tokens"]
                    and usage["prompt_cache_hit_tokens"]
                    + usage["prompt_cache_miss_tokens"]
                    == usage["prompt_tokens"]
                ):
                    raise ValueError("Provider usage does not reconcile")
                usages.append(usage)

        results = [row["evaluation"] for row in replies]
        shapes = [
            row["format"]["wire_shape"]
            for row in replies
            if row["format"]["wire_shape"] is not None
        ]
        native_shapes = [
            row["format"]["native_json_shape"]
            for row in replies
            if "native_json_shape" in row["format"]
        ]
        arms[arm] = {
            "assigned": planned,
            "recorded": len(assigned),
            "replies": len(replies),
            "usage_observed": len(usages),
            "request_ids_observed": sum(
                bool(row["ledger"]["receipt"].get("request_id")) for row in replies
            ),
            "receipt_tokens": {
                k: sum(usage[k] for usage in usages) for k in TOKEN_FIELDS
            }
            if usages
            else None,
            "decoded_response_format": sum(
                row["format"]["format_decoded"] is True for row in replies
            ),
            "decoded_common_native_protocol": len(native_shapes),
            "passed_source_checks": sum(
                bool(result["first_native"])
                and not result["first_native"]["checks"]["errors"]
                for result in results
            ),
            "first_technical_pass": sum(
                result["status"] == "accepted"
                and result["exit"]["status"] == "no_change"
                for result in results
            ),
            "final_technical_pass": sum(
                result["status"] == "accepted" for result in results
            ),
            "technical_states": dict(
                sorted(Counter(result["status"] for result in results).items())
            ),
            "finish_reasons": dict(
                sorted(
                    Counter(
                        str(row["ledger"]["receipt"].get("finish_reason"))
                        for row in replies
                    ).items()
                )
            ),
            "median_written_fields": med([fields for fields, _ in shapes]),
            "median_written_value_depth": med([depth for _, depth in shapes]),
            "median_common_native_fields": med([fields for fields, _ in native_shapes]),
            "median_common_native_depth": med([depth for _, depth in native_shapes]),
            "median_http_ms": med(
                [row["ledger"]["receipt"]["http_ms"] for row in replies]
            ),
            "median_compile_ms": med([row["format"]["compile_ms"] for row in replies]),
            "median_live_execution_ms": med(
                [row["live_execution_ms"] for row in replies]
            ),
        }
    matched = {
        (row["task"], row["arm"]): row for row in rows if row["provider_completed"]
    }
    names = {
        (True, True): "both_pass",
        (True, False): "direct_only",
        (False, True): "controlled_text_only",
        (False, False): "both_fail",
    }
    paired, differences = Counter(), {key: [] for key in ("http_ms", *TOKEN_FIELDS)}
    for task in {task for task, _ in matched}:
        if not all((task, arm) in matched for arm in ARMS):
            continue
        direct, text = (matched[task, arm] for arm in ARMS)
        paired[
            names[
                tuple(r["evaluation"]["status"] == "accepted" for r in (direct, text))
            ]
        ] += 1
        first, second = (row["ledger"]["receipt"] for row in (direct, text))
        for key, values in differences.items():
            a, b = (
                (r.get(key) if key == "http_ms" else (r.get("usage") or {}).get(key))
                for r in (first, second)
            )
            if type(a) in (int, float) and type(b) in (int, float):
                values.append(b - a)
    return {
        "arms": arms,
        "paired_final_technical": {name: paired[name] for name in names.values()},
        "unpaired": planned - sum(paired.values()),
        "paired_controlled_minus_direct": {
            key: {"pairs": len(values), "median": med(values)}
            for key, values in differences.items()
        },
        "provider_intents": len(rows),
        "known_physical_attempts": sum(
            row["ledger"]["receipt"].get("physical_attempts") or 0 for row in rows
        ),
        "incomplete_provider_receipts": sum(
            not row["provider_completed"] for row in rows
        ),
        "verified_distinct_request_ids": len(verified_ids),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run"))
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sha")
    args = parser.parse_args()
    vault, output = args.vault.resolve(), args.out.resolve()
    if output.parent != vault or output.name == PILOT:
        parser.error("Use a separate private output directory directly under the vault")
    pilot, tasks, registration = load(vault)
    lock = output / "registration.private.json"
    payload = pilot.wire(registration)
    lock_sha = digest(payload)
    if args.command == "prepare":
        output.mkdir()
        pilot.emit(lock, registration)
        print(
            json.dumps(
                {
                    "registration_sha256": lock_sha,
                    "pairs": len(registration["pairs"]),
                    "provider_intents": 0,
                }
            )
        )
        return
    if args.sha != lock_sha or verify(lock, lock_sha) != payload:
        raise ValueError("Wrong registered plan")
    issue = pilot.transport.make_deepseek_issue(env_var=KEY_VARIABLE)
    rows = []
    with pilot.transport.seat_lock(output):
        for pair in registration["pairs"]:
            task = pair["task"]
            for arm in pair["arms"]:
                row = observe(
                    pilot,
                    output / "seats" / task / arm,
                    task,
                    arm,
                    tasks[task],
                    registration["cases"][task],
                    issue,
                )
                rows.append(row)
                if not row["provider_completed"]:
                    break
            if not rows[-1]["provider_completed"]:
                break
        summary = {
            "registration_sha256": lock_sha,
            "end_state": "complete"
            if len(rows) == 16 and rows[-1]["provider_completed"]
            else "stopped_provider_receipt",
            **summarize(rows),
        }
        pilot.emit(
            output / "completion.private.json",
            {"summary": summary, "observations": rows},
        )
        pilot.emit(output / "summary.public.json", summary)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
