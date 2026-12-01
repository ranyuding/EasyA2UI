"""Verify the historical native first frames that match the DEV92 selector comparison."""

import json
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from PIL import Image

from .packing_projection.dev8_capacity_bounds import verified

# Only the existing development captures are eligible. The public pins identify
# receipt bytes without publishing task IDs, forecasts, labels, or original paths.
CAPTURE_DIRS = (
    "layout_4arm_dev10_20261130/visual/captures",
    "layout_4arm_dev10_20261130/original_menu_common_first_frames_20261130/captures",
    "dev8_common_native_20261130",
    "dev8_common_pick_native_20261130",
)
RECEIPTS = frozenset(
    {
        "a01e74d4d2b1a2cbe4305992cc039d5fd502f3cb737c2fa0f1adf384013f7e48",
        "ac7aff95a1e2b25c5066e7564bbee2b165a213325cd369195606af522aa50e05",
        "1fc0703d358052cc8969a04d4770b9b0cd60434aa91f9eaaa6aad1aeec0e0a69",
        "1e290975f2606ea54b818eead943ae84177cdc3641aa65ef134f7c04331d5123",
        "ad0bde36dd4304b652b190f323a45e902742e24bf7143ef89bad2874a15aac1d",
    }
)
HELPER_SHA256 = "0c8fce8ca7760115a8986540d7616a23ef3da7f1febbca625243f9bdf52bee5b"
SIZES = {"2x2": (150, 150), "2x4": (300, 150)}


def _frame(folder, receipt):
    terminal, host = receipt["terminal"], receipt["host"]
    if (
        receipt["status"] != "captured"
        or terminal["state"] not in {"READY", "READY_WITH_WARNINGS"}
        or not receipt["run_id"]
        or receipt["run_id"] != terminal["runId"]
        or not receipt["captured_utc"]
        or not receipt["foreground"]["bundle_pid"]
        or host["window_name"] not in receipt["foreground"]["window"]
        or receipt["capture_helper_sha256"] != HELPER_SHA256
        or tuple(receipt["vp"]) != (terminal["widthVp"], terminal["heightVp"])
        or receipt["input_sha256"] != receipt["input_return_sha256"]
    ):
        raise ValueError(
            "Historical foreground, capture, or native readback is invalid"
        )
    # This is the on-device input read back from the runner, not a regenerated card.
    verified(folder / "received-input.jsonl", receipt["input_return_sha256"])
    verified(folder / "native-layout.json", receipt["tree_sha256"])
    full = verified(folder / "screen.jpeg", receipt["full_sha256"])
    crop = verified(folder / "card.png", receipt["screenshot_sha256"])
    box = terminal["cropPx"]
    x, y, w, h = (box[k] for k in ("left", "top", "width", "height"))
    with Image.open(BytesIO(full)) as screen, Image.open(BytesIO(crop)) as card:
        if (
            screen.size != tuple(receipt["screen_px"])
            or card.size != (w, h)
            or min(x, y) < 0
            or x + w > screen.width
            or y + h > screen.height
        ):
            raise ValueError("Native capture extent differs from its receipt")
        rgb = card.convert("RGB").tobytes()
        if screen.crop((x, y, x + w, y + h)).convert("RGB").tobytes() != rgb:
            raise ValueError("Native card differs from the recorded full-screen crop")
    return (x, y, w, h), rgb


def historical_native_pairs(vault, pairs):
    """Return public counts and the private set of tasks with both frames available."""
    pairs = list(pairs)
    if len(pairs) != 45 or len({p["task_id"] for p in pairs}) != len(pairs):
        raise ValueError("Expected the complete 45-case common-pass development cohort")
    captures, found, hosts = {}, set(), set()
    for directory in CAPTURE_DIRS:
        for path in (Path(vault) / directory).rglob("receipt.json"):
            raw = path.read_bytes()
            digest = sha256(raw).hexdigest()
            if digest not in RECEIPTS:
                continue
            receipt = json.loads(raw)
            vp = tuple(receipt["vp"])
            key = (
                receipt["task"],
                vp,
                receipt["content_sha256"],
                receipt["input_sha256"],
            )
            if digest in found or key in captures:
                raise ValueError("Duplicate historical capture identity")
            found.add(digest)
            host = receipt["host"]
            hosts.add(
                (host["serial"], host["rom"], host["bundle"], host["window_name"])
            )
            box, rgb = _frame(path.parent, receipt)
            captures[key] = (receipt["run_id"], receipt["terminal"]["state"], box, rgb)
    if found != RECEIPTS or len(hosts) != 1:
        raise ValueError(
            "Historical device evidence is missing or comes from different hosts"
        )

    matched, used = set(), set()
    counts = Counter()
    for p in pairs:
        scope = (p["task_id"], SIZES[p["size"]], p["content_sha256"])
        left, right = ((*scope, p[k]) for k in ("left_sha256", "right_sha256"))
        if left not in captures or right not in captures:
            continue
        matched.add(p["task_id"])
        used.update((left, right))
        if left == right:
            counts["same_artifact_shared_capture"] += 1
            continue
        l_run, _, l_box, l_rgb = captures[left]
        r_run, _, r_box, r_rgb = captures[right]
        if l_run == r_run or l_box != r_box:
            raise ValueError(
                "A native pair lacks two independent, equal-extent captures"
            )
        counts["independent_distinct_artifact_pairs"] += 1
        counts[
            "independent_rgb_identical"
            if l_rgb == r_rgb
            else "independent_rgb_different"
        ] += 1
    if used != set(captures):
        raise ValueError(
            "Pinned historical captures do not belong to the supplied pairs"
        )
    _, rom, bundle, window = hosts.pop()
    return {
        "matched_pairs": len(matched),
        "unmatched_pairs": len(pairs) - len(matched),
        **{
            k: counts[k]
            for k in (
                "independent_distinct_artifact_pairs",
                "independent_rgb_identical",
                "independent_rgb_different",
                "same_artifact_shared_capture",
            )
        },
        "unique_captures": len(used),
        "terminal_states": dict(sorted(Counter(captures[k][1] for k in used).items())),
        "device": {"rom": rom, "bundle": bundle, "window": window},
        "capture_helper_sha256": HELPER_SHA256,
        "receipt_sha256": sorted(found),
        "scope": "Matched archived first-frame RGB crops, decoded at their native size; one shared capture does not constitute two device observations.",
    }, matched
