"""Score the frozen T06 four-arm roster from its private execution receipts."""

from hashlib import sha256

from . import four_layout_development as development
from .dev92_catalog_summary import physical_calls, timing
from .t06_preflight import COUNT

SUBJECT = ("task_id", "family_id", "size", "input_sha256")
PROJECTED = (
    "plan_sha256",
    "content_sha256",
    "selected_source_sha256",
    "plan_audit_sha256",
)
COMMON = (*SUBJECT, *PROJECTED, "renderer_sha256")
VERDICTS = {
    "accepted": "pass",
    "rejected": "fail",
    "geometry_unknown": "unknown",
    "transport_unknown": "unknown",
    "upstream_unavailable": "unknown",
    "not_executed": "unknown",
}
PHASE = {"L5": "structure", "L5b": "pick", "L5c": "pick", "L6": None}
UNRESOLVED = {"transport_unknown", "sealed_transport_unknown"}


def validate_event(event, task, arm):
    if (
        event["phase"] != PHASE[arm]
        or PHASE[arm] is None
        or event.get("seat", f"{task}/{arm}") != f"{task}/{arm}"
        or not all(
            development.sha(event[key])
            for key in ("payload_sha256", "messages_sha256", "receipt_sha256")
        )
    ):
        raise ValueError("Layout event has an invalid phase, seat or digest")
    if event["origin"] in UNRESOLVED:
        request, raw = event.get("request_id"), event.get("raw_sha256")
        if request is not None and (
            not isinstance(request, str) or not request.strip()
        ):
            raise ValueError("Invalid provider identifier on an incomplete request")
        if raw is not None and not development.sha(raw):
            raise ValueError("Invalid partial response fingerprint")
        attempts = event.get("new_physical_attempts")
        if attempts is not None and (
            type(attempts) is not int or attempts not in (0, 1)
        ):
            raise ValueError("Invalid measured transport attempt count")
    elif not development.sha(event["raw_sha256"]):
        raise ValueError("A received layout response requires its original digest")


def observation(case, arm, seat, native):
    task, ready = case["task_id"], case["layout_ready"]
    if seat["arm"] != arm or any(seat[key] != case[key] for key in COMMON):
        raise ValueError("Layout seat changed its arm, subject, projection or renderer")
    status = seat["status"]
    if status not in VERDICTS or VERDICTS[status] != seat["verdict"]:
        raise ValueError("Invalid technical verdict for the archived layout status")
    idle = status in ("upstream_unavailable", "not_executed")
    if (not ready and not idle) or (ready and status == "upstream_unavailable"):
        raise ValueError(
            "The reported layout outcome contradicts the shared Plan readiness"
        )
    events = seat["phase_calls"]
    if not isinstance(events, list) or len(events) > 1:
        raise ValueError("Each layout arm has at most one logical model request")
    if idle and (events or seat["layout_ms"] is not None):
        raise ValueError("An unexecuted layout cannot have measured layout work")
    for event in events:
        validate_event(event, task, arm)
    if (status == "transport_unknown") != any(
        e["origin"] in UNRESOLVED for e in events
    ):
        raise ValueError(
            "A transport-unknown seat requires its unresolved request record"
        )
    if status == "accepted":
        if (
            not isinstance(native, bytes)
            or not native
            or sha256(native).hexdigest() != seat["native_sha256"]
        ):
            raise ValueError(
                "A passing seat requires its own matching native artifact bytes"
            )
        if arm in ("L5", "L5b") and not events:
            raise ValueError("An accepted model-selected layout requires its response")
    elif native is not None or seat["native_sha256"] is not None:
        raise ValueError("A non-passing DEV92 layout has no accepted native artifact")
    tokens = [(event.get("usage") or {}).get("total_tokens") for event in events]
    if any(v is not None and (type(v) is not int or v < 0) for v in tokens):
        raise ValueError("Layout token use must be a nonnegative integer or missing")
    return {
        "task_id": task,
        "arm": arm,
        "input_sha256": case["input_sha256"],
        "plan_sha256": case["plan_sha256"],
        "artifact_sha256": seat["native_sha256"],
        "verdict": seat["verdict"],
        "reason_code": status,
        "layout_ms": seat["layout_ms"],
        "model_calls": None if idle else len(events),
        "total_tokens": None if idle or None in tokens else sum(tokens),
    }


def layout_usage(events):
    """Allow repeated references to one sealed response while counting it once."""
    receipts = {}
    receipt_ids = {}
    pending = {}
    completed = []
    for event in events:
        signature = tuple(
            event.get(key)
            for key in (
                "phase",
                "payload_sha256",
                "messages_sha256",
                "receipt_sha256",
                "raw_sha256",
            )
        )
        key = event.get("request_id")
        resolved = event["origin"] not in UNRESOLVED
        if (
            receipt_ids.setdefault(event["receipt_sha256"], (key, resolved))
            != (key, resolved)
            or key is not None
            and receipts.setdefault(key, signature) != signature
        ):
            raise ValueError("Repeated layout receipt has inconsistent evidence")
        if resolved:
            completed.append(event)
            continue
        evidence = (key, signature, (event.get("usage") or {}).get("total_tokens"))
        original, attempts = pending.setdefault(
            event["payload_sha256"], (evidence, set())
        )
        if original != evidence:
            raise ValueError("Inconsistent records for the same incomplete request")
        attempts.add(event.get("new_physical_attempts"))
    stats = physical_calls(completed)
    new_ids = {e["request_id"] for e in events if e["origin"] == "new"}
    if any(
        e["request_id"] not in new_ids for e in events if e["origin"] == "batch_reuse"
    ):
        raise ValueError("Batch reuse has no matching original layout receipt")
    stats["events_by_origin"]["sealed_transport_unknown"] = sum(
        e["origin"] in UNRESOLVED for e in events
    )
    stats["unresolved_distinct_payloads"] = len(pending)
    missing_usage = sum(evidence[2] is None for evidence, _ in pending.values())
    partial_tokens = sum(evidence[2] or 0 for evidence, _ in pending.values())
    stats["unresolved_tokens_observed_sum"] = (
        partial_tokens if len(pending) > missing_usage else None
    )
    stats["unresolved_token_measurements_missing"] = missing_usage
    stats["unresolved_known_physical_attempts"] = sum(
        1 in attempts for _, attempts in pending.values()
    )
    stats["unresolved_physical_attempt_counts_missing"] = sum(
        1 not in attempts and None in attempts for _, attempts in pending.values()
    )
    stats["new_total_tokens_if_fully_metered"] = (
        None
        if missing_usage or stats["new_receipt_tokens_missing"]
        else stats["new_receipt_tokens_observed_sum"] + partial_tokens
    )
    return stats


def score(roster, cases, *, read_native):
    """Return anonymous counts; read_native(task_id, arm) supplies bytes or None."""
    roster = list(roster)
    if len(roster) != COUNT or set(cases) != {r["task_id"] for r in roster}:
        raise ValueError("T06 requires the complete registered 20-task roster")
    rows, events = [], []
    renderers = set()
    for subject in roster:
        task = subject["task_id"]
        case = cases[task]
        if any(subject[k] != case[k] for k in SUBJECT) or set(case["arms"]) != set(
            development.ARMS
        ):
            raise ValueError(
                "A registered task or one of its four explicit seats is missing"
            )
        if (
            not isinstance(case["family_id"], str)
            or not case["family_id"].strip()
            or type(case["layout_ready"]) is not bool
            or not development.sha(case["renderer_sha256"])
            or any(
                not development.sha(case[k])
                for k in PROJECTED
                if case["layout_ready"] or case[k] is not None
            )
        ):
            raise ValueError("Invalid shared layout input or renderer fingerprint")
        renderers.add(case["renderer_sha256"])
        for arm in development.ARMS:
            seat = case["arms"][arm]
            row = observation(case, arm, seat, read_native(task, arm))
            rows.append(row)
            events.extend(seat["phase_calls"])
    if len(renderers) != 1:
        raise ValueError("The T06 renderer changed between registered subjects")
    summary = development.summarize(roster, rows)
    reference = summary["cohorts"]["all"]["pairs"]["L6_minus_L5"]
    counts = reference["paired_table"]
    net = counts["right_only"] - counts["left_only"]
    return {
        "schema": "t06-four-layout-score-v1",
        "scope": "Fixed-content technical layout only. Per-seat usage counts logical layout requests; batch usage counts distinct layout receipts. Shared Plan work is excluded.",
        "cohorts": summary["cohorts"],
        "layout_timing_ms": {
            arm: timing([seat["layout_ms"] for seat in rows if seat["arm"] == arm])
            for arm in development.ARMS
        },
        "primary": {
            "assigned": COUNT,
            "known_pairs": reference["n_known"],
            "unknown_pairs": reference["n_unknown"],
            "L6_only": counts["right_only"],
            "L5_only": counts["left_only"],
            "observed_net_on_known_pairs": net,
            "net_on_all_assigned": net if not reference["n_unknown"] else None,
            "net_bounds_on_all_assigned": [
                round(x * COUNT) for x in reference["effect_bounds"]
            ],
        },
        "physical_layout_calls": layout_usage(events),
    }
