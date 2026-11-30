"""Verify incremental same-tree device captures and recompute paired control evidence."""

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import emit_fidelity
from six_arms import fixed_tree_native as prior
from six_arms import native_repeated_facts as native
from six_arms import native_text_audit as text_audit
from six_arms.fixed_content_repeats import FORMAL_PLAN, check, digest
from six_arms.formal_fixed_geometry_replay import ARCHIVE, PAIRS_SHA, iter_pairs
from six_arms.formal_web_geometry import encode, write_once
from six_arms.paired_delivery_bounds import verified
from six_arms.technical_yield import read_lines

REGISTRATION = "7c13bc5958ebd3686ed3f5c5b61665af667edad3b6ff96611b9e89324d3e8839"
TABLE = prior.TABLE.with_name("fixed_tree_native_supplement.json")
WARNING_PREFIX = re.compile(
    r'^2001:\s*\{\s*"type"\s*:\s*"schemaWarning"\s*,\s*"warningCount"\s*:\s*(\d+)\s*,\s*"warnings"\s*:\s*\[\s*'
)


def first_warning(terminal):
    """The host may cut the structured payload mid-string; read its first complete item only."""
    warnings = terminal.get("warnings")
    if not warnings and terminal["state"] == "READY":
        return "none", None
    prefix = (
        WARNING_PREFIX.match(warnings[0])
        if isinstance(warnings, list) and warnings and isinstance(warnings[0], str)
        else None
    )
    if not prefix:
        return "unknown", None
    total = int(prefix[1])
    try:
        item, _ = json.JSONDecoder().raw_decode(warnings[0][prefix.end() :])
    except ValueError:
        return "unknown", total
    if (
        not isinstance(item, dict)
        or item.get("code") != "ERROR_CODE_INVALID_VALUE"
        or item.get("itemType") != "component"
    ):
        return "unknown", total
    if (item.get("itemName"), item.get("message")) == (
        "Row",
        "Property styles.alignItems has invalid value 'start' and has been reset to default",
    ):
        return "row_align_items_start_reset_to_default", total
    if (item.get("itemName"), item.get("message")) == (
        "Text",
        "Property content contains an invalid expression reference",
    ):
        return "text_content_invalid_expression_reference", total
    return "unknown", total


def target_roster(pairs, original_index):
    missing = {}
    for pair in pairs:
        raw = pair["program"]["final"]
        if raw is None or original_index.get((pair["task"], digest(raw))):
            continue
        check(
            raw == pair["program"]["first"],
            "Different native artifacts at the two checkpoints",
        )
        missing[pair["task"]] = pair
    return missing


def capture_geometry(record):
    terminal = record["terminal"]
    crop = terminal["cropPx"]
    return (
        terminal["widthVp"],
        terminal["heightVp"],
        tuple(record["screen_px"]),
        tuple(crop[k] for k in ("left", "top", "width", "height")),
    )


def collect_one(folder, row, host, samples):
    proof = folder / "receipt.json"
    blob = proof.read_bytes()
    record = json.loads(blob)
    check(
        all(record[k] == v for k, v in row.items()), "Capture differs from registration"
    )
    check(
        record["host"] == host
        and record["registration_sha256"] == REGISTRATION
        and record["arm"] == "same-tree-program-geometry"
        and record["clicks_executed"] == 0,
        "Unregistered host, condition or intervention",
    )
    terminal = record["terminal"]
    check(
        record["status"] == "captured"
        and not record.get("tree_error")
        and record["foreground"]["window"].split()[0] == host["window_name"]
        and terminal["state"] in {"READY", "READY_WITH_WARNINGS"}
        and record["run_id"] == terminal["runId"]
        and [terminal["widthVp"], terminal["heightVp"]] == row["vp"],
        "Unqualified capture",
    )
    start, end = (
        datetime.fromisoformat(record[k]) for k in ("started", "captured_utc")
    )
    check(
        start.utcoffset() is not None and end.utcoffset() is not None and start <= end,
        "Invalid capture times",
    )
    raw = verified(folder / "received-input.jsonl", row["input_sha256"])
    check(
        record["input_return_sha256"] == row["input_sha256"],
        "Returned input digest differs",
    )
    tree = json.loads(verified(folder / "native-layout.json", record["tree_sha256"]))
    check(tree.get("children"), "Empty native control tree")
    verified(folder / "card.png", record["screenshot_sha256"])
    verified(folder / "screen.jpeg", record["full_sha256"])
    c = terminal["cropPx"]
    rect = (c["left"], c["top"], c["left"] + c["width"], c["top"] + c["height"])
    # This check binds the crop to the same frame used to locate the controls.
    from PIL import Image, ImageChops

    with (
        Image.open(folder / "screen.jpeg") as full,
        Image.open(folder / "card.png") as card,
    ):
        check(
            0 <= rect[0] < rect[2] <= full.width
            and 0 <= rect[1] < rect[3] <= full.height
            and list(full.size) == record["screen_px"]
            and full.format == "JPEG"
            and card.format == "PNG"
            and card.size == (c["width"], c["height"])
            and ImageChops.difference(
                full.convert("RGB").crop(rect), card.convert("RGB")
            ).getbbox()
            is None,
            "Screenshot is not the recorded exact host crop",
        )
    _, graph, model = map(json.loads, raw.splitlines())
    emit_fidelity.graph(graph["updateComponents"])
    check(model["updateDataModel"]["path"] == "/", "Expected root data")
    controls = text_audit.control_index(tree, rect)
    if not controls.get("a2ui_capture_root"):
        return record, digest(blob), None, None
    audit = native.inspect(
        graph["updateComponents"]["components"],
        controls,
        rect,
        model["updateDataModel"]["value"],
        samples,
    )
    evidence = {
        "leaves": [
            {"state": v["native_state"]} for v in audit["leaf_evidence"].values()
        ]
    }
    metrics = prior.observed_metrics(audit, controls, rect)
    return record, digest(blob), evidence, metrics


def compact(result):
    data = {
        k: result[k]
        for k in (
            "coverage",
            "paired_checks",
            "native_text_evidence_gaps_among_incomplete_paired_cards",
        )
    }
    counts = data["coverage"]
    data["pairs_without_both_image_and_tree"] = counts.get(
        "both_artifacts", 0
    ) - counts.get("both_image_and_tree", 0)
    return data


def audit(batch, supplement):
    host = json.loads(verified(batch / "native_live/assignment.json", prior.HOST_PLAN))[
        "host"
    ]
    manifest = json.loads(
        verified(supplement / "registration.private.json", REGISTRATION)
    )
    check(
        manifest["host"] == host
        and manifest["source_plan_sha256"] == FORMAL_PLAN
        and manifest["pairs_sha256"] == PAIRS_SHA
        and manifest["host_assignment_sha256"] == prior.HOST_PLAN,
        "Native or same-tree assignment differs",
    )
    cases = {
        r["id"]: r
        for r in json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))[
            "assignment"
        ]["cases"]
    }
    receipts = {
        r["case"]: r
        for r in read_lines(batch / ARCHIVE / "pairs.private.jsonl", PAIRS_SHA)
    }
    pairs = [r for r in iter_pairs(batch) if r["reached"]]
    window, audits, index = prior.catalog(batch)
    targets = target_roster(pairs, index)
    registered = manifest["entries"]
    check(
        len(registered) == len(targets) == 57
        and {e["task"] for e in registered} == targets.keys(),
        "Supplement must cover precisely the original uncaptured task/artifact pairs",
    )
    cache = {}
    before = {
        k: compact(prior.summarize(pairs, p, batch, window, audits, index, cache))
        for p, k in prior.CHECKPOINTS.items()
    }
    originals = [json.loads((batch / key).read_bytes()) for key in cache]
    original_dates = sorted({r["captured_utc"].split("T")[0] for r in originals})
    original_geometry = {capture_geometry(r) for r in originals}
    previous = json.loads(prior.TABLE.read_bytes())["checkpoints"]
    check(
        before == {k: compact(v) for k, v in previous.items()},
        "Original observations changed",
    )
    summary = supplement / "summary.private.json"
    summary_bytes = summary.read_bytes() if summary.is_file() else None
    if summary_bytes is not None:
        final = json.loads(summary_bytes)
        check(
            final["host"] == host
            and final["registration_sha256"] == REGISTRATION
            and final["clicks"] == final["model_calls"] == 0,
            "Summary host, run or intervention differs",
        )
        indexed = {r["task"]: r for r in final["entries"]}
        check(
            len(indexed) == final["verified"] == len(final["entries"])
            and indexed.keys() <= targets.keys(),
            "Duplicate or missing receipts in summary",
        )
    else:
        indexed = None
    counts, dates, run_ids, proof_hashes = Counter(), set(), set(), {}
    states, first_warnings, warning_totals = Counter(), Counter(), []
    for row in registered:
        task = row["task"]
        pair, case = targets[task], cases[task]
        upstream = receipts[task]["upstream_sha256"]
        check(
            row["input_sha256"] == digest(pair["program"]["final"])
            and row["request_sha256"] == case["input_sha256"]
            and row["file_id"] == case["file_id"]
            and row["registry_sha256"] == case["registry_sha256"]
            and row["size"] == case["size"]
            and row["vp"] == [{"2x2": 150, "2x4": 300}[case["size"]], 150]
            and row["content_sha256"] == upstream["content"]
            and row["structure_sha256"] == upstream["structure"]
            and row["both_emitted"] is (pair["model"]["final"] is not None),
            "Wrong intervention, case or upstream",
        )
        relative = Path("c") / row["file_id"][:16] / "attempt-001" / "receipt.json"
        if indexed is not None and task in indexed:
            check(
                prior.archive_tail(indexed[task]["receipt"], 4, "c") == relative,
                "Registered receipt path does not match the file ID",
            )
        proof = supplement / relative
        check(
            proof.name == "receipt.json"
            and proof.resolve().is_relative_to(supplement.resolve()),
            "Receipt outside capture archive",
        )
        dest = proof.parent
        if not proof.is_file():
            counts[
                "interrupted"
                if (dest / "interruption.private.json").exists()
                else "no_receipt"
            ] += 1
            continue
        if indexed is not None:
            check(
                task in indexed
                and indexed[task]["receipt_sha256"] == digest(proof.read_bytes()),
                "Capture outside the sealed index",
            )
        raw_names = (
            "received-input.jsonl",
            "native-layout.json",
            "screen.jpeg",
            "card.png",
        )
        if any(not (dest / name).is_file() for name in raw_names):
            counts["missing_raw_evidence"] += 1
            continue
        reg = json.loads(
            verified(
                batch / "queue/package/registry" / (row["file_id"] + ".json"),
                row["registry_sha256"],
            )
        )
        check(
            reg["id"] == task and reg["input_sha"] == row["request_sha256"],
            "Wrong registered samples",
        )
        r, sha, evidence, metrics = collect_one(dest, row, host, reg["binding_samples"])
        check(
            capture_geometry(r) in original_geometry,
            "Host screenshot or requested viewport moved",
        )
        check(r["run_id"] not in run_ids, "Run reused for another card")
        run_ids.add(r["run_id"])
        proof_hashes[task] = sha
        if indexed is not None:
            s = indexed[task]
            check(
                s["file_id"] == row["file_id"]
                and all(
                    s[k] == r[k]
                    for k in ("input_sha256", "tree_sha256", "screenshot_sha256")
                ),
                "Sealed index differs from the capture",
            )
        dates.add(r["captured_utc"].split("T")[0])
        states[r["terminal"]["state"]] += 1
        warning, total = first_warning(r["terminal"])
        first_warnings[warning] += 1
        if total is not None:
            warning_totals.append(total)
        if evidence is None:
            counts["missing_exact_host_frame"] += 1
            continue
        counts["verified"] += 1
        # Synthetic lookup only carries the verified new record into the original estimator.
        key = "supplement/" + row["file_id"]
        audits[key], cache[key] = evidence, metrics
        index[(task, row["input_sha256"])].append(
            {
                "arm": "program_supplement",
                "provenance": {"capture": {"proof_ref": key}},
            }
        )
    result = {}
    for p, checkpoint in prior.CHECKPOINTS.items():
        combined = prior.summarize(pairs, p, batch, window, audits, index, cache)
        added = prior.summarize(
            list(targets.values()), p, batch, window, audits, index, cache
        )
        result[checkpoint] = {
            "original": before[checkpoint],
            "targeted_supplement": compact(added),
            "combined": compact(combined),
        }
    incomplete = sorted(supplement.glob("captures/*/*/interruption.private.json"))
    if indexed is not None:
        check(
            {
                prior.archive_tail(f["file"], 4, "captures"): f["sha256"]
                for f in final["prior_incomplete_captures"]
            }
            == {f.relative_to(supplement): digest(f.read_bytes()) for f in incomplete},
            "Incomplete-attempt receipts differ",
        )
    return {
        "schema": "fixed-tree-native-supplement-v1",
        "original_opportunities": len(pairs),
        "registered_missing_program_artifacts": len(registered),
        "registered_missing_pairs": sum(r["both_emitted"] for r in registered),
        "observation_counts": dict(sorted(counts.items())),
        "supplement_host_diagnostics": {
            "terminal_states": dict(states),
            "first_warning_per_receipt": dict(first_warnings),
            "receipts_with_reported_warning_count": len(warning_totals),
            "reported_warning_count_range": [min(warning_totals), max(warning_totals)]
            if warning_totals
            else None,
            "scope": "One first warning per supplemental receipt. The total count is reported by the host. Later warnings in truncated summaries are unclassified.",
        },
        "original_capture_dates_utc": original_dates,
        "supplement_capture_dates_utc": sorted(dates),
        "prior_incomplete_attempts": len(incomplete),
        "same_registered_device_host_and_versions": True,
        "device_rom": host["rom"],
        "host_versions": host["versions"],
        "host_assignment_sha256": prior.HOST_PLAN,
        "supplement_registration_sha256": REGISTRATION,
        "summary_sha256": digest(summary_bytes) if summary_bytes else None,
        "verified_receipts_sha256": digest(encode(sorted(proof_hashes.values()))),
        "checkpoints": result,
        "scope": "Post-hoc first-frame controls on an unchanged formal host. Original and supplemental captures were taken at different times. The supplemental program first and final bytes are identical. Absent receipts do not supply an observed pass or failure. Reported Text/Button strings and boxes do not establish fully legible glyphs, action destinations or visual preference.",
        "measurement": "Paired checks use cases with an image and a native tree on both sides. Complete controls measures positive evidence for every emitted leaf. The separate text and box checks distinguish an observed violation from missing or inconclusive observations.",
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batch", type=Path)
    cli.add_argument("supplement", type=Path)
    cli.add_argument(
        "--output",
        type=Path,
        help="Write a new anonymous snapshot; default verifies the published snapshot.",
    )
    args = cli.parse_args()
    report = audit(args.batch.resolve(), args.supplement.resolve())
    if args.output:
        write_once(args.output, encode(report))
    else:
        check(
            report == json.loads(TABLE.read_bytes()),
            "Published device supplement differs",
        )
    print("Verified supplemental receipts:", report["observation_counts"])
