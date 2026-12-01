"""Freeze the formal T08 pair order and exactly verify both prompts offline."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from . import format_ablation as controlled
from .fixed_content_repeats import FORMAL_PLAN, canonical, digest
from .formal_format_burden import TABLES
from .formal_stage_timing import INDEX
from .matched_structure_repeats import load_batch, missing_prompt, received_reply
from .native_repeated_facts import PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .t08_paired_format import ARMS, PROFILE, SEED
from .technical_yield import read_lines


def paired_order(sizes):
    if set(sizes.values()) != {"2x2", "2x4"}:
        raise ValueError("Both declared size strata are required")
    rng = random.Random(SEED)
    pairs = []
    for size in ("2x2", "2x4"):
        cases = sorted(task for task in sizes if sizes[task] == size)
        rng.shuffle(cases)
        direct_first = len(cases) // 2 + (len(cases) % 2 and rng.randrange(2))
        for i, task in enumerate(cases):
            order = ARMS if i < direct_first else ARMS[::-1]
            pairs.append({"task": task, "size": size, "arms": list(order)})
    rng.shuffle(pairs)
    return pairs


def prepare(batch, vault):
    if not batch.is_relative_to(vault) or TABLES.is_relative_to(vault):
        raise ValueError("Formal inputs must remain in custody")
    prep, plan_sha, package, cases = load_batch(batch)
    if plan_sha != FORMAL_PLAN:
        raise ValueError("Unexpected frozen generation run")
    parameters = json.loads((batch / "live/plan.json").read_bytes())["parameters"]
    if (
        parameters["initial_http_attempts_per_stage"],
        parameters["max_tokens_per_response"],
        parameters["model"],
        parameters["temperature"],
        parameters["thinking"],
    ) != (1, PROFILE["max_tokens"], PROFILE["model"], PROFILE["temperature"], False):
        raise ValueError("T08 request configuration differs from the formal baseline")
    originals = {case["id"]: case for case in cases}
    assets = {}
    stage = "one_shot"
    for row in read_lines(batch / INDEX, PINS["observations"]):
        if row["checkpoint"] != "raw_first" or row["arm"] != "L1":
            continue
        task = row["task_id"]
        proof = row["provenance"]
        file = batch / proof["outcome_ref"]
        outcome = json.loads(verified(file, proof["outcome_sha256"]))
        run = outcome["execution"]
        if (
            task in assets
            or (outcome["task"], outcome["arm"]) != (task, "L1")
            or outcome["plan_sha256"] != plan_sha
            or digest(canonical(run)) != proof["execution_sha256"]
        ):
            raise ValueError("Unfrozen or duplicate formal case")
        (one_shot,) = run["stages"]
        wire, registry = package(task)
        prep.queue.ensure_identity(originals[task], wire, registry)
        source = prep.engine.trial.source_for(json.loads(wire), registry["data_model"])
        direct = prep.engine.model.build_messages(stage, source)
        text = controlled.build_messages(stage, source)
        folder = file.parent / "calls/one_shot"
        if one_shot["status"] == "callback_failed":
            reference = missing_prompt(folder, one_shot)
        else:
            reference = received_reply(folder, one_shot).prompt
        if (
            direct != json.loads(reference)
            or direct != controlled.model.build_messages(stage, source)
            or len(direct) != 2
            or len(text) != 2
            or direct[1] != text[1]
            or direct[0] == text[0]
            or one_shot["stage"] != stage
        ):
            raise ValueError(
                "The pair did not isolate the declared response-format change"
            )
        assets[task] = {
            "size": source["size"],
            "source_canonical_sha256": digest(canonical(source)),
            "business_message_sha256": digest(canonical(direct[1])),
            "prompt_sha256": {
                arm: digest(canonical(prompt))
                for arm, prompt in zip(ARMS, (direct, text), strict=True)
            },
        }
    if assets.keys() != originals.keys() or Counter(
        x["size"] for x in assets.values()
    ) != {"2x2": 169, "2x4": 50}:
        raise ValueError("The T08 manifest must retain the entire formal roster")
    order = paired_order({task: row["size"] for task, row in assets.items()})
    registration = {
        "schema": "t08-formal-preflight-v1",
        "scope": "Prospective paired reruns on the previously used formal roster; not new independent queries.",
        "formal_plan_sha256": plan_sha,
        "observation_index_sha256": PINS["observations"],
        "codec_sha256": digest(Path(controlled.__file__).read_bytes()),
        "schedule_code_sha256": digest(Path(__file__).read_bytes()),
        "request_profile": PROFILE,
        "pair_order_seed": SEED,
        "maximum_planned_intents": len(assets) * 2,
        "planned_physical_attempts_per_intent": 1,
        "status": "prepared_no_requests",
        "pairs": order,
        "cases": assets,
    }
    counts = Counter((r["size"], r["arms"][0]) for r in order)
    public = {
        "scope": registration["scope"],
        "assigned_per_format": len(assets),
        "stratification": dict(Counter(x["size"] for x in assets.values())),
        "pair_order_counts": {
            size: {a: counts[size, a] for a in ARMS} for size in ("2x2", "2x4")
        },
        "verified_archived_direct_prompts": len(assets),
        "pairs_with_identical_business_message": len(assets),
        "planned_provider_intents": registration["maximum_planned_intents"],
        "sent_provider_intents": 0,
        "status": registration["status"],
        "schedule_sha256": digest(canonical(registration)),
        "inference": "The two formats share the frozen business source, model and common output gates. Only the declared response format and its example differ. Pair order is randomized within dimension, each pair remains adjacent. No output or independent topic transfers are implied by preflight.",
    }
    return registration, public


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    batch, vault, out = (v.resolve() for v in (args.batch, args.vault, args.out))
    if out.parent != vault or out == batch:
        parser.error("Use an isolated output directory under custody")
    manifest, public = prepare(batch, vault)
    save_once(out / "registration.private.json", manifest)
    save_once(out / "preflight.public.json", public)
    print(json.dumps(public))
