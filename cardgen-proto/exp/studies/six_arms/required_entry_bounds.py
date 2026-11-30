"""Reconcile subsequent necessary-entry observations with the frozen six-arm endpoint."""

import argparse
import hashlib
import itertools
import json
import re
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms import alarm_tab_evidence
from six_arms.fixed_content_repeats import check
from six_arms.fixed_content_sampling import REQUEST_INDEX_SHA
from six_arms.paired_delivery_bounds import (
    CLOCK_INTENTS,
    EVALUATOR,
    GRIDS,
    POINTS,
    ROSTER,
    frozen_assess,
    interval,
    verified,
)

ARMS = tuple(f"L{i}" for i in range(1, 7))
INVENTORY = "l56_evidence_handoff_20261130"
MANIFEST = "7c83b20e01f4eb1c0cb5bcc8d06916e862b1585ab6c8594f026f12e77a8a43bb"
PROBES = "8eeb2212ac901697017564c589a95dd0fe27424224e097ebb97a68d7762efebb"
ABSENT = "1c61b78a389f650379a0af3cbe853d8ad202ced901945917fb8836565340467d"
RECHECK = "d0990e1bcf9a6ed44d832a43906f898824d1bf53399a9ef478b244443af0cfd6"
MARKS = "654ed5aba14c9800cb5e16f7da49b1e8e722bd8f17c7e637eefd9a9392f628b0"
PREVIOUS_PUBLIC = "81013288f7673b399728db1d93058a19eaa87038fbee7ce6d0192b442d2f29a7"
EXPLICIT_CLOCK_TAPS = "607743ac93ff21216edef2c55f5010ed7632cf228a972d764410ccbbf548faad"
STRICT_TAPS = "union_requested_open_with_physical_tap"


def lines(path, sha):
    return [json.loads(line) for line in verified(path, sha).splitlines()]


def original_grids(batch, tasks):
    assess = frozen_assess()
    expected = set(itertools.product(tasks, ARMS, POINTS))
    states = {}
    sources = {}
    for name, (file, sha) in GRIDS.items():
        rows = lines(batch / "followup_evidence_20261128" / file, sha)
        grid = {(r["task_id"], r["arm"], r["checkpoint"]): r for r in rows}
        check(
            len(rows) == len(grid) and grid.keys() == expected,
            "Incomplete checkpoint coverage",
        )
        states[name] = {key: assess(r)["primary"]["status"] for key, r in grid.items()}
        if name == "original":
            sources = grid
        else:
            for key, r in grid.items():
                check(
                    r["artifact_sha256"] == sources[key]["artifact_sha256"],
                    "Changed clock source",
                )
                if states[name][key] != states["original"][key]:
                    check(
                        states[name][key] == "fail"
                        and r["primary_evidence"]["actual_action_destinations"][
                            "status"
                        ]
                        == "fail",
                        "Clock scenario changed a non-action outcome",
                    )
    explicit = json.loads(
        verified(
            batch / "objective_quality_20261128/clock_query_link.private.json",
            CLOCK_INTENTS,
        )
    )
    states["explicit_clock"] = dict(states["original"])
    for record in explicit:
        if record["scope"] == "explicit_open":
            key = (record["task"], record["arm"], record["phase"])
            base = sources[key]
            check(
                record["artifact"] == base["artifact_sha256"]
                and record["request_sha256"]
                == base["provenance"]["packaged_request_sha256"]
                and states["clock"][key] == "fail",
                "Clock request or source differs",
            )
            states["explicit_clock"][key] = "fail"
    return sources, states


def host_observation(receipt, item):
    polls = receipt.get("observations") or receipt.get("polls")
    check(
        receipt.get("tap_return") in ("No Error", True) and len(polls) == 4,
        "Missing physical tap",
    )
    check(
        all(
            p.get("role") == "host"
            or p.get("foreground") == "host"
            or (p.get("is_host") is True and p.get("is_clock") is False)
            for p in polls
        ),
        "Foreground target differed",
    )
    check(
        receipt["sha256"] == item["source_sha256"] == receipt["input_return_sha256"]
        and receipt["screenshot_sha256"] == item["archive_image_sha256"]
        and receipt["target_id"] == item["target_id"]
        and receipt["request_sha256"] == item["request_sha256"],
        "Tap evidence refers to a different card, button, or request",
    )


def receipt_path(raw, batch, historical):
    parts = raw.replace("\\", "/").split("/")
    if batch.name in parts:
        return batch.joinpath(*parts[parts.index(batch.name) + 1 :])
    anchor = "formal_clock_dispatch_20261128"
    check(anchor in parts, "Unrecognized historical receipt root")
    return (
        historical.joinpath(*parts[parts.index(anchor) + 1 :])
        if historical
        else Path(raw)
    )


def verified_clock_taps(batch, historical):
    """Verify the original requests, physical receipts and both checkpoint identities."""
    explicit = {
        (r["task"], r["arm"], r["phase"]): r
        for r in json.loads(
            verified(
                batch / "objective_quality_20261128/clock_query_link.private.json",
                CLOCK_INTENTS,
            )
        )
        if r["scope"] == "explicit_open"
    }
    raw_requests = {
        r["task_id"]: r
        for r in lines(
            batch.parent
            / "paper_source219_verification_20261126/requests.private.jsonl",
            REQUEST_INDEX_SHA,
        )
    }
    filename, grid_hash = GRIDS["clock"]
    hashes, seats = {}, set()
    for row in lines(batch / "followup_evidence_20261128" / filename, grid_hash):
        task, arm, phase = row["task_id"], row["arm"], row["checkpoint"]
        record = explicit.pop((task, arm, phase), None)
        if record is None:
            continue
        raw = raw_requests[task]
        request = json.loads(
            verified(Path(raw["source_local_path"]), raw["source_file_sha256"])
        )
        query = request["utterance"]["original"] or request["userQuery"]
        proof = row["primary_evidence"]["actual_action_destinations"]
        path = receipt_path(proof["evidence_ref"], batch, historical)
        body = path.read_bytes()
        hashes[path.parent.name] = hashlib.sha256(body).hexdigest()
        tap = json.loads(body)
        native = verified(path.parent / "received-input.jsonl", row["artifact_sha256"])
        controls = [
            c
            for line in native.splitlines()
            for c in json.loads(line).get("updateComponents", {}).get("components", [])
            if c["id"] == tap["target_id"]
        ]
        prov = row["provenance"]
        img = prov["capture"]["screenshot_sha256"]
        verified(path.parent / "card.png", img)
        check(
            raw["source_file_sha256"] == prov["raw_request_sha256"]
            and record["matched_phrase"] in query
            and hashlib.sha256(query.encode()).hexdigest() == record["query_sha256"]
            and record["request_sha256"] == prov["packaged_request_sha256"]
            and proof["source_kind"] == "native_action_trace"
            and proof["status"] == "fail"
            and tap["task"] == task
            and tap["arm"] == arm
            and {"raw_first": "first_native", "after_common_repair": "final_native"}[
                phase
            ]
            in tap["phases"]
            and tap["before"]["is_host"]
            and tap["destination_observed"] is False
            and len(controls) == 1
            and controls[0].get("onClick") == [tap["payload"]],
            "An older physical opening observation does not match its request, target or stage",
        )
        host_observation(
            tap,
            {
                "source_sha256": row["artifact_sha256"],
                "archive_image_sha256": img,
                "request_sha256": record["request_sha256"],
                "target_id": controls[0]["id"],
            },
        )
        seats.add((task, arm))
    check(
        not explicit
        and hashlib.sha256(
            json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        == EXPLICIT_CLOCK_TAPS,
        "Older explicit clock tap receipt set differs",
    )
    return seats


def previous_required_entries(batch, sources, explicit_clock):
    """Restore the pre-handoff explicit sensitivity from its original technical receipts."""
    public = json.loads(verified(alarm_tab_evidence.TABLE, PREVIOUS_PUBLIC))
    check(
        alarm_tab_evidence.audit(batch) == public, "Prior action receipt replay differs"
    )
    states = dict(explicit_clock)
    index = json.loads(
        verified(
            batch / "failure_casebook_t16_20261128/private_index.json",
            alarm_tab_evidence.BATTERY,
        )
    )["missing_action"]["seats"]
    check(len(index) == len({r["arm"] for r in index}) == 6, "Battery case arms differ")
    for r in index:
        for phase in POINTS:
            key = r["task"], r["arm"], phase
            if not r.get("source"):
                check(states[key] == "fail", "Battery seat lacks a recorded failure")
                continue
            base = sources[key]
            for member in ("source", "received", "image"):
                verified(batch / r[member]["ref"], r[member]["sha256"])
            check(
                states[key] == "unknown"
                and base["artifact_sha256"]
                == r["source"]["sha256"]
                == r["received"]["sha256"]
                and base["provenance"]["capture"]["screenshot_sha256"]
                == r["image"]["sha256"]
                and base["provenance"]["raw_request_sha256"]
                == r["original_request_sha256"],
                "Prior required battery entry was not bound to this checkpoint",
            )
            states[key] = "fail"
    queue = json.loads(
        verified(
            batch / alarm_tab_evidence.DIR / "queue.private.json",
            alarm_tab_evidence.QUEUE,
        )
    )["cases"]
    for r in queue:
        for phase in POINTS:
            key = r["task"], r["arm"], phase
            base = sources[key]
            check(
                states[key] == "unknown"
                and base["artifact_sha256"] == r["sha256"]
                and base["provenance"]["packaged_request_sha256"] == r["request_sha256"]
                and base["provenance"]["capture"]["screenshot_sha256"]
                == r["archive_png"],
                "Prior alarm tab study was not bound to this checkpoint",
            )
            states[key] = "fail"
    return (
        states,
        public["posthoc_explicit_action_sensitivity"],
        {(r["task"], r["arm"]) for r in queue},
    )


def evidenced_entries(batch, sources, historical=None):
    manifest = json.loads(
        verified(batch / "queue/package/manifest.private.json", MANIFEST)
    )
    cases = {r["id"]: r for r in manifest["cases"]}
    originals = {
        r["task_id"]: r
        for r in lines(
            batch.parent
            / "paper_source219_verification_20261126/requests.private.jsonl",
            REQUEST_INDEX_SHA,
        )
    }
    root = batch / INVENTORY
    buttons = json.loads(
        verified(root / "actions/verified_actions.private.json", PROBES)
    )
    absent = json.loads(
        verified(root / "coordination/明确入口缺失.private.json", ABSENT)
    )
    repeat = root / "actions/clock_setup_entry_diagnostic/repeat"
    recheck = json.loads(verified(repeat / "observation.private.json", RECHECK))
    marks = json.loads(verified(repeat / "host_markers.private.json", MARKS))
    check(marks["tap_receipt_sha256"] == RECHECK, "Unbound repeat log")
    categories = {}
    physical_buttons = set()

    def bind(task, arm, source_hash, image_hash):
        base = sources[task, arm, "after_common_repair"]
        first = sources[task, arm, "raw_first"]
        m = cases[task]
        for row in [base, first]:
            prov = row["provenance"]
            check(
                row["artifact_sha256"] == source_hash
                and prov["capture"]["screenshot_sha256"] == image_hash
                and prov["packaged_request_sha256"] == m["request_sha256"]
                and prov["raw_request_sha256"] == m["original_sha256"],
                "Cross-phase card mismatch",
            )
        verified(batch / base["provenance"]["capture"]["screenshot_ref"], image_hash)
        native = verified(batch / base["provenance"]["artifact_ref"], source_hash)
        request = json.loads(
            verified(
                batch / "queue/package/requests" / (m["file_id"] + ".json"),
                m["request_sha256"],
            )
        )
        indexed = originals[task]
        original = json.loads(
            verified(Path(indexed["source_local_path"]), m["original_sha256"])
        )
        check(
            indexed["source_file_sha256"]
            == m["original_sha256"]
            == request["_custody_original_envelope_sha256"]
            and original["utterance"]["original"] == request["originalQuery"]
            and original["userQuery"]
            == original["content"]["userQuery"]
            == request["userQuery"]
            and original["candidateEventCandidates"]
            == original["content"]["candidateEventCandidates"]
            == request["candidateEventCandidates"],
            "Source request and frozen package disagree on user intent or available actions",
        )
        return request, [
            c
            for line in native.splitlines()
            for c in json.loads(line).get("updateComponents", {}).get("components", [])
        ]

    for row in buttons:
        scope = row["request_scope"]
        if scope not in {"explicit_open", "stronger_task_than_open"}:
            continue
        arm, task = row["arm"], row["task"]
        base = cases[task]
        request, components = bind(
            task, arm, row["source_sha256"], row["archive_image_sha256"]
        )
        check(
            base["original_source_case"] == row["case"]
            and base["request_sha256"] == row["request_sha256"],
            "Action scope and original request differ",
        )
        query = request["originalQuery"] or request["userQuery"]
        kind = row["payload"]["args"]["intentName"]
        text_checks = {
            ("explicit_open", "Clock"): r"打开闹钟(应用|首页)",
            ("explicit_open", "Music"): r"(打开歌单|歌单.{0,12}入口)",
            ("stronger_task_than_open", "Clock"): r"设置.{0,4}闹钟",
            ("stronger_task_than_open", "Music"): r"播放.{0,9}音乐",
        }
        check(
            re.search(text_checks[scope, kind], query) is not None,
            "Recorded intent lacks its source words",
        )
        control = [c for c in components if c["id"] == row["target_id"]]
        check(
            len(control) == 1 and control[0].get("onClick") == [row["payload"]],
            "Different native action",
        )
        path = receipt_path(row["receipt"], batch, historical)
        receipt = json.loads(verified(path, row["receipt_sha256"]))
        host_observation(receipt, row)
        verified(path.parent / "received-input.jsonl", row["source_sha256"])
        verified(path.parent / "card.png", row["archive_image_sha256"])
        signature = (task, arm, row["target_id"])
        check(signature not in physical_buttons, "Duplicate button")
        physical_buttons.add(signature)
        if scope == "stronger_task_than_open":
            if row.get("host_target_onclick") and row.get("host_unregistered_dispatch"):
                check(
                    {"target_onclick", "unregistered_handler"}
                    <= {m["tag"] for m in receipt["host_markers"]},
                    "Required handler failure was not observed",
                )
            else:
                host_observation(recheck, row)
                check(
                    any(
                        "componentId=" + row["target_id"] + "," in line
                        for line in marks["raw_host_lines"]
                    )
                    and any(
                        "not registered: " + row["payload"]["call"] in line
                        for line in marks["raw_host_lines"]
                    ),
                    "No evidence that the stronger-task entry was rejected",
                )
        previous = categories.setdefault((task, arm), scope)
        check(previous == scope, "Overlapping request scopes")

    for row in absent:
        task, arm = row["task"], row["arm"]
        request, components = bind(
            task, arm, row["artifact_sha256"], row["screenshot_sha256"]
        )
        check(
            cases[task]["original_source_case"] == row["case"]
            and row["quote"]
            and row["quote"] in (request["originalQuery"] or request["userQuery"]),
            "Missing requested entry evidence",
        )
        check(
            not request["candidateEventCandidates"]
            and row["declared_callbacks"] == row["physical_taps"] == 0
            and {c["component"] for c in components}
            <= {"Text", "Row", "Column", "Stack", "Flex", "Blank", "Divider", "Image"}
            and not any(
                k.startswith("on")
                or k
                in {"action", "actions", "event", "handler", "call", "gesture", "url"}
                for c in components
                for k in walk_keys(c)
            ),
            "Found a possible emitted entry",
        )
        proof = batch / row["receipt_ref"]
        capture = json.loads(verified(proof, row["receipt_sha256"]))
        check(
            capture["input_return_sha256"] == row["artifact_sha256"]
            and capture["screenshot_sha256"] == row["screenshot_sha256"],
            "Absent entry capture mismatch",
        )
        verified(proof.parent / "native-layout.json", row["native_tree_sha256"])
        check((task, arm) not in categories, "Absent and observed entry overlap")
        categories[task, arm] = "required_entry_absent"
    check(
        len(categories) == 17 and len({t for t, _ in categories}) == 12,
        "Frozen handoff count changed",
    )
    return categories, len(physical_buttons)


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key.lower()
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


def counts(states, tasks, phase):
    totals, contrasts = {}, {}
    for arm in ARMS:
        c = Counter(states[t, arm, phase] for t in tasks)
        totals[arm] = {
            "confirmed_pass": c["pass"],
            "confirmed_fail": c["fail"],
            "unknown": c["unknown"],
            "possible_pass_counts": [c["pass"], c["pass"] + c["unknown"]],
        }
    for other in ("L4", "L6"):
        values = [
            interval(states[t, "L5", phase], states[t, other, phase]) for t in tasks
        ]
        bounds = [sum(lo for lo, _ in values), sum(hi for _, hi in values)]
        contrasts["L5_minus_" + other] = {
            "possible_paired_count_difference": bounds,
            "possible_percentage_points": [
                round(n * 100 / len(tasks), 3) for n in bounds
            ],
        }
    return {"assigned_per_arm": len(tasks), "arms": totals, "paired_bounds": contrasts}


def build(batch, historical=None):
    roster = lines(batch / "analysis/roster.jsonl", ROSTER)
    tasks = {r["task_id"] for r in roster}
    cores = {r["task_id"] for r in roster if r["included_in_217_sensitivity"]}
    check((len(roster), len(tasks), len(cores)) == (219, 219, 217), "Cohort mismatch")
    sources, states = original_grids(batch, tasks)
    states["previous_required"], previous_report, previous_alarm = (
        previous_required_entries(batch, sources, states["explicit_clock"])
    )
    categories, n_buttons = evidenced_entries(batch, sources, historical)
    previous_clock = verified_clock_taps(batch, historical)
    current_direct = {
        key for key, value in categories.items() if value == "explicit_open"
    }
    old_taps = previous_clock | previous_alarm
    direct = old_taps | current_direct
    check(previous_clock.isdisjoint(previous_alarm), "Earlier clock cohorts overlap")
    old_strict = dict(states["original"])
    for task, arm in old_taps:
        for phase in POINTS:
            check(
                old_strict[task, arm, phase] == "unknown",
                "Doubled an already known result",
            )
            old_strict[task, arm, phase] = "fail"
    states["previous_physical_opens"] = old_strict
    by_case = {
        label: Counter(arm for (_, arm), value in categories.items() if value == label)
        for label in sorted(set(categories.values()))
    }
    scenarios = {
        "frozen": ("original", set()),
        "old_all_clock": ("clock", set()),
        "old_explicit_clock": ("explicit_clock", set()),
        "old_documented_required_entries": ("previous_required", set()),
        STRICT_TAPS: ("previous_physical_opens", {"explicit_open"}),
        "new_direct_open_and_absence": (
            "original",
            {"explicit_open", "required_entry_absent"},
        ),
        "new_all_documented_required_entries": ("original", set(by_case)),
        "union_old_explicit_clock_and_new_entries": ("explicit_clock", set(by_case)),
        "union_old_all_clock_and_new_entries": ("clock", set(by_case)),
        "union_all_prior_required_and_new_direct_or_absent": (
            "previous_required",
            {"explicit_open", "required_entry_absent"},
        ),
        "union_all_prior_required_and_all_new_entries": (
            "previous_required",
            set(by_case),
        ),
    }
    result = {}
    for name, (baseline, scopes) in scenarios.items():
        sta = dict(states[baseline])
        overlap = {}
        for phase in POINTS:
            c = Counter()
            for (task, arm), value in categories.items():
                if value in scopes:
                    k = (task, arm, phase)
                    c[sta[k]] += 1
                    check(
                        sta[k] != "pass",
                        "New evidence contradicts an adjudicated full pass",
                    )
                    sta[k] = "fail"
            overlap[phase] = {
                "already_failed": c["fail"],
                "previously_unknown": c["unknown"],
            }
        result[name] = {
            "overlap_with_scenario_baseline": overlap,
            "cohorts": {
                size: {phase: counts(sta, subset, phase) for phase in POINTS}
                for size, subset in [("219", tasks), ("217", cores)]
            },
        }
    prior_entries = {
        (t, a)
        for t in tasks
        for a in ARMS
        if states["original"][t, a, POINTS[0]] == "unknown"
        and states["previous_required"][t, a, POINTS[0]] == "fail"
    }
    result[STRICT_TAPS]["evidence_scope"] = {
        "rule": "Original request explicitly asks to open the target, with an observed physical tap on the same native artifact and an archived first frame. The target did not become foreground in four samples on the experimental host.",
        "distinct_tasks": len({t for t, _ in direct}),
        "distinct_seats_per_checkpoint": len(direct),
        "earlier_clock_tap_receipts_sha256": EXPLICIT_CLOCK_TAPS,
        "exclusive_sources_per_checkpoint": {
            "earlier_clock_only": len(previous_clock - current_direct),
            "earlier_alarm_tab_only": len(previous_alarm - current_direct),
            "earlier_clock_and_current_direct": len(previous_clock & current_direct),
            "earlier_alarm_tab_and_current_direct": len(
                previous_alarm & current_direct
            ),
            "current_direct_only": len(current_direct - old_taps),
        },
        "overlap_with_old_documented_required_entries": {
            "shared": len(direct & prior_entries),
            "old_only_outside_battery_entries_without_taps": len(
                prior_entries - direct
            ),
            "strict_only_observed_opens": len(direct - prior_entries),
        },
    }
    for label, prior in previous_report.items():
        size, phase = label.split("/")
        replay = result["old_documented_required_entries"]["cohorts"][size][phase]
        for metric, published in (
            ("confirmed_fail", "known_fail"),
            ("confirmed_pass", "known_pass"),
            ("unknown", "unknown"),
        ):
            check(
                sum(x[metric] for x in replay["arms"].values()) == prior[published],
                "Prior cohort count differs",
            )
        for arm in ("L4", "L6"):
            check(
                replay["paired_bounds"]["L5_minus_" + arm][
                    "possible_paired_count_difference"
                ]
                == prior["paired_net_bounds"]["L5-" + arm],
                "Prior paired bound differs",
            )
    units = {
        "frozen_evaluator": EVALUATOR,
        "prior_required_published_report": PREVIOUS_PUBLIC,
        "prior_required_battery_index": alarm_tab_evidence.BATTERY,
        "prior_alarm_queue": alarm_tab_evidence.QUEUE,
        "prior_alarm_physical_evidence": alarm_tab_evidence.DOSSIER,
        "roster": ROSTER,
        "packaged_input_manifest": MANIFEST,
        "raw_request_index": REQUEST_INDEX_SHA,
        "button_receipts": PROBES,
        "missing_entry_receipts": ABSENT,
        "repeat_tap": RECHECK,
        "repeat_log": MARKS,
        "old_clock_intents": CLOCK_INTENTS,
        **{name: sha for name, (_, sha) in GRIDS.items()},
    }
    return {
        "scope": "Post-hoc sensitivity on this native host; frozen primary outcomes and original review remain separate.",
        "units": "Bounds are possible counts under missingness, not confidence intervals. Identical first/final artifacts reuse the same tap once.",
        "evidence_scope": "Direct opens were requested. Stronger tasks only established a failed prerequisite entry in the host; playback/reminder creation were not exercised. Absent entries were verified from requests with no registered action candidates and static-only artifacts.",
        "reconciliation": "Old all-clock includes unrequested actions. Its union is a method sensitivity, not a required-business-only rate. Only L5 and L6 supplied new evidence.",
        "new_evidence": {
            "case_count": len({t for t, _ in categories}),
            "seats_per_checkpoint": len(categories),
            "distinct_observed_buttons_excluding_repeat": n_buttons,
            "by_scope_and_arm": by_case,
        },
        "source_manifest_sha256": hashlib.sha256(
            json.dumps(units, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "scenarios": result,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("custodian_batch", type=Path)
    parser.add_argument(
        "--historical-clock-root",
        type=Path,
        help="Relocated historical clock evidence directory",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            build(args.custodian_batch, args.historical_clock_root),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )
