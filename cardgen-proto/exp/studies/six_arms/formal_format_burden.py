"""Offline T08 descriptive audit of the original six-arm messages and raw replies."""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms.fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
from six_arms.formal_stage_timing import INDEX
from six_arms.matched_structure_repeats import (
    load_batch,
    missing_prompt,
    received_reply,
)
from six_arms.native_repeated_facts import PINS
from six_arms.paired_delivery_bounds import verified
from six_arms.technical_yield import ARMS, read_lines

TABLES = Path(__file__).resolve().parents[4] / "paper/out/tables"
TABLE = TABLES / "formal_format_burden.json"


def shape(value):
    """Return key occurrences and maximum object/array depth; scalars have depth zero."""
    if not isinstance(value, (dict, list)):
        return 0, 0
    keys = len(value) if isinstance(value, dict) else 0
    children = value.values() if isinstance(value, dict) else value
    depth = 0
    for child in children:
        subkeys, subdepth = shape(child)
        keys += subkeys
        depth = max(depth, subdepth)
    return keys, depth + 1


def wire_shape(text, stage, model):
    # Apply the original decoder's duplicate-key and numeric rules. Count documents
    # before checking business fields, so a protocol-rejected response remains eligible.
    docs = text.strip().splitlines() if stage in model.NATIVE else [text]
    if stage in model.NATIVE and len(docs) != 3:
        return None
    try:
        shapes = [shape(model._load(doc)) for doc in docs]
    except (model.ProtocolError, RecursionError):
        return None
    return sum(k for k, _ in shapes), max(d for _, d in shapes)


def contract(phase, model):
    """Counts transcribed from the pinned parse_output, _content, _tree and _theme."""
    if phase in model.NATIVE:
        # Fixed output fields explicitly named by the original shared instructions.
        # Neither worked-example-only names nor arbitrary copied payload keys are counted.
        keys = {
            "version",
            "createSurface",
            "updateComponents",
            "updateDataModel",
            "surfaceId",
            "catalogId",
            "components",
            "id",
            "children",
            "styles",
            "label",
            "onClick",
            "content",
            "path",
            "value",
            "direction",
            "colors",
        }
        keys |= model.GEOMETRY | model.THEME
        check(
            all(
                re.search(
                    rf"(?<![A-Za-z0-9_]){key}(?![A-Za-z0-9_])", model.SHARED_RULES
                )
                for key in keys
            ),
            "Native instructions omit a counted name",
        )
        return {
            "documents": 3,
            "required_top_keys_per_doc": [2, 2, 2],
            "declared_core_key_names": len(keys),
            "core_scope": "explicit_native_names_lower_bound",
        }
    if phase == "content":
        root = {"size", "domain", "title", "items", "actions"}
        item = {"id", "text", "path", "unit", "label", "entity", "role"}
        action = {"id", "label", "handler"}
        keys = root | item | action
    else:
        root = {"root"}
        keys = root | {"kind", "ref", "children"}
        if phase in {"geometry", "theme"}:
            keys |= {"style"} | model.GEOMETRY
        if phase == "theme":
            keys |= model.THEME | {"direction", "colors"}
    return {
        "documents": 1,
        "required_top_keys_per_doc": [len(root)],
        "declared_core_key_names": len(keys),
        "core_scope": "stage_contract_excluding_copied_payload_keys",
    }


def summarize(rows):
    received = [r for r in rows if r is not None]
    measured = [s for _, s in received if s is not None]
    return {
        "intents": len(rows),
        "replies_with_usage": len(received),
        "no_reply_or_usage": len(rows) - len(received),
        "input_tokens_sum": sum(t for t, _ in received),
        "input_tokens_p50": median([t for t, _ in received]) if received else None,
        "shape_observed": len(measured),
        "shape_unreadable": len(received) - len(measured),
        "reply_key_occurrences_p50": median([k for k, _ in measured])
        if measured
        else None,
        "reply_container_depth_p50": median([d for _, d in measured])
        if measured
        else None,
    }


def audit(root):
    root = Path(root)
    plan = json.loads(verified(root / "live/plan.json", FORMAL_PLAN))
    prep, identity, _, cases = load_batch(root)  # verifies original code and data pins
    check(identity == FORMAL_PLAN, "Wrong formal run")
    model = prep.engine.model
    source_path = Path(model.__file__)
    source_hash = digest(source_path.read_bytes())
    check(
        plan["dependencies"][str(source_path)] == source_hash,
        "Wrong parser/prompt source",
    )
    controls = json.loads((TABLES / "formal_prompt_controls.json").read_bytes())
    costs = json.loads((TABLES / "six_arm_cache_token_cost.json").read_bytes())
    check(controls["formal_plan_sha256"] == FORMAL_PLAN, "Wrong prompt control")
    samples = {
        p: model._example_native()
        if p in model.NATIVE
        else model._json(getattr(model, f"_EXAMPLE_{p.upper()}"))
        for p in model.STAGES
    }
    systems = {
        p: model.build_messages(
            p, model._EXAMPLE_SOURCE, model._EXAMPLE_CONTENT, model._EXAMPLE_STRUCTURE
        )[0]
        for p in model.STAGES
    }
    by_phase = defaultdict(list)
    by_arm = defaultdict(list)
    first_calls = {a: {} for a in ("L1", "L6")}
    seen = set()
    provider_ids = set()
    for obs in read_lines(root / INDEX, PINS["observations"]):
        if obs["checkpoint"] != "raw_first":
            continue
        task, arm, proof = obs["task_id"], obs["arm"], obs["provenance"]
        path = root / proof["outcome_ref"]
        record = json.loads(verified(path, proof["outcome_sha256"]))
        run = record["execution"]
        check(
            (task, arm) == (record["task"], run["arm"])
            and record["arm"] == arm
            and (task, arm) not in seen
            and record["plan_sha256"] == FORMAL_PLAN
            and digest(canonical(run))
            == record["execution_sha256"]
            == proof["execution_sha256"],
            "Invalid seat",
        )
        seen.add((task, arm))
        for step in run["stages"]:
            if step["receipt"] is None:
                check(step["owner"].startswith("program_"), "Missing model receipt")
                continue
            p = step["stage"]
            folder = path.parent / "calls" / p
            if step["status"] == "callback_failed":
                prompt = missing_prompt(folder, step)
                check(not step["receipt"]["usage"], "Unexpected usage without reply")
                row = None
            else:
                reply = received_reply(folder, step)
                check(reply.request_id not in provider_ids, "Duplicate request")
                provider_ids.add(reply.request_id)
                prompt = reply.prompt
                toks = step["receipt"]["usage"]["prompt_tokens"]
                check(type(toks) is int and toks > 0, "Invalid provider input usage")
                measured = wire_shape(reply.wire.decode("utf-8"), p, model)
                check(
                    measured is not None or step["status"] == "stage_rejected",
                    "Unreadable accepted response",
                )
                row = (toks, measured)
                if arm in first_calls:
                    check(
                        p == ("one_shot" if arm == "L1" else "content"),
                        "Unexpected endpoint call",
                    )
                    first_calls[arm][task] = toks
            check(json.loads(prompt)[0] == systems[p], "Stage instructions differ")
            by_phase[p].append(row)
            by_arm[arm].append(row)
    check(seen == {(c["id"], a) for c in cases for a in ARMS}, "Incomplete grid")
    stages = {}
    for p in model.STAGES:
        counts = summarize(by_phase[p])
        exp = [x.get(p, {}) for x in controls["by_arm_by_stage"].values()]
        check(
            counts["intents"] == sum(x.get("model_intents", 0) for x in exp)
            and counts["replies_with_usage"]
            == sum(x.get("matched_provider_reply", 0) for x in exp),
            "Stage count differs",
        )
        keys, depth = wire_shape(samples[p], p, model)
        stages[p] = {
            **contract(p, model),
            "example_key_occurrences": keys,
            "example_container_depth": depth,
            **counts,
        }
    arms = {arm: summarize(by_arm[arm]) for arm in ARMS}
    for arm, s in arms.items():
        cost = costs["arms"][arm]
        check(
            (s["intents"], s["replies_with_usage"], s["input_tokens_sum"])
            == (
                cost["request_intents"],
                cost["metered_requests"],
                cost["prompt_tokens"],
            ),
            "Mismatch with independent token audit",
        )
    pairs = first_calls["L1"].keys() & first_calls["L6"].keys()
    diffs = [first_calls["L1"][k] - first_calls["L6"][k] for k in pairs]
    paired_input = {
        "both_metered_tasks": len(diffs),
        "l1_shorter": sum(d < 0 for d in diffs),
        "equal": diffs.count(0),
        "l1_longer": sum(d > 0 for d in diffs),
        "median_l1_minus_l6_input_tokens": median(diffs),
    }
    return {
        "schema": "formal_format_burden.v1",
        "formal_plan_sha256": FORMAL_PLAN,
        "parser_and_prompt_sha256": source_hash,
        "observations_sha256": PINS["observations"],
        "assigned_per_arm": len(cases),
        "stages": stages,
        "arms": arms,
        "paired_l1_l6_first_input": paired_input,
        "l1_nl_executed": False,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("formal_root", type=Path)
    cli.add_argument("--output", type=Path, help="Default: verify the published table")
    args = cli.parse_args()
    result = audit(args.formal_root)
    if args.output:
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        check(result == json.loads(TABLE.read_bytes()), "Published table differs")
    print("Verified the format metrics against the formal receipts.")
