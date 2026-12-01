"""Paired, anonymous technical results for the development catalog expansion."""

from collections import Counter
from math import ceil, isfinite
from statistics import median

from six_arms import four_layout_development as development

SELECTORS = ("L5b", "L5c")
ORIGINS = ("new", "historical", "batch_reuse", "sealed_transport_unknown")


def timing(values):
    observed = sorted(value for value in values if value is not None)
    return {
        "observed": len(observed),
        "missing": len(values) - len(observed),
        "median": median(observed) if observed else None,
        "p95_nearest_rank": observed[ceil(len(observed) * 0.95) - 1]
        if observed
        else None,
    }


def selector_time_difference(tasks, index, *, both_pass):
    differences = []
    for task in tasks:
        left, right = (index[task, arm] for arm in SELECTORS)
        if both_pass and not (left["verdict"] == right["verdict"] == "pass"):
            continue
        left_ms, right_ms = left.get("layout_ms"), right.get("layout_ms")
        differences.append(
            right_ms - left_ms if left_ms is not None and right_ms is not None else None
        )
    return timing(differences)


def transitions(keys, before, after):
    counts = Counter()
    identical = 0
    for key in keys:
        old, new = before[key], after[key]
        counts[old["verdict"], new["verdict"]] += 1
        if old["verdict"] == new["verdict"] == "pass":
            identical += old["artifact_sha256"] == new["artifact_sha256"]
    return {
        "seats": len(keys),
        "old_to_new": {
            left: {right: counts[left, right] for right in development.DECISIONS}
            for left in development.DECISIONS
        },
        "both_pass_identical_artifact": identical,
        "both_pass_changed_artifact": counts["pass", "pass"] - identical,
    }


def physical_calls(events):
    by_origin = {origin: set() for origin in ORIGINS}
    event_counts = Counter()
    unresolved = set()
    receipts = {}
    for call in events:
        origin, payload = call["origin"], call["payload_sha256"]
        request_id = call.get("request_id")
        if origin not in by_origin or not development.sha(payload):
            raise ValueError("Invalid selector call origin or payload digest")
        event_counts[origin] += 1
        if origin == "sealed_transport_unknown":
            if request_id is not None:
                raise ValueError(
                    "An unresolved transmission cannot establish a receipt"
                )
            unresolved.add(payload)
            continue
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("A resolved selector event requires a request ID")
        by_origin[origin].add(request_id)
        usage = call.get("usage")
        tokens = usage.get("total_tokens") if usage is not None else None
        elapsed = call.get("http_ms")
        if tokens is not None and (type(tokens) is not int or tokens < 0):
            raise ValueError("Invalid selector token count")
        if elapsed is not None and (
            type(elapsed) not in (int, float) or not isfinite(elapsed) or elapsed < 0
        ):
            raise ValueError("Invalid selector HTTP time")
        record = receipts.setdefault(request_id, {"payload": payload})
        if record["payload"] != payload:
            raise ValueError(
                "One selector response was attributed to different payloads"
            )
        for label, value in (("tokens", tokens), ("http_ms", elapsed)):
            if value is not None and record.setdefault(label, value) != value:
                raise ValueError(
                    "Inconsistent accounting for the same selector receipt"
                )
    fresh = [receipts[key] for key in by_origin["new"]]
    known_tokens = [r["tokens"] for r in fresh if "tokens" in r]
    return {
        "events_by_origin": {key: event_counts[key] for key in ORIGINS},
        "distinct_receipts_by_origin_overlapping": {
            key: len(by_origin[key])
            for key in ORIGINS
            if key != "sealed_transport_unknown"
        },
        "distinct_receipts_all": len(receipts),
        "distinct_new_receipts": len(fresh),
        "distinct_reused_receipts_excluding_new": len(receipts) - len(fresh),
        "unresolved_distinct_payloads": len(unresolved),
        "new_receipt_tokens_observed_sum": sum(known_tokens),
        "new_receipt_tokens_missing": len(fresh) - len(known_tokens),
        "new_receipt_http_ms": timing([r.get("http_ms") for r in fresh]),
    }


def summarize(roster, old, new, picks):
    """Compare complete frozen rosters. Picks cover only updated selector executions.

    Technical passes require native artifacts. Request IDs identify physical responses.
    Layout times are observed per seat and include reused runs' recorded measurements.
    """
    roster = list(roster)
    records = {row["task_id"]: row for row in roster}
    versions = {}
    indexes = {}
    for version, seats in (("old", old), ("new", new)):
        rows = []
        for seat in seats:
            row = {"reason_code": "unspecified", **seat}
            if "total_tokens" not in row and "tokens" in row:
                row["total_tokens"] = row["tokens"]
            rows.append(row)
        if len(rows) != len(roster) * len(development.ARMS):
            raise ValueError(
                "Every version must account explicitly for every assigned seat"
            )
        # The shared development reader checks roster, subjects, native hashes and plans.
        versions[version] = development.summarize(roster, rows)["cohorts"]
        indexes[version] = {(row["task_id"], row["arm"]): row for row in rows}
    before, after = indexes["old"], indexes["new"]
    if any(before[key]["plan_sha256"] != after[key]["plan_sha256"] for key in before):
        raise ValueError("Catalog comparison changed a shared plan")
    cohorts = {}
    for name, baseline in versions["old"].items():
        tasks = [
            task
            for task, row in records.items()
            if name == "all" or name == row["size"]
        ]
        arms, head = {}, {}
        for version, index in indexes.items():
            block = versions[version][name]
            arms[version] = {
                arm: {
                    **block["arms"][arm],
                    "layout_ms": timing(
                        [index[task, arm].get("layout_ms") for task in tasks]
                    ),
                }
                for arm in development.ARMS
            }
            head[version] = {
                **block["pairs"]["L5c_minus_L5b"],
                "paired_layout_ms": selector_time_difference(
                    tasks, index, both_pass=False
                ),
                "both_pass_paired_layout_ms": selector_time_difference(
                    tasks, index, both_pass=True
                ),
            }
        cohorts[name] = {
            "assigned": baseline["assigned"],
            "families": baseline["families"],
            "arms": arms,
            "L5c_minus_L5b": head,
        }
    updated = {arm: {} for arm in SELECTORS}
    events = []
    for pick in picks:
        task, arm = pick["task_id"], pick["arm"]
        if arm not in updated or task not in records or task in updated[arm]:
            raise ValueError("Unmatched or duplicate updated selector seat")
        menu, feasible = pick["menu_count"], pick.get("distinct_feasible_count")
        if type(menu) is not int or menu < 0:
            raise ValueError("Invalid registered menu size")
        if (arm == "L5b" and feasible is not None) or (
            arm == "L5c" and (type(feasible) is not int or not 0 <= feasible <= menu)
        ):
            raise ValueError("Invalid trial-fit count for this selector")
        updated[arm][task] = pick
        events.extend(pick["phase_calls"])
    changed_selectors = {}
    for arm, samples in updated.items():
        changed_selectors[arm] = {
            "changed_seats": transitions(
                [(task, arm) for task in samples], before, after
            ),
            "other_seats": transitions(
                [(task, arm) for task in records if task not in samples], before, after
            ),
            "menu_size_counts": histogram(samples.values(), "menu_count"),
            "distinct_feasible_counts": (
                histogram(samples.values(), "distinct_feasible_count")
                if arm == "L5c"
                else None
            ),
        }
    return {
        "cohorts": cohorts,
        "all_seat_transitions": {
            arm: transitions([(task, arm) for task in records], before, after)
            for arm in development.ARMS
        },
        "changed_selectors": changed_selectors,
        "calls_on_changed_selectors": physical_calls(events),
    }


def histogram(picks, field):
    counts = Counter(p[field] for p in picks)
    return {str(count): seats for count, seats in sorted(counts.items())}
