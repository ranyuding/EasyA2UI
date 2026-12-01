"""Test controlled-text representability on the frozen formal L1 responses."""

import argparse
import json
import socket
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import median
from unittest.mock import patch

from . import format_ablation as controlled
from .fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
from .formal_format_burden import TABLES, wire_shape
from .formal_stage_timing import INDEX
from .matched_structure_repeats import load_batch, missing_prompt, received_reply
from .native_repeated_facts import PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .t08_paired_format import assignment_shape
from .technical_yield import read_lines

PUBLIC_TALLIES_SHA = "22e391ca36fb05cd59cfc9b138e00dc5cc5fd22be49809362495aebcd2508a4d"
NATIVE_STAGE = "one_shot"
GATE_FIELDS = (
    "source_canonical_sha256",
    "status",
    "failed_stage",
    "stages_completed",
    "first_native",
    "final_native",
    "first_native_after_entry_repair",
    "exit",
)


def encoded_form(model, product):
    try:
        text = controlled.encode_text(product)
    except (ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
        if "固定封装" in str(exc):
            return "outside_fixed_envelope", None, None
        return "outside_assignment_grammar", None, None
    try:
        restored = controlled.compile_text(text)
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        return "compiled_text_rejected", None, None
    if canonical(restored) != canonical(product):
        return "typed_document_changed", None, None
    wire = "\n".join(model._json(doc) for doc in restored).encode("utf-8")
    return "exact_document_roundtrip", text, wire


def replay(prep, source, registry, original, prompt, wire):
    used = []

    def response(stage, messages):
        if stage != NATIVE_STAGE or messages != prompt or used:
            raise ValueError(
                "Frozen pipeline asked for a different or additional response"
            )
        used.append(stage)
        return wire

    run = prep.engine.execute_case("L1", source, response, registry_case=registry)
    if used != [NATIVE_STAGE] or run["stages"][0]["raw_sha256"] != digest(wire):
        raise ValueError("The common replay did not use the sealed reply once")
    for field in GATE_FIELDS:
        if run[field] != original[field]:
            raise ValueError(f"Frozen common gate or emitted artifact changed: {field}")
    return run


def compare_shapes(model, historical_wire, product, text):
    compact = "\n".join(model._json(doc) for doc in product)
    left, right = (
        wire_shape(compact, NATIVE_STAGE, model),
        assignment_shape(text, model),
    )
    if left is None:
        raise ValueError("A reversible model document lost its native structure")
    return {
        "historical_native_utf8_bytes": len(historical_wire),
        "compact_native_utf8_bytes": len(compact.encode("utf-8")),
        "controlled_utf8_bytes": len(text.encode("utf-8")),
        "native_key_occurrences": left[0],
        "controlled_key_occurrences": right[0],
        "native_container_depth": left[1],
        "controlled_value_depth": right[1],
    }


def inspect(batch, vault):
    batch, vault = batch.resolve(), vault.resolve()
    if not batch.is_relative_to(vault) or TABLES.is_relative_to(vault):
        raise ValueError("Formal archive must remain outside the worktree")
    prep, plan_sha, package, cases = load_batch(batch)
    check(plan_sha == FORMAL_PLAN, "Wrong formal generation registration")
    model = prep.engine.model
    registered = {r["id"]: r for r in cases}
    controls_path = TABLES / "formal_format_burden.json"
    controls_raw = controls_path.read_bytes()
    check(digest(controls_raw) == PUBLIC_TALLIES_SHA, "Changed published format audit")
    controls = json.loads(controls_raw)["arms"]["L1"]
    replies, private, shapes = set(), [], []
    status, gates, wire_counts = Counter(), Counter(), Counter()
    baseline_pass, restored_pass = Counter(), Counter()
    for obs in read_lines(batch / INDEX, PINS["observations"]):
        if obs["checkpoint"] != "raw_first" or obs["arm"] != "L1":
            continue
        task, proof = obs["task_id"], obs["provenance"]
        path = batch / proof["outcome_ref"]
        archived = json.loads(verified(path, proof["outcome_sha256"]))
        original = archived["execution"]
        check(
            task == archived["task"]
            and "L1" == archived["arm"] == original["arm"]
            and archived["plan_sha256"] == plan_sha
            and digest(canonical(original))
            == archived["execution_sha256"]
            == proof["execution_sha256"],
            "Archived L1 run does not identify this formal seat",
        )
        (step,) = original["stages"]
        if step["stage"] != NATIVE_STAGE:
            raise ValueError("Unexpected extra model stage in L1")
        source, registry = package(task)
        prep.queue.ensure_identity(registered[task], source, registry)
        business = prep.engine.trial.source_for(
            json.loads(source), registry["data_model"]
        )
        prompt = model.build_messages(NATIVE_STAGE, business)
        folder = path.parent / "calls/one_shot"
        row = {
            "task": task,
            "original_gate": original["status"],
            "outcome_sha256": proof["outcome_sha256"],
        }
        baseline_pass[original["status"]] += 1
        private.append(row)
        if step["status"] == "callback_failed":
            check(
                json.loads(missing_prompt(folder, step)) == prompt,
                "Missing reply had another prompt",
            )
            row["outcome"] = "missing_provider_reply"
            status[row["outcome"]] += 1
            continue
        reply = received_reply(folder, step)
        check(
            reply.request_id not in replies and json.loads(reply.prompt) == prompt,
            "Repeated request or changed business message",
        )
        replies.add(reply.request_id)
        raw = reply.wire.decode("utf-8")
        readable = wire_shape(raw, NATIVE_STAGE, model) is not None
        wire_counts["readable" if readable else "unreadable"] += 1
        try:
            product = model.parse_output(NATIVE_STAGE, raw, business)
        except (model.ProtocolError, RecursionError):
            check(
                step["status"] == "stage_rejected",
                "Originally accepted stage now rejects",
            )
            status["original_native_parser_rejected"] += 1
            row["outcome"] = "original_native_parser_rejected"
            continue
        check(
            step["status"] == "completed"
            and canonical(reply.product) == canonical(product),
            "The frozen native parse changed",
        )
        outcome, text, wire = encoded_form(model, product)
        status[outcome] += 1
        row["outcome"] = outcome
        gates[f"{original['status']}/{outcome}"] += 1
        if wire is None:
            continue
        wire_counts["original_provider_bytes_equal"] += wire == reply.wire
        check(
            canonical(model.parse_output(NATIVE_STAGE, wire.decode("utf-8"), business))
            == canonical(product),
            "Native parser does not preserve the rewritten document",
        )
        replayed = replay(prep, business, registry, original, prompt, wire)
        restored_pass[replayed["status"]] += 1
        row["original_provider_sha256"] = sha256(reply.wire).hexdigest()
        row["restored_native_sha256"] = sha256(wire).hexdigest()
        row["first_artifact_sha256"] = (
            original["first_native"]["sha256"] if original["first_native"] else None
        )
        row["final_artifact_sha256"] = (
            original["final_native"]["sha256"] if original["final_native"] else None
        )
        shapes.append(compare_shapes(model, reply.wire, product, text))

    check(
        len(private) == len({r["task"] for r in private}) == controls["intents"]
        and len(replies) == controls["replies_with_usage"]
        and wire_counts["readable"] == controls["shape_observed"]
        and sum(status.values()) == len(private),
        "The replay no longer matches the formal L1 roster and reply audit",
    )
    count = status["exact_document_roundtrip"]
    summary = {
        "scope": "Post-hoc representability and replay on all archived formal L1 responses. Existing outputs are encoded as controlled text and restored before the identical L1 common exit. This is distinct from asking a model to write the controlled format or interpret unrestricted natural language.",
        "assigned": len(private),
        "provider_replies_with_usage": len(replies),
        "original_wire_shapes": dict(wire_counts),
        "roundtrip_outcomes": dict(status),
        "native_parse_accepted_original_terminal_by_conversion": dict(
            sorted(gates.items())
        ),
        "exact_common_exit_replays": count,
        "original_terminal_outcomes": dict(baseline_pass),
        "restored_terminal_outcomes_within_exact_replays": dict(restored_pass),
        "encoding_panel": {
            "schema": "paired deterministic serialization of the same parsed document, not actual model output lengths in the counterfactual format",
            "pairs": len(shapes),
            "median_by_representation_feature": {
                k: median(r[k] for r in shapes) for k in shapes[0]
            },
            "controlled_utf8_shorter_pairs": sum(
                r["controlled_utf8_bytes"] < r["compact_native_utf8_bytes"]
                for r in shapes
            ),
        },
        "new_model_calls": 0,
        "new_device_runs": 0,
        "source_sha256": {
            "formal_plan": FORMAL_PLAN,
            "observation_index": PINS["observations"],
            "format_burden": PUBLIC_TALLIES_SHA,
            "controlled_codec": sha256(
                Path(controlled.__file__).read_bytes()
            ).hexdigest(),
            "private_outcome_ledger": digest(canonical(private)),
        },
    }
    return private, summary


def refuse_network(*args, **kwargs):
    raise RuntimeError("The formal format audit is an offline replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.resolve().parent != args.vault.resolve():
        parser.error("Store the original artifact identities only in custody")
    with (
        patch.object(socket.socket, "connect", refuse_network),
        patch.object(socket.socket, "connect_ex", refuse_network),
    ):
        details, result = inspect(args.batch, args.vault)
    save_once(args.out / "replay.private.json", details)
    save_once(args.out / "summary.public.json", result)
    print(json.dumps(result, ensure_ascii=False))
