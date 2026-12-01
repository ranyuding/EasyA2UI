"""Six-arm confirmation execution. Transport and private custody are caller-owned."""

import json
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from time import perf_counter_ns

from . import acceptance, prompts

ARMS = ("L1", "L2", "L3", "L4", "L5", "L6")
STAGES = ("content", "structure", "geometry", "theme", "emit")


class TransportUnconfirmed(Exception):
    """A request was attempted without a received response."""


@dataclass(frozen=True)
class ModelReply:
    text: str
    model: str
    provider_receipt: str
    input_tokens: int | None
    output_tokens: int | None

    def __post_init__(self):
        if not isinstance(self.text, str) or not all(
            isinstance(value, str) and value.strip()
            for value in (self.model, self.provider_receipt)
        ):
            raise TypeError(
                "A received model reply needs text and an identified receipt"
            )
        if any(
            type(value) is not int or value < 0
            for value in (self.input_tokens, self.output_tokens)
            if value is not None
        ):
            raise ValueError("Model usage must be nonnegative provider counts")

    def receipt_fields(self):
        fields = {"model": self.model, "provider_receipt": self.provider_receipt}
        if self.input_tokens is not None:
            fields["input_tokens"] = self.input_tokens
        if self.output_tokens is not None:
            fields["output_tokens"] = self.output_tokens
        return fields


def digest(value):
    data = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return sha256(data).hexdigest()


def elapsed(start):
    return (perf_counter_ns() - start) / 1_000_000


def group_selected_entities(content):
    """Keep each known entity together, ordered by its first selected fact."""
    groups = {}
    for item in content["items"]:
        key = ("entity", item["entity"]) if item.get("entity") else ("item", item["id"])
        groups.setdefault(key, []).append(item)
    return {**content, "items": [item for group in groups.values() for item in group]}


def execute_stage(engine, arm, stage, source, call_model, *, content=None, prior=None):
    """Run a single stage on explicit inputs for end-to-end or matched replays."""
    if arm not in ARMS or stage not in (("one_shot",) if arm == "L1" else STAGES):
        raise ValueError(f"Invalid route {arm}/{stage}")
    owner = (
        engine.trial.CONDITIONS.CONDITIONS[arm][stage] if arm != "L1" else "one_shot"
    )
    receipt = {"stage": stage, "owner": owner, "model_intents": 0}
    start = perf_counter_ns()
    try:
        stage_source = prompts.stage_source(stage, source)
        stage_content = prompts.stage_content(content)
        receipt["stage_input_sha256"] = digest([stage_source, stage_content, prior])
        if owner == "one_shot" or owner.startswith("model_"):
            theme_catalog = prompts.load_theme_catalog(
                engine.program.EASY / "rules" / "themes.json"
            )
            messages = prompts.build_messages(
                engine.model,
                stage,
                source,
                content,
                prior,
                theme_catalog=theme_catalog,
                native_alignment=engine.native_alignment,
            )
            receipt.update(prompt_sha256=digest(messages), model_intents=1)
            call_start = perf_counter_ns()
            try:
                reply = call_model(arm, stage, messages)
            finally:
                receipt["callback_ms"] = elapsed(call_start)
            if not isinstance(reply, ModelReply):
                raise TypeError("The model transport must return a ModelReply")
            raw = reply.text
            receipt.update(reply.receipt_fields())
        else:
            if stage == "structure":
                stage_content = group_selected_entities(stage_content)
            raw = engine._program_wire(stage, stage_content, prior, stage_source)
        receipt["wire_sha256"] = sha256(raw.encode()).hexdigest()
        product = prompts.parse_output(engine.model, stage, raw, source, content, prior)
        receipt.update(status="parsed", product_sha256=digest(product))
        return product, receipt
    except TransportUnconfirmed:
        receipt.update(status="transport_unconfirmed")
        return None, receipt
    except (ValueError, KeyError, IndexError) as exc:
        receipt.update(
            status="stage_rejected", failure_type=type(exc).__name__, detail=str(exc)
        )
        return None, receipt
    finally:
        receipt["stage_ms"] = elapsed(start)


def execute_case(engine, arm, source, call_model, *, requirements=None):
    """One first attempt per owned stage. A shared repair follows native emission."""
    if arm not in ARMS:
        raise ValueError(f"Invalid arm {arm}")
    # Caller owns source and may reuse it across arms.
    source = deepcopy(source)
    parse = partial(prompts.parse_output, engine.model)
    result = {
        "arm": arm,
        "source_sha256": digest(source),
        "stages": [],
        "first_native": None,
        "final_native": None,
    }
    start = perf_counter_ns()
    content = tree = None
    for_independent_review = []
    for stage in ("one_shot",) if arm == "L1" else STAGES:
        product, row = execute_stage(
            engine, arm, stage, source, call_model, content=content, prior=tree
        )
        result["stages"].append(row)
        if row["status"] != "parsed":
            result.update(status=row["status"], failed_stage=stage)
            break
        if stage in ("one_shot", "emit"):
            result["first_native"] = product
        checks = acceptance.check_stage(
            engine,
            stage,
            product,
            source,
            content=content,
            prior=tree,
            parse_output=parse,
        )
        row["contract"] = checks
        if checks["status"] != "pass":
            result.update(
                status="contract_rejected"
                if checks["status"] == "fail"
                else "contract_unknown",
                failed_stage=stage,
            )
            break
        if requirements is not None:
            for_independent_review.append((row, product, content, tree))
        if stage == "content":
            content = product
        elif stage in ("one_shot", "emit"):
            break
        else:
            tree = product

    result["generation_ms"] = elapsed(start)
    for row, product, content, tree in for_independent_review:
        row["independent_requirements"] = acceptance.check_stage(
            engine,
            row["stage"],
            product,
            source,
            content=content,
            prior=tree,
            requirements=requirements,
            parse_output=parse,
        )
    # These defaults include every assigned seat in the eventual paired table.
    result.update(first_technical=None, final_technical=None)
    if result["first_native"] is None or result.get("failed_stage") is not None:
        if result["status"] not in ("transport_unconfirmed", "contract_unknown"):
            result.update(first_technical=False, final_technical=False)
        return result

    start = perf_counter_ns()
    finishing = {"entry": {"status": "not_attempted"}}
    engine._finish(result["first_native"], source, finishing)
    result["common_exit_ms"] = elapsed(start)
    report = finishing["exit"]
    before, after = report.get("before"), report.get("after")
    result.update(
        status=finishing["status"],
        exit=report,
        first_technical=None if before is None else not before,
        final_technical=None if after is None else not after,
        first_native_sha256=finishing["first_native"]["sha256"],
        final_native_sha256=finishing["final_native"]["sha256"],
        final_native=finishing["final_native"]["text"],
    )
    if finishing["status"] == "artifact_checks_rejected":
        result["final_technical"] = False
        if finishing["first_native"]["checks"]["errors"]:
            result["first_technical"] = False
    if report["status"] == "repaired":
        final = engine.native.parse(
            result["final_native"].encode(), native_alignment=engine.native_alignment
        )
        if engine.native.material(final) != engine.native.material(
            result["first_native"]
        ):
            raise RuntimeError(
                "The common repair violated native material preservation"
            )
    return result
