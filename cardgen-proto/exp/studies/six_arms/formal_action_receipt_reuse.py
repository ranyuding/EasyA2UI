"""Verify reusable original action traces without applying intention labels or grading cards."""

import argparse
import json
from collections import Counter
from functools import cache
from pathlib import Path

from . import formal_action_receipt_sources as history
from . import formal_date_readout as date
from . import required_entry_bounds as evidence
from .fixed_content_repeats import canonical, check, digest
from .formal_delivery_deadline_replay import DATE_SHA
from .packing_projection.dev8_capacity_bounds import save_once, verified

FINAL = "after_common_repair"
TABLE = date.TABLE.with_name("formal_action_receipt_reuse.json")
PHASES = ("raw_first", FINAL)
REJECTED = "handler_rejection_observed"
HOST_ONLY = "destination_not_observed"
SCOPE = (
    "Reuse inventory of physical destination probes on original archived cards. "
    "An exact callback probe can be reused only for the same source, checkpoint, "
    "card, screenshot, target and full callback. Independent required-action and "
    "alternative-route assessment is still needed before a complete-delivery verdict."
)


def disposition(receipt, observed_handler):
    if not observed_handler:
        return HOST_ONLY
    markers = receipt["host_markers"]
    check(
        [row["tag"] for row in markers] == ["target_onclick", "unregistered_handler"]
        and receipt["before_ms"]
        <= markers[0]["ms"]
        <= markers[1]["ms"]
        <= receipt["polls"][-1]["device_ms"],
        "Handler rejection does not belong to the measured tap window",
    )
    return REJECTED


def sha_capture(row):
    capture = row["provenance"]["capture"]
    return capture["screenshot_sha256"] if capture else None


def check_native_callback(native, component_id, expected):
    matched = [
        node
        for line in native.splitlines()
        for node in json.loads(line).get("updateComponents", {}).get("components", [])
        if node["id"] == component_id
    ]
    check(
        len(matched) == 1
        and canonical(matched[0].get("onClick")) == canonical([expected]),
        "Archived callback changed",
    )


def source_identity(observation, task, arm, phase, grid):
    original = grid[task, arm, phase]
    provenance = original["provenance"]
    check(
        original["artifact_sha256"] == observation["source_sha256"]
        and sha_capture(original) == observation["archive_image_sha256"]
        and provenance["packaged_request_sha256"] == observation["request_sha256"],
        "Action probe does not refer to that original request and capture",
    )
    return original


def candidate_ordinal(request, payload):
    expected = canonical(payload)
    matches = [
        index
        for index, candidate in enumerate(request["candidateEventCandidates"], 1)
        if canonical(candidate.get("action")) == expected
    ]
    check(len(matches) == 1, "Tap payload did not identify one registered candidate")
    return f"A{matches[0]}"


def rebuild(batch, grid):
    archive = batch / evidence.INVENTORY / "actions" / "verified_actions.private.json"
    indexed = json.loads(verified(archive, evidence.PROBES))
    proof_root = history.clock_root(batch)
    manifest = json.loads(
        verified(batch / "queue/package/manifest.private.json", evidence.MANIFEST)
    )
    cases = {row["id"]: row for row in manifest["cases"]}

    @cache
    def check_files(receipt_path, artifact_sha, img_sha):
        verified(receipt_path.parent / "card.png", img_sha)
        return verified(receipt_path.parent / "received-input.jsonl", artifact_sha)

    @cache
    def request(task, request_sha):
        info = cases[task]
        check(
            info["request_sha256"] == request_sha,
            "Different registered action candidate catalog",
        )
        path = batch / "queue/package/requests" / (info["file_id"] + ".json")
        return json.loads(verified(path, request_sha))

    older = list(history.archived_inputs(batch))
    by_receipt = {row["receipt_sha256"]: row for row, _ in older}
    check(len(by_receipt) == len(older), "Historical receipt IDs are not unique")
    result, unattempted, new_sources = {}, Counter(), []
    for row in indexed:
        status = row["status"]
        if status == "excluded_side_effect_or_dialer":
            check(
                "receipt" not in row, "An excluded callback includes a physical receipt"
            )
            for phase in PHASES:
                source_identity(row, row["task"], row["arm"], phase, grid)
            unattempted[row["arm"]] += 1
        elif status == "historical_host_all_four":
            earlier = by_receipt[row["receipt_sha256"]]
            fields = (
                "task",
                "arm",
                "source_sha256",
                "archive_image_sha256",
                "request_sha256",
                "target_id",
                "payload",
            )
            check(
                canonical([row[field] for field in fields])
                == canonical([earlier[field] for field in fields]),
                "Repeated archive reference differs from the original physical probe",
            )
        else:
            check(status == "host_all_four", "Unrecognized action result")
            new_sources.append(
                (row, evidence.receipt_path(row["receipt"], batch, proof_root))
            )
    for row, path in (*new_sources, *older):
        task, arm = row["task"], row["arm"]
        subjects = [source_identity(row, task, arm, phase, grid) for phase in PHASES]
        artifact, image = row["source_sha256"], row["archive_image_sha256"]
        provenance = subjects[-1]["provenance"]
        native = verified(batch / provenance["artifact_ref"], artifact)
        verified(batch / provenance["capture"]["screenshot_ref"], image)
        check_native_callback(native, row["target_id"], row["payload"])
        path = path.resolve()
        check(
            path.is_relative_to(batch) or path.is_relative_to(proof_root.resolve()),
            "Action receipt left its registered custody directories",
        )
        receipt_root = batch if path.is_relative_to(batch) else proof_root.resolve()
        observation = HOST_ONLY
        if row["status"] == "host_all_four":
            receipt = json.loads(verified(path, row["receipt_sha256"]))
            check(
                (receipt["task"], receipt["arm"]) == (task, arm),
                "Mismatched tap assignment",
            )
            evidence.host_observation(receipt, row)
            check(
                check_files(path, artifact, image) == native,
                "Tap input readback differs from original",
            )
            observation = disposition(
                receipt,
                row.get("host_target_onclick") is True
                and row.get("host_unregistered_dispatch") is True,
            )
        key = task, arm, row["target_id"], digest(canonical(row["payload"]))
        record = {
            "task_id": task,
            "arm": arm,
            "checkpoints": list(PHASES),
            "inputs_by_checkpoint": {
                phase: original["input_sha256"]
                for phase, original in zip(PHASES, subjects, strict=True)
            },
            "artifact_sha256": artifact,
            "screenshot_sha256": image,
            "request_sha256": row["request_sha256"],
            "target_id": row["target_id"],
            "callback": row["payload"],
            "registered_candidate": candidate_ordinal(
                request(task, row["request_sha256"]), row["payload"]
            ),
            "receipt_sha256": row["receipt_sha256"],
            "receipt_root": "original_batch"
            if receipt_root == batch
            else "historical_clock",
            "receipt_ref": path.relative_to(receipt_root).as_posix(),
            "observation": observation,
        }
        if key in result:
            check(
                result[key] == record,
                "Archived references for the same button disagree",
            )
        else:
            result[key] = record
    return result, unattempted


def summarize(records, unattempted, states):
    archived, unresolved, cards = {}, {}, {}
    for arm in evidence.ARMS:
        matching = [r for r in records.values() if r["arm"] == arm]
        pending = [r for r in matching if states[r["task_id"], arm, FINAL] == "unknown"]
        archived[arm] = dict(
            sorted(Counter(r["observation"] for r in matching).items())
        )
        unresolved[arm] = dict(
            sorted(Counter(r["observation"] for r in pending).items())
        )
        cards[arm] = len({r["task_id"] for r in pending})
    return {
        "scope": SCOPE,
        "source_sha256": {
            "direct_evidence": DATE_SHA,
            "original_action_inventory": evidence.PROBES,
            **history.SOURCES,
        },
        "archived_physical_observations": archived,
        "physical_observations_on_unresolved_terminal_cards": unresolved,
        "unresolved_terminal_cards_with_physical_observation": cards,
        "formerly_excluded_without_an_observation": {
            arm: unattempted[arm] for arm in evidence.ARMS
        },
        "new_device_taps": 0,
        "new_delivery_judgments": 0,
    }


def build(batch):
    results = []

    def collect(label, tasks, phase, grid, states):
        if label == f"219/{FINAL}":
            records, unattempted = rebuild(batch, grid)
            index = [records[key] for key in sorted(records)]
            report = summarize(records, unattempted, states)
            report["private_index_sha256"] = digest(canonical(index))
            results.append((report, index))

    expected = json.loads(verified(date.TABLE, DATE_SHA))
    if date.build(batch, on_cohort=collect) != expected or len(results) != 1:
        raise ValueError(
            "Original action evidence could not be joined to the audited cohort"
        )
    return results[0]


def verify_public(report):
    check(
        report["scope"] == SCOPE
        and report["source_sha256"]
        == {
            "direct_evidence": DATE_SHA,
            "original_action_inventory": evidence.PROBES,
            **history.SOURCES,
        }
        and report["new_device_taps"] == report["new_delivery_judgments"] == 0
        and isinstance(report["private_index_sha256"], str)
        and len(report["private_index_sha256"]) == 64,
        "Unexpected scope or provenance",
    )
    archived = report["archived_physical_observations"]
    pending = report["physical_observations_on_unresolved_terminal_cards"]
    cards = report["unresolved_terminal_cards_with_physical_observation"]
    excluded = report["formerly_excluded_without_an_observation"]
    check(
        all(
            set(arm_counts) == set(evidence.ARMS)
            for arm_counts in (archived, pending, cards, excluded)
        ),
        "Incomplete arm counts",
    )
    baseline = json.loads(verified(date.TABLE, DATE_SHA))["cohorts"][f"219/{FINAL}"][
        "delivery"
    ]["arms"]
    for arm in evidence.ARMS:
        check(
            set(archived[arm]) <= {REJECTED, HOST_ONLY}
            and all(
                0 < n <= archived[arm].get(label, 0)
                for label, n in pending[arm].items()
            )
            and 0
            <= cards[arm]
            <= min(sum(pending[arm].values()), baseline[arm]["unknown"])
            and excluded[arm] >= 0,
            "Action observations do not reconcile with unresolved card counts",
        )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    parser.add_argument("--private-index", type=Path)
    args = parser.parse_args()
    if (args.emit_aggregate or args.private_index) and not args.batch:
        parser.error("Supply the original custody batch for a replay")
    if args.batch:
        batch = args.batch.resolve()
        report, records = build(batch)
    else:
        report = json.loads(TABLE.read_bytes())
    verify_public(report)
    if not args.emit_aggregate and report != json.loads(TABLE.read_bytes()):
        raise SystemExit(
            "Published action inventory differs from the archived receipts"
        )
    if args.private_index:
        out = args.private_index.resolve()
        if (
            not out.is_relative_to(batch.parent)
            or out.is_relative_to(batch)
            or out.exists()
        ):
            parser.error(
                "Use a new private output in custody, separate from the original run"
            )
        save_once(out, records)
    if args.emit_aggregate:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(
            json.dumps(
                report["unresolved_terminal_cards_with_physical_observation"],
                sort_keys=True,
            )
        )
