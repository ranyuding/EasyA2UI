"""Verify archived clock, alarm-tab and battery taps in their original receipt formats."""

import json
from itertools import pairwise
from pathlib import Path

from . import alarm_tab_evidence as alarm
from . import required_entry_bounds as evidence
from .fixed_content_repeats import canonical, check, digest

SOURCES = {
    "clock_receipt_index": "a4116c07ea87d811cf86368f9df5d0c1b7f1c083b40ef1fe307c2ea9446b3b41",
    "alarm_tab_queue": alarm.QUEUE,
    "alarm_tap_dossier": alarm.DOSSIER,
    "battery_inventory": "fc39a6f8bb86965f864dc5f3f1e2f12b0dc19b18ef76cbeda268061b624277cc",
    "battery_nine_summary": "fc3c6aa10452f367554a345d4a4e0215d0fe685a46f82f54d0d4365bd855dce6",
    "battery_nine_tap_receipt_map": "67830f58ffd27bac983d1546bcc1e1f01d991b95a7fc4ec9281ce54b1a7aa804",
    "battery_tenth_registration": "eb7afca3ef08dbde54c44d0ef020ce128fff51d38876afd9eae8031fbdad44bc",
    "battery_tenth_capture": "afb0a00eac72e86ab961d9e261f7df9d0dbd3f4f508b075d231ff6e195af609f",
    "battery_tenth_intent": "00bbcf82f59003e5d41fb790e0e0f84600573286adaee1e7bf32ff068f523a98",
    "battery_tenth_observation": "661fcc9622a7c232a3fb85ffc34474835880828b6c0931450d348be17bb32841",
}


def read(path, key):
    return json.loads(evidence.verified(path, SOURCES[key]))


def clock_root(batch):
    """Locate the pinned historical collection, including a relocated custody copy."""
    name = "formal_clock_dispatch_20261128"
    for parent in (batch, batch.parent):
        if (parent / name).is_dir():
            return parent / name
    index = batch / evidence.INVENTORY / "actions/verified_actions.private.json"
    roots = {
        parent
        for row in json.loads(evidence.verified(index, evidence.PROBES))
        for parent in Path(row.get("receipt", "")).parents
        if parent.name == name
    }
    check(len(roots) == 1, "No unique registered clock archive")
    return roots.pop()


def record(path, sha, task, arm, target, payload, source, image, request, capture):
    evidence.verified(capture / "card.png", image)
    evidence.verified(capture / "received-input.jsonl", source)
    return {
        "task": task,
        "arm": arm,
        "target_id": target,
        "payload": payload,
        "source_sha256": source,
        "archive_image_sha256": image,
        "request_sha256": request,
        "receipt_sha256": sha,
        "status": "historical_host_all_four",
    }, path


def clock_inputs(root):
    manifest = read(root / "all_clock_results.private.json", "clock_receipt_index")
    rows = [r for r in manifest["verified_receipts"] if r["clicks"] == 1]
    check(len(rows) == len({r["receipt"] for r in rows}) == 83, "Changed clock taps")
    for r in rows:
        path = (root / r["relative_path"].replace("\\", "/")).resolve()
        check(path.is_relative_to(root.resolve()), "Unregistered clock receipt path")
        tap = json.loads(evidence.verified(path, r["receipt"]))
        check(
            (tap["task"], tap["arm"], tap["target_id"], tap["sha256"])
            == (r["task"], r["arm"], r["node"], r["sha256"])
            and r["archived_node_occurrences"] == r["current_node_occurrences"] == 1
            and tap["clicks"] == 1
            and tap["before"]["is_host"]
            and tap["destination_observed"] is False,
            "Historical clock tap or target changed",
        )
        item, path = record(
            path,
            r["receipt"],
            tap["task"],
            tap["arm"],
            tap["target_id"],
            tap["payload"],
            tap["sha256"],
            tap["screenshot_sha256"],
            tap["request_sha256"],
            path.parent,
        )
        evidence.host_observation(tap, item)
        yield item, path


def alarm_inputs(batch):
    # Replays all five archived cards, including their tap targets and foreground windows.
    folder = batch / alarm.DIR
    check(
        alarm.audit(batch) == json.loads(alarm.TABLE.read_bytes()),
        "Historical alarm dossier differs",
    )
    for q in read(folder / "queue.private.json", "alarm_tab_queue")["cases"]:
        path = folder / q["arm"] / "action_probe.json"
        yield record(
            path,
            digest(path.read_bytes()),
            q["task"],
            q["arm"],
            q["target_id"],
            q["payload"],
            q["sha256"],
            q["archive_png"],
            q["request_sha256"],
            path.parent,
        )


def battery_polls(tap):
    polls = tap["polls"]
    check(
        tap["clicks"] == 1
        and len(polls) == 4
        and all(p["foreground"] == "host" for p in polls)
        and all(a["elapsed_s"] < b["elapsed_s"] for a, b in pairwise(polls)),
        "Missing timed host observations for battery tap",
    )


def battery_inputs(batch):
    root = batch / "followup_evidence_20261128/battery_subpage"
    inventory = {
        (r["task"], r["arm"]): r
        for r in read(root / "inventory.private.json", "battery_inventory")
    }
    nine = root / "unlocked/unique-top-title-b"
    summary = read(nine / "summary.private.json", "battery_nine_summary")
    paths = {
        r["case"] + "-" + r["arm"]: nine
        / (r["case"] + "-" + r["arm"])
        / "observation.private.json"
        for r in summary["outcomes"]
        if r["clicks"] == 1
    }
    hashes = {name: digest(path.read_bytes()) for name, path in paths.items()}
    check(
        len(hashes) == 9
        and digest(canonical(hashes)) == SOURCES["battery_nine_tap_receipt_map"],
        "Historical battery receipt set differs",
    )
    for name, path in paths.items():
        tap = json.loads(evidence.verified(path, hashes[name]))
        registered = inventory[tap["task"], tap["arm"]]
        target = tap["target"]
        battery_polls(tap)
        check(
            tap["status"] == "captured"
            and tap["result"] == "host_remained_in_window"
            and registered["case"] + "-" + registered["arm"] == name
            and tap["sha256"] == tap["input_return_sha256"] == registered["a2ui_sha256"]
            and tap["screenshot_sha256"] == registered["screenshot_sha256"]
            and target["id"] == registered["target"]["id"]
            and target["count"] == 1
            and target["inside"]
            and target["label_matches"]
            and target["role"] == "Button"
            and all(target[k] == "true" for k in ("enabled", "visible", "clickable")),
            "Historical battery target or mounted source differs",
        )
        yield record(
            path,
            hashes[name],
            tap["task"],
            tap["arm"],
            target["id"],
            registered["exact_registered_payload"],
            tap["sha256"],
            tap["screenshot_sha256"],
            registered["request_sha256"],
            path.parent,
        )

    folder = root / "unique_unobstructed_q235l4"
    registration = read(
        folder / "registration.private.json", "battery_tenth_registration"
    )
    capture = read(folder / "capture/receipt.json", "battery_tenth_capture")
    intent = read(folder / "tap_intent.private.json", "battery_tenth_intent")
    path = folder / "observation.private.json"
    tap = read(path, "battery_tenth_observation")
    battery_polls(tap)
    task, arm = registration["task"], registration["arm"]
    registered = inventory[task, arm]
    check(
        (capture["task"], capture["arm"]) == (task, arm)
        and registration["previous_nine_sha256"] == SOURCES["battery_nine_summary"]
        and intent["receipt_sha256"] == SOURCES["battery_tenth_capture"]
        and registration["click_limit"] == 1
        and tap["observed_battery_page"] is False
        and registration["expected_payload"] == registered["exact_registered_payload"]
        and capture["input_return_sha256"]
        == registration["input"]
        == registered["a2ui_sha256"]
        and capture["screenshot_sha256"]
        == registration["prior_crop_sha256"]
        == registered["screenshot_sha256"]
        and registration["archived_geometry"]["center"]
        == capture["latest"]["center"]
        == intent["center"]
        and capture["latest"]["target"]["id"] == registered["target"]["id"],
        "Supplementary battery tap differs from matched registration and mounted target",
    )
    yield record(
        path,
        SOURCES["battery_tenth_observation"],
        task,
        arm,
        registered["target"]["id"],
        registration["expected_payload"],
        registration["input"],
        registration["prior_crop_sha256"],
        registered["request_sha256"],
        folder / "capture",
    )


def archived_inputs(batch):
    """Yield verified historical observations, without inferring required actions."""
    yield from clock_inputs(clock_root(batch))
    yield from alarm_inputs(batch)
    yield from battery_inputs(batch)
