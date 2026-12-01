"""Compare two official L1 draws on the same frozen prompts and report roster."""

import argparse
import json
import socket
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from . import t08_formal_runner as runner
from . import t08_paired_outcomes as outcome
from . import t08_remaining_pairs as series
from .fixed_content_repeats import artifact_hash, canonical, check, digest
from .formal_arm_content_yield import technical
from .formal_format_burden import TABLES, wire_shape
from .formal_stage_timing import INDEX
from .matched_structure_repeats import missing_prompt, received_reply
from .native_repeated_facts import PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .technical_yield import read_lines

FINAL_T08_SHA = "531898b74179a37c5e35fa496b57b5957eb7c0dd0a93da37f50980348e212981"
PREFLIGHT_SHA = "ad928d71e3fbe55d4b33152157b071e78cf2949360e63735a505597456afbb49"
ROUNDTRIP_SHA = "ec49c7be315e7c36428545257d5ff8346208528a816097805dfdeb36b3152abb"
OUTPUT = "formal_l1_repeat_stability_20261201"


def measurement(run, raw, readable, first, final):
    (step,) = run["stages"]
    check(step["stage"] == runner.STAGE, "Unexpected L1 stage")
    decisions = technical(
        {
            "execution_status": run["status"],
            "exit_status": run["exit"]["status"],
            "before": run["exit"].get("before"),
            "first_sha256": first,
            "final_sha256": final,
        }
    )
    return {
        "raw": raw,
        "readable": readable,
        "contract": digest(canonical(step["product"]))
        if step["status"] == "completed"
        else None,
        "first_artifact": first,
        "final_artifact": final,
        "initial_technical": decisions["raw_first"],
        "final_technical": decisions["after_common_repair"],
    }


def historical(batch, prep, manifest, tasks, controls):
    seats, identities, exact_bytes = {}, set(), 0
    for row in read_lines(batch / INDEX, PINS["observations"]):
        if (row["arm"], row["checkpoint"]) != ("L1", "raw_first"):
            continue
        task, proof = row["task_id"], row["provenance"]
        path = batch / proof["outcome_ref"]
        record = json.loads(verified(path, proof["outcome_sha256"]))
        run = record["execution"]
        check(
            task not in seats
            and (record["task"], record["arm"], record["plan_sha256"])
            == (task, "L1", manifest["formal_plan_sha256"])
            and digest(canonical(run))
            == record["execution_sha256"]
            == proof["execution_sha256"]
            and run["source_canonical_sha256"]
            == manifest["cases"][task]["source_canonical_sha256"],
            "Historical L1 seat lost its registered input, identity or execution seal",
        )
        (step,) = run["stages"]
        stage_dir = path.parent / "calls" / runner.STAGE
        prompt = prep.transport.wire(tasks[task][2]["direct"])
        raw, readable = None, False
        if step["status"] == "callback_failed":
            prompt_old = missing_prompt(stage_dir, step)
        else:
            reply = received_reply(stage_dir, step)
            check(
                reply.request_id not in identities,
                "Repeated historical provider identity",
            )
            identities.add(reply.request_id)
            prompt_old = reply.prompt
            raw = digest(reply.wire)
            readable = (
                wire_shape(reply.wire.decode("utf-8"), runner.STAGE, prep.engine.model)
                is not None
            )
        check(
            json.loads(prompt_old) == tasks[task][2]["direct"],
            "Historical model messages differ",
        )
        exact_bytes += prompt_old == prompt
        seats[task] = measurement(
            run,
            raw,
            readable,
            *(artifact_hash(path.parent, run, moment) for moment in ("first", "final")),
        )
    check(
        seats.keys() == manifest["cases"].keys()
        and len(identities) == controls["provider_replies_with_usage"]
        and sum(r["readable"] for r in seats.values())
        == controls["original_wire_shapes"]["readable"],
        "Historical audit did not account for the complete sealed L1 roster",
    )
    return seats, identities, exact_bytes


def verify_export(path, data):
    """Require an existing projection in custody, even if the live runner could restore it."""
    check(path.read_bytes() == data, "Sealed export bytes differ")


def repeat(vault, batch, prep, manifest, tasks, binding, expected, series_sha):
    directory = vault / series.OUTPUT
    series_binding = json.loads((directory / "series.private.json").read_bytes())
    check(
        series_binding.pop("origin") == outcome.LIVE
        and digest(canonical(series_binding)) == series_sha,
        "Wrong sealed direct-repeat series",
    )
    with (
        patch.object(prep.transport, "seat_lock", side_effect=lambda _: nullcontext()),
        patch.object(prep.transport, "export", side_effect=verify_export),
    ):
        rest, prior_rows, prior = series.previous(vault, prep, manifest, tasks, binding)
        recovered, summaries = series.windows(
            prep, manifest, tasks, series_binding, directory, rest, None
        )
    rows = prior_rows + recovered
    terminal = verified(directory / "paired_observations.public.json", FINAL_T08_SHA)
    check(
        series.report(batch, manifest, rows, prior + summaries, series_sha)
        == json.loads(terminal)
        == expected,
        "The published T08 series did not reproduce",
    )
    identities = {
        r["ledger"]["receipt"]["request_id"] for r in rows if r["provider_completed"]
    }
    direct = {}
    for row in rows:
        if row["arm"] != "direct":
            continue
        check(row["task"] not in direct, "Duplicate sealed direct seat")
        run = row["evaluation"]
        (step,) = run["stages"]
        raw = row["ledger"]["raw_sha256"] if row["provider_completed"] else None
        if raw is not None:
            check(
                raw == step["raw_sha256"], "Repeat evaluation changed the direct reply"
            )
        direct[row["task"]] = measurement(
            run,
            raw,
            row["format"]["format_decoded"] is True,
            *(
                run[f"{m}_native"]["sha256"] if run[f"{m}_native"] else None
                for m in ("first", "final")
            ),
        )
    return direct, identities


def agreement(pairs, field):
    both = [(old[field], new[field]) for old, new in pairs if old[field] and new[field]]
    return {
        "historical_present": sum(bool(old[field]) for old, _ in pairs),
        "repeat_present": sum(bool(new[field]) for _, new in pairs),
        "both_present": len(both),
        "same_among_both": sum(a == b for a, b in both),
    }


def paired_decision(pairs, field):
    states = Counter((old[field], new[field]) for old, new in pairs)
    historical_pass = sum(v for (a, _), v in states.items() if a == "pass")
    repeat_pass = sum(v for (_, b), v in states.items() if b == "pass")
    historical_missing = sum(v for (a, _), v in states.items() if a == "missing")
    repeat_missing = sum(v for (_, b), v in states.items() if b == "missing")
    return {
        "state_counts_historical_then_repeat": {
            f"{a}/{b}": n for (a, b), n in sorted(states.items())
        },
        "historical_confirmed_pass": historical_pass,
        "repeat_confirmed_pass": repeat_pass,
        "pairs_both_known": sum(v for k, v in states.items() if "missing" not in k),
        "known_pass_fail_flips": states["pass", "fail"] + states["fail", "pass"],
        "repeat_minus_historical_missingness_bounds_tasks": [
            repeat_pass - historical_pass - historical_missing,
            repeat_pass - historical_pass + repeat_missing,
        ],
    }


def summarize(registered, old, new):
    missing = dict.fromkeys(
        ("raw", "readable", "contract", "first_artifact", "final_artifact")
    ) | {"initial_technical": "missing", "final_technical": "missing"}
    groups = {}
    for size in ("all_assigned", "2x2", "2x4"):
        pairs = [
            (old[t], new.get(t, missing))
            for t, row in registered.items()
            if size == "all_assigned" or row["size"] == size
        ]
        groups[size] = {
            "assigned_pairs": len(pairs),
            **{
                field: agreement(pairs, field)
                for field in ("raw", "contract", "first_artifact", "final_artifact")
            },
            "readable_wire": {
                "historical": sum(bool(a["readable"]) for a, _ in pairs),
                "repeat": sum(bool(b["readable"]) for _, b in pairs),
                "both": sum(bool(a["readable"] and b["readable"]) for a, b in pairs),
            },
            **{
                field: paired_decision(pairs, field)
                for field in ("initial_technical", "final_technical")
            },
        }
    return groups


def replay(vault, batch):
    preflight = json.loads(
        verified(TABLES / "t08_formal_preflight.json", PREFLIGHT_SHA)
    )
    archive = json.loads(verified(TABLES / "t08_formal_roundtrip.json", ROUNDTRIP_SHA))
    expected = json.loads(
        verified(TABLES / "t08_paired_formal_live.json", FINAL_T08_SHA)
    )
    schedule_sha = preflight["schedule_sha256"]
    series_sha = expected["series_registration_sha256"]
    prep, manifest, tasks, binding = runner.load(vault, batch, schedule_sha)
    old, old_ids, exact_bytes = historical(batch, prep, manifest, tasks, archive)
    new, new_ids = repeat(
        vault, batch, prep, manifest, tasks, binding, expected, series_sha
    )
    check(
        old_ids.isdisjoint(new_ids),
        "Historical and T08 receipts share provider identities",
    )
    blocks = summarize(manifest["cases"], old, new)
    margins = blocks["all_assigned"]["final_technical"]
    check(
        margins["historical_confirmed_pass"]
        == archive["original_terminal_outcomes"]["accepted"]
        and margins["repeat_confirmed_pass"]
        == expected["all_assigned"]["arms"]["direct"]["counts"]["pass"],
        "Published source margins did not reproduce",
    )
    return {
        "scope": "Two official draws of L1 on the earlier formal report topics with the same checked model messages, logged provider configuration and common evaluator. The later draw is the T08 direct arm. Same provider alias does not establish the same deployed version. This is observed cross-batch stability, not a new independent topic set or an equal-time model comparison.",
        "equality_scope": "Raw and emitted-artifact equality compare exact bytes. Contract equality compares the canonical validated payload. All equality rates condition on both sides having the corresponding evidence; all assigned pairs remain in the technical table.",
        "uncertainty_scope": "Deterministic bounds allow unresolved technical results to vary. Differences may reflect stochastic generation or provider and time-window differences. Visual preference and complete delivery are outside this check.",
        "historical_prompts_transport_byte_identical": exact_bytes,
        "qualified_same_messages": len(old),
        "new_model_requests": 0,
        "new_device_runs": 0,
        "source_sha256": {
            "archive_plan": manifest["formal_plan_sha256"],
            "archive_observations": PINS["observations"],
            "t08_schedule": schedule_sha,
            "t08_series": series_sha,
            "t08_terminal": FINAL_T08_SHA,
        },
        "cohorts": blocks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("batch", "vault", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    batch, vault, out = (p.resolve() for p in (args.batch, args.vault, args.out))
    if (
        not batch.is_relative_to(vault)
        or out.parent != vault / OUTPUT
        or out.is_relative_to(batch)
    ):
        parser.error(
            "Use archived custody inputs and the dedicated repeat-stability output"
        )
    denied = AssertionError("No network during replay")
    with (
        patch.object(socket.socket, "connect", side_effect=denied),
        patch.object(socket.socket, "connect_ex", side_effect=denied),
    ):
        result = replay(vault, batch)
    save_once(out, result)
    print(json.dumps(result["cohorts"]["all_assigned"], sort_keys=True))


if __name__ == "__main__":
    main()
