"""Verify registered native-prompt DEV10 calls and emit aggregate-only evidence."""

import argparse
import json
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
from statistics import median

from ..content_choice import transport
from ..portable_layout_engine import load_engine
from . import dev_native_prompt_pair as pair
from . import dev_native_prompt_suffix as continuation

REQUIRE = pair.REQUIRE
TOKEN_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)
UNKNOWN = {
    "unaccounted",
    "unconfirmed_intent",
    "transport_unconfirmed",
    "geometry_unknown",
    "contract_unknown",
}


def queue(targets):
    return [(target, variant) for target in targets for variant in target["order"]]


def read_optional(path, pin=None):
    if pin is not None:
        return pair.read_json(path, pin)
    try:
        return pair.read_json(path)
    except (FileNotFoundError, json.JSONDecodeError):
        # An active writer creates individual results and the summary once.
        return None


def row_tallies(engine, target, raw, assessment):
    tallies = Counter()
    if not assessment.get("parsed"):
        return tallies
    product = pair.prompts.parse_output(
        engine.model,
        target["stage"],
        raw,
        target["source"],
        content=target["content"],
        tree=target["prior"],
    )
    for node in product[1]["updateComponents"]["components"]:
        if node.get("component") == "Row":
            styles = node.get("styles")
            if not isinstance(styles, dict):
                tallies["invalid_styles"] += 1
            elif "alignItems" not in styles:
                tallies["omitted_default_center"] += 1
            else:
                value = styles["alignItems"]
                key = value if value in ("top", "center", "bottom") else "invalid_enum"
                tallies[key] += 1
    return tallies


def sealed_observation(engine, seat, target, variant, identifiers):
    """Inspect append-only files and the official transport ledger, without dispatch."""
    stage = target["stage"]
    call = seat / "calls" / stage
    prefix = {key: target[key] for key in ("index", "arm", "stage", "kind")}
    prefix["variant"] = variant
    evaluated = {"row": None, "row_alignment": {}, "receipt": None}
    if not (call / "intent.json").is_file():
        REQUIRE(not (seat / "result.json").exists(), "Result lacks a registered intent")
        return evaluated | {"status": "unaccounted"}

    intent = pair.read_json(call / "intent.json")
    expected = transport.wire(target["messages"][variant])
    message_sha = transport.sha(expected)
    REQUIRE(
        intent["stage"] == stage
        and intent["messages_sha256"] == message_sha
        and (call / "messages.json").read_bytes() == expected,
        "Observed intent differs from the registered target",
    )
    (logged,) = transport.physical_ledger(seat)["records"]
    local_id = intent["local_request_id"]
    REQUIRE(
        logged["origin"] == "official_http"
        and logged["stage"] == stage
        and logged["local_request_id"] == local_id
        and logged["messages_sha256"] == message_sha
        and local_id not in identifiers["local"],
        "Transport ledger does not bind this unique official intent",
    )
    identifiers["local"].add(local_id)
    if not (call / "seal.json").is_file():
        return evaluated | {"status": "unconfirmed_intent"}

    seal = pair.read_json(call / "seal.json")
    receipt = pair.read_json(call / "call.json", seal["receipt_sha256"])
    REQUIRE(
        all(seal.get(key) == value for key, value in intent.items())
        and all(
            seal[key] == logged[key]
            for key in ("state", "raw_sha256", "receipt_sha256")
        )
        and receipt == logged["receipt"]
        and receipt["stage"] == stage
        and receipt.get("requested_model") == transport.MODEL,
        "Sealed provider receipt or official model differs",
    )
    request_id = receipt.get("request_id")
    if request_id is not None:
        REQUIRE(
            bool(request_id) and request_id not in identifiers["provider"],
            "Repeated provider request",
        )
        identifiers["provider"].add(request_id)
    raw_path = call / "response.txt"
    content = raw_path.read_bytes() if raw_path.is_file() else None
    REQUIRE(
        (None if content is None else transport.sha(content)) == seal["raw_sha256"],
        "Response does not match its sealed hash",
    )
    if seal["state"] == "completed":
        REQUIRE(
            receipt["http_status"] == 200
            and receipt["physical_attempts"] == 1
            and receipt["returned_model"] == transport.MODEL
            and bool(request_id)
            and content is not None,
            "Successful terminal receipt lacks matching provider evidence",
        )
        raw = content.decode("utf-8")
        assessment = pair.evaluate(engine, target, raw)
        alignment = row_tallies(engine, target, raw, assessment)
    else:
        REQUIRE(seal["state"] == "failed", "Unexpected sealed transport state")
        assessment = {"status": "transport_unconfirmed"}
        alignment = {}
    result = prefix | {
        "assessment": assessment,
        "http_ms": receipt.get("http_ms"),
        "usage": receipt.get("usage"),
    }
    saved = read_optional(seat / "result.json")
    REQUIRE(saved is None or saved == result, "Recorded assessment differs from replay")
    return {
        "status": assessment["status"],
        "state": seal["state"],
        "parsed": assessment.get("parsed", False),
        "receipt": receipt,
        "row": result,
        "runner_result_present": saved is not None,
        "row_alignment": alignment,
    }


def segment(engine, root, plan, targets, identities, *, summary_pin=None):
    """Read a sealed terminal prefix or a snapshot of the still-unsealed suffix."""
    scheduled = queue(targets)
    REQUIRE(
        len(scheduled) == plan["max_initial_intents"], "Different segment denominator"
    )
    always_expected = {
        f"{target['index']:02d}/{variant}" for target, variant in scheduled
    }
    seen_dirs = {
        p.relative_to(root / "seats").as_posix()
        for p in (root / "seats").glob("*/*")
        if p.is_dir()
    }
    REQUIRE(seen_dirs <= always_expected, "Unregistered segment seat exists")
    summary = read_optional(root / "summary.json", summary_pin)
    rows, observations = [], {}
    has_gap = False
    for target, variant in scheduled:
        index = target["index"]
        seat = root / "seats" / f"{index:02d}" / variant
        if summary is None and has_gap:
            observation = {
                "status": "unaccounted",
                "row": None,
                "receipt": None,
                "row_alignment": {},
            }
        else:
            observation = sealed_observation(engine, seat, target, variant, identities)
        observations[index, variant] = observation
        row = observation["row"]
        if row is None:
            has_gap = True
        else:
            REQUIRE(not has_gap, "Sealed seats differ from a scheduled prefix")
            rows.append(row)
    if summary is not None:
        REQUIRE(
            summary["assigned"] == len(scheduled)
            and summary["accounted"] == len(rows)
            and summary["rows"] == rows
            and all(
                obs["runner_result_present"]
                for obs in observations.values()
                if obs["row"] is not None
            ),
            "Run summary does not match its re-evaluated rows",
        )
        stop = summary["stop"]
        if stop is None:
            REQUIRE(
                len(rows) == len(scheduled), "Unreported incomplete terminal segment"
            )
        else:
            target, variant = scheduled[len(rows) - 1]
            final = observations[target["index"], variant]
            REQUIRE(
                rows
                and final["state"] == "failed"
                and stop
                == {
                    "http_status": final["receipt"].get("http_status"),
                    "reason": final["receipt"].get("error_class"),
                },
                "Segment stop differs from the final failed receipt",
            )
    return observations, {
        "assigned": len(scheduled),
        "verified_terminal_receipts": len(rows),
        "state": "summary_verified" if summary is not None else "unsealed_snapshot",
        "stop_http_status": (summary["stop"] or {}).get("http_status")
        if summary
        else None,
    }


def stats(values, *, signed=False):
    included = [
        v
        for v in values
        if type(v) in (int, float) and isfinite(v) and (signed or v >= 0)
    ]
    return {
        "known": len(included),
        "sum": round(sum(included), 3),
        "median": median(included) if included else None,
    }


def aggregate(rows):
    receipts = [row["receipt"] for row in rows if row["receipt"] is not None]
    calls = [row["receipt"] for row in rows if row.get("state") == "completed"]
    alignment = Counter()
    for row in rows:
        alignment.update(row["row_alignment"])
    token_totals = {}
    for name in TOKEN_KEYS:
        vals = [(r.get("usage") or {}).get(name) for r in receipts]
        measured = [x for x in vals if type(x) is int and x >= 0]
        token_totals[name] = {"known": len(measured), "sum": sum(measured)}
    return {
        "assigned": len(rows),
        "intent_records": sum(row["status"] != "unaccounted" for row in rows),
        "terminal_receipts": len(receipts),
        "official_responses": len(calls),
        "http_responses": sum(r.get("http_status") is not None for r in receipts),
        "runner_results": sum(row.get("runner_result_present", False) for row in rows),
        "physical_attempts": stats([r.get("physical_attempts") for r in receipts]),
        "http_ms_terminal_receipts": stats([r.get("http_ms") for r in receipts]),
        "http_ms_official_responses": stats([r.get("http_ms") for r in calls]),
        "tokens": token_totals,
        "status": dict(Counter(row["status"] for row in rows)),
        "parsed_responses": sum(row.get("parsed", False) for row in rows),
        "native_contract_pass": sum(
            (row["row"] or {}).get("assessment", {}).get("contract", {}).get("status")
            == "pass"
            for row in rows
        ),
        "first_reference_pass": sum(
            (row["row"] or {}).get("assessment", {}).get("exit", {}).get("before") == []
            for row in rows
        ),
        "responses_with_row": sum(bool(row["row_alignment"]) for row in rows),
        "row_nodes": sum(alignment.values()),
        "row_invalid": alignment["invalid_enum"] + alignment["invalid_styles"],
        "row_alignment": dict(alignment),
    }


def disposition(status):
    return (
        "accepted"
        if status == "accepted"
        else "missing"
        if status in UNKNOWN
        else "not_accepted"
    )


def report(
    engine,
    archive,
    baseline,
    root,
    *,
    plan_pin,
    initial_pin,
    suffix_pin=None,
    observe_pair=None,
):
    plan, targets = pair.register(engine, archive, baseline)
    raw_plan = (root / "plan.json").read_bytes()
    REQUIRE(
        transport.sha(raw_plan) == plan_pin and raw_plan == transport.wire(plan),
        "Registered plan differs from reconstructed prompts and implementation",
    )
    identities = defaultdict(set)
    initial, first = segment(
        engine, root, plan, targets, identities, summary_pin=initial_pin
    )
    # The suffix validates the 401 receipt and removes only the attempted variant.
    pending = continuation.suffix(root, plan, targets, initial_pin)
    suffix_root = root / "unstarted_official"
    suffix_plan = {
        "purpose": plan["purpose"],
        "original_plan_sha256": plan_pin,
        "original_summary_sha256": initial_pin,
        "provider": plan["provider"],
        "max_initial_intents": len(queue(pending)),
        "queue": [[t["index"], v] for t, v in queue(pending)],
    }
    REQUIRE(
        (suffix_root / "plan.json").read_bytes() == transport.wire(suffix_plan),
        "Registered continuation differs",
    )
    following, remainder = segment(
        engine, suffix_root, suffix_plan, pending, identities, summary_pin=suffix_pin
    )
    REQUIRE(
        all(initial[key]["status"] == "unaccounted" for key in following),
        "Continuation reuses an attempted seat",
    )
    rows = initial | following
    by_arm, by_kind, matched, detailed = (
        defaultdict(list),
        defaultdict(list),
        defaultdict(Counter),
        defaultdict(Counter),
    )
    resources = defaultdict(lambda: defaultdict(list))
    for target in targets:
        arm, kind, index = (target[key] for key in ("arm", "kind", "index"))
        values = [rows[index, variant] for variant in pair.VARIANTS]
        if observe_pair is not None:
            observe_pair(target, values)
        for variant, value in zip(pair.VARIANTS, values, strict=True):
            by_arm[arm, variant].append(value)
            by_kind[kind, arm, variant].append(value)
        match = "/".join(disposition(value["status"]) for value in values)
        detail = "/".join(value["status"] for value in values)
        for group in (arm, kind, kind + "/" + arm, "all"):
            matched[group][match] += 1
            detailed[group][detail] += 1
            if all(row.get("state") == "completed" for row in values):
                control, native = (row["receipt"] for row in values)
                for name, left, right in (
                    ("http_ms", control.get("http_ms"), native.get("http_ms")),
                    (
                        "total_tokens",
                        (control.get("usage") or {}).get("total_tokens"),
                        (native.get("usage") or {}).get("total_tokens"),
                    ),
                ):
                    if all(
                        type(v) in (int, float) and isfinite(v) and v >= 0
                        for v in (left, right)
                    ):
                        resources[group][name].append(right - left)
    return {
        "scope": "Previously exposed DEV10 L1 one-shot and L2 emission only. L2 uses identical frozen upstream context. Both prompt variants use the same native assessment. The initial 401 remains in its assigned cell.",
        "limits": "Missing includes unconfirmed transport and evidence-limited assessment. An unsealed snapshot only describes the observed prefix. Native enum validity, common-exit acceptance, real-device appearance and paper endpoints are different measurements.",
        "registered_plan_sha256": plan_pin,
        "segments": {"initial": first, "unstarted_official": remainder},
        "matched_targets": len(targets),
        "L2_unreached_theme_stops": plan["L2_unreached_theme_stops"],
        "totals": aggregate(list(rows.values())),
        "by_arm_and_variant": {
            "/".join(k): aggregate(v) for k, v in sorted(by_arm.items())
        },
        "by_provenance_arm_and_variant": {
            "/".join(k): aggregate(v) for k, v in sorted(by_kind.items())
        },
        "pair_dispositions_control_then_native": matched,
        "pair_statuses_control_then_native": detailed,
        "paired_resources_native_minus_control": {
            group: {name: stats(vals, signed=True) for name, vals in values.items()}
            for group, values in resources.items()
        },
        "replay_model_requests": 0,
        "replay_device_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "baseline", "run"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--plan-sha", required=True)
    parser.add_argument("--initial-summary-sha", required=True)
    parser.add_argument("--suffix-summary-sha")
    args = parser.parse_args()
    payload = report(
        load_engine(native_alignment=True),
        args.archive.resolve(strict=True),
        args.baseline.resolve(strict=True),
        args.run.resolve(strict=True),
        plan_pin=args.plan_sha,
        initial_pin=args.initial_summary_sha,
        suffix_pin=args.suffix_summary_sha,
    )
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
