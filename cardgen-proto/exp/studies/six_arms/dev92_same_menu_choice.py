"""Replay first-feasible versus the archived L5c model choice on identical DEV92 menus."""

import argparse
import json
import socket
from collections import Counter
from ipaddress import ip_address
from pathlib import Path
from statistics import median
from unittest.mock import patch

from . import dev92_catalog_run as catalog
from . import titled_program_catalog
from .dev92_catalog_pixels import audit_new
from .dev92_catalog_report import previous_pixels
from .dev92_visual_pairs import COMMON, SELECTOR, SELECTOR_REG, SELECTOR_TERMINAL
from .dev92_width_replay import PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified

ARM = "L5c"
PIXEL_SUMMARY = "c6a48bc1fbacb4ed7929affa4e96e26873a8d3468b9ad8f05fb9d60513637784"


def check(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def replay_menu(run, options, content, source):
    """Fit in the declared order and keep the first representative of each native hash."""
    representatives, first_bytes, trials = {}, {}, []
    for option in options:
        oid = option["id"]
        try:
            native = run.pilot.native_bytes(
                run.pilot.fit(option["tree"], content, source)
            )
        except ValueError as exc:
            if isinstance(exc, run.trans.EvidenceMismatch):
                raise
            trials.append(
                {
                    "id": oid,
                    "verdict": "unknown"
                    if str(exc).startswith("geometry_unknown")
                    else "fail",
                    "reason": str(exc),
                }
            )
        else:
            digest = run.sha(native)
            if digest not in representatives:
                representatives[digest] = option
                first_bytes[oid] = native
            trials.append(
                {
                    "id": oid,
                    "verdict": "pass",
                    "native_sha256": digest,
                    "representative_id": representatives[digest]["id"],
                }
            )
    return list(representatives.values()), first_bytes, trials


def check_selection(run, roster_entry, directory, archive, selected, content, feasible):
    """Verify the old scorer's model reply against the exact menu it saw."""
    events = roster_entry["phase_calls"]
    if len(feasible) <= 1:
        check(not events, "Archived selector called on an empty or unique menu")
        return None
    (event,) = events
    check(event["phase"] == "pick", "Unexpected phase in archived L5c choice")
    messages = run.messages(
        run.pilot.PICK,
        {
            "content": content,
            "choices": [run.pilot.choice_desc(o) for o in feasible],
        },
    )
    payload = run.calls.layout_body(messages, run.trans)
    key = run.calls.body_key(payload, run.trans)
    check(
        event["payload_sha256"] == key
        and event["messages_sha256"] == run.sha(run.trans.wire(messages)),
        "Archived response was not given this ordered, deduplicated menu",
    )
    run.check_events(directory, archive, events)
    raw = (
        Path(archive[key]["raw"])
        if event["origin"] == "historical"
        else (directory / "requests" / key / "calls/pick/response.txt")
    )
    reply = run.pilot.model._load(
        verified(raw, event["raw_sha256"]).decode("utf-8").strip()
    )
    check(reply == {"id": selected}, "Archived choice differs from the provider reply")
    return event


def summarize(rows, source):
    reports = {}
    for size in ("all", "2x2", "2x4"):
        subset = [r for r in rows if size == "all" or r["size"] == size]
        passes = [
            r for r in subset if r["program_verdict"] == r["archived_verdict"] == "pass"
        ]
        calls = [r["archived_call"] for r in subset if r["archived_call"]]
        unique_calls = {e["request_id"]: e for e in calls}
        case_timing = [e["http_ms"] for e in calls if e["http_ms"] is not None]
        reports[size] = {
            "assigned": len(subset),
            "feasible_menu_by_distinct_count": dict(
                Counter(
                    "upstream_unknown"
                    if r["feasible_count"] is None
                    else "multiple"
                    if r["feasible_count"] > 1
                    else str(r["feasible_count"])
                    for r in subset
                )
            ),
            "program_vs_archived_technical": dict(
                Counter(
                    f"{r['program_verdict']}/{r['archived_verdict']}" for r in subset
                )
            ),
            "both_pass": len(passes),
            "identical_native_bytes": sum(
                r["program_sha256"] == r["archived_sha256"] for r in passes
            ),
            "different_native_bytes": sum(
                r["program_sha256"] != r["archived_sha256"] for r in passes
            ),
            "program_vs_archived_text_ink_reuse": dict(
                Counter(
                    f"{r['program_text_ink']}/{r['archived_text_ink']}" for r in passes
                )
            ),
            "program_vs_archived_text_ink_after_optional_audit": dict(
                Counter(
                    f"{r.get('program_text_audit', r['program_text_ink'])}/{r['archived_text_ink']}"
                    for r in passes
                )
            ),
            "archived_selector_cases_with_reply": len(calls),
            "distinct_archived_selector_replies": len(unique_calls),
            "archived_selector_cases_with_service_time": len(case_timing),
            "median_archived_selector_http_ms_per_case": median(case_timing)
            if case_timing
            else None,
        }
    return {
        "scope": "Post-hoc replay of the full DEV92 cohort with identical frozen content and screened L5c menus. Program selects the first distinct feasible native artifact in registered order. Layout feasibility and browser ink are distinct from perceptual preference or native delivery.",
        "source_sha256": source,
        "new_provider_calls": 0,
        "new_device_runs": 0,
        "text_ink_scope": "Exact size and byte-matched browser evidence, plus optional frozen-browser audit for missing first-candidate artifacts only. Missing entries are not measured. This evidence covers Text nodes only.",
        "timing_scope": "Archived selection-only HTTP times per case, including shared replies once per affected case. No extrapolated end-to-end timing.",
        "by_size": reports,
    }


def inspect(vault):
    base = vault / "layout_4arm_dev92_20261201"
    newest = vault / SELECTOR
    registration = json.loads(
        verified(newest / "registration.private.json", SELECTOR_REG)
    )
    registered_runner = registration["sources"]["runner"]
    verified(newest / "registered_runner.py", registered_runner)
    plan, _, baseline, delta, recovery, old = catalog.prepare(base, registered_runner)
    check(
        plan == registration, "Expanded menu cannot be reproduced from its registration"
    )
    run = old.run
    original_root = run.OUT
    delta_root = base / "posthoc_titled_peers_bc/output"
    latest = json.loads(verified(newest / "completed.private.json", SELECTOR_TERMINAL))
    check(
        latest["registration_sha256"] == SELECTOR_REG,
        "Selector terminal has wrong registration",
    )
    updates = {r["task_id"]: r for r in latest["seats"] if r["arm"] == ARM}
    check(
        set(updates) == {r["task"] for r in plan["changes"]},
        "Incomplete expanded selector seats",
    )
    original_reg = run.read(run.HERE / "registration.private.json")
    full_archive = catalog.collect_archive(
        run, original_reg, [original_root, delta_root], recovery.KEY
    )
    pixel_summary = json.loads(
        verified(newest / "pixel_recheck/summary.public.json", PIXEL_SUMMARY)
    )
    newer_pixels = json.loads(
        verified(
            newest / "pixel_recheck/verdicts.private.json",
            pixel_summary["verdicts_sha256"],
        )
    )
    pixels = previous_pixels(vault) | newer_pixels
    rows, missing = [], {}
    for case in baseline:
        task, size, shared = case["task_id"], case["size"], case["plan"]
        original = case["arms"][ARM]
        prior = delta.get((task, ARM))
        updated = updates.get(task)
        record = updated or prior or original
        directory = newest if updated else delta_root if prior else original_root
        check(
            all(record[k] == original[k] for k in COMMON),
            "A menu revision changed frozen input",
        )
        out = {
            "task_id": task,
            "size": size,
            "lineage": "expanded"
            if updated
            else "prior_extension"
            if prior
            else "original",
            "source_sha256": shared["selected_source_sha256"],
            "content_sha256": shared["content_sha256"],
            "menu_sha256": None,
            "feasible_count": None,
            "program_verdict": "unknown",
            "archived_verdict": record["verdict"],
            "program_sha256": None,
            "archived_sha256": record["native_sha256"],
            "archived_call": None,
        }
        rows.append(out)
        if not shared["layout_ready"]:
            check(
                not record["phase_calls"]
                and record["status"] == "upstream_unavailable",
                "Changed plan admission",
            )
            continue
        common = original_root / "cases" / task / "shared"
        content = json.loads(
            verified(common / "content.json", shared["content_sha256"])
        )
        source = json.loads(
            verified(common / "selected_source.json", shared["selected_source_sha256"])
        )
        if updated or prior:
            menu = list(old.layout_options(content, source))
            if updated:
                menu = titled_program_catalog.extend_menu(menu, content, source)
        else:
            menu = run.wide.extend_menu(
                run.catalog14.build_menu(content, source), content
            )
        menu_hash = run.sha(run.trans.wire([run.pilot.choice_desc(o) for o in menu]))
        check(
            menu_hash == record["menu_sha256"]
            and [o["id"] for o in menu] == record["candidate_ids"],
            "Archived candidate catalog differs",
        )
        feasible, native_by_id, replayed = replay_menu(run, menu, content, source)
        trials = [
            {k: v for k, v in tr.items() if k != "trial_ms"} for tr in record["trials"]
        ]
        check(
            replayed == trials
            and [o["id"] for o in feasible] == record["distinct_feasible_ids"],
            "Candidate outcome, artifact or representative order differs",
        )
        selected = record["choice"]
        event = check_selection(
            run,
            record,
            directory,
            plan["historical"] if updated else full_archive,
            selected,
            content,
            feasible,
        )
        verdict = (
            "pass"
            if feasible
            else "unknown"
            if any(t["verdict"] == "unknown" for t in trials)
            else "fail"
        )
        out.update(
            feasible_count=len(feasible), menu_sha256=menu_hash, program_verdict=verdict
        )
        if event:
            out["archived_call"] = {
                k: event[k]
                for k in ("request_id", "payload_sha256", "http_ms", "origin")
            }
        if not feasible:
            check(
                selected is None and record["native_sha256"] is None,
                "Empty menu emitted an artifact",
            )
            continue
        first = feasible[0]["id"]
        chosen_native = native_by_id[selected]
        archive_path = directory / "cases" / task / ARM / "native.jsonl"
        check(
            verified(archive_path, record["native_sha256"]) == chosen_native,
            "Archived winner differs from its verified option",
        )
        first_sha = run.sha(native_by_id[first])
        out.update(
            program_id=first,
            archived_id=selected,
            program_sha256=first_sha,
            program_text_ink=pixels.get(f"{size}:{first_sha}", "missing"),
            archived_text_ink=pixels.get(
                f"{size}:{record['native_sha256']}", "missing"
            ),
        )
        if out["program_text_ink"] == "missing" and out["archived_text_ink"] == "clean":
            key = f"{size}:{first_sha}"
            missing.setdefault(
                key, {"key": key, "size": size, "a2ui": native_by_id[first]}
            )
    check(
        len(rows) == len({r["task_id"] for r in rows}) == 92,
        "The DEV92 roster is incomplete",
    )
    return (
        rows,
        missing,
        {
            "original_completion": PINS["runner/output/completed.private.json"],
            "prior_catalog_delta": PINS[
                "posthoc_titled_peers_bc/output/delta.private.json"
            ],
            "expanded_registration": SELECTOR_REG,
            "expanded_completion": SELECTOR_TERMINAL,
            "expanded_text_ink_summary": PIXEL_SUMMARY,
        },
    )


def save_missing(out, rows, cards):
    for row in rows:
        key = f"{row['size']}:{row['program_sha256']}"
        if key not in cards:
            continue
        raw = cards[key]["a2ui"]
        relative = Path("missing_first_candidates") / (key.replace(":", "_") + ".jsonl")
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            check(target.read_bytes() == raw, "Protected candidate artifact changed")
        else:
            with target.open("xb") as handle:
                handle.write(raw)
        row["program_artifact_ref"] = relative.as_posix()


def browser_audit(vault, out, cards):
    """Use the frozen Edge text meter with Python networking limited to loopback."""
    if (out / "summary.public.json").is_file():
        summary = json.loads((out / "summary.public.json").read_bytes())
    else:
        connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

        def loopback_only(operation):
            def guarded(sock, address):
                if (
                    not isinstance(address, tuple)
                    or not ip_address(address[0]).is_loopback
                ):
                    raise AssertionError(
                        "Browser audit attempted non-loopback connection"
                    )
                return operation(sock, address)

            return guarded

        with (
            patch.object(socket.socket, "connect", loopback_only(connect)),
            patch.object(socket.socket, "connect_ex", loopback_only(connect_ex)),
        ):
            summary = audit_new(vault, out, cards.values())
    verdicts = json.loads(
        verified(out / "verdicts.private.json", summary["verdicts_sha256"])
    )
    verified(out / "evidence.private.json", summary["evidence_sha256"])
    check(
        verdicts.keys() == cards.keys(), "Pixel proof belongs to other first candidates"
    )
    return summary, verdicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--audit-missing", action="store_true")
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault or out.name in (SELECTOR, "layout_4arm_dev92_20261201"):
        parser.error("Use a separate evidence directory directly under custody")
    with (
        patch.object(
            socket.socket,
            "connect",
            side_effect=AssertionError("Offline replay attempted network"),
        ),
        patch.object(
            socket.socket,
            "connect_ex",
            side_effect=AssertionError("Offline replay attempted network"),
        ),
    ):
        rows, missing, source = inspect(vault)
    save_missing(out, rows, missing)
    browser = None
    if args.audit_missing and missing:
        browser, verdicts = browser_audit(vault, out / "pixel_audit", missing)
        for row in rows:
            key = f"{row['size']}:{row['program_sha256']}"
            if key in verdicts:
                row["program_text_audit"] = verdicts[key]
    report = summarize(rows, source)
    report["missing_first_candidate_artifacts_saved"] = len(missing)
    report["missing_first_candidate_text_ink_audit"] = browser
    save_once(out / "choices.private.json", rows)
    save_once(out / "summary.public.json", report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
