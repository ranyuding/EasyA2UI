"""Compare a private transcription of device pixels with the emitted control text."""

import argparse
import hashlib
import json
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

from PIL import Image

PINS = {
    "visual/comparison.private.json": "2f7cd39d857aa2666100cea4665798ecf7814a58d0ddc0e488e20a0d5e27708a",
    "supplement_v2/device/coverage.private.json": "a333bdd7284961bce485da29ed47123a87ed1a17c1e2ed1bcd8542f7c47908e8",
    "supplement_v2/paired_index.json": "c3972c7d86f2bb933079afa09295fa777513cf449bd71eeb2a233fdf43378310",
    "qa/four_arm_verified.private.json": "633308fc7aefd6589c8d8937d239edde601790ff9380ecc599e1df6fc9bc808b",
    "first_frame_glyph_audit_20261130/transcription.private.json": "744e135288ba1086ecad736d325914e7dad7f4ddc972db5d10a9f2591b9a099f",
}


def require(value, msg):
    if not value:
        raise ValueError(msg)


def verified(path, expected):
    data = Path(path).read_bytes()
    require(
        hashlib.sha256(data).hexdigest() == expected,
        "Receipt or artifact checksum changed",
    )
    return data


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def complete_reading(controls, transcription):
    """A reading must use each whole control string once; control order may differ."""
    actual = normalize("".join(transcription))
    expected = tuple(sorted(normalize(c["text"]) for c in controls if c["text"]))
    if Counter(actual) != Counter("".join(expected)):
        return False

    @lru_cache(None)
    def consume(offset, remaining):
        if not remaining:
            return offset == len(actual)
        return any(
            actual.startswith(text, offset)
            and consume(offset + len(text), remaining[:i] + remaining[i + 1 :])
            for i, text in enumerate(remaining)
        )

    return consume(0, expected)


def common_gate_frames(root, host):
    packet = root / "original_menu_common_first_frames_20261130"
    comparison = root.parent / "dev10_original_independent_gates_20261130/replay_v3"
    pins = {
        "candidate_gates.private.json": "b802d1e44779676ba1c710e0e9b3a002736a084a36fc20eda676449547592006",
        "completed.private.json": "bc9d5b372cd2ef4b302851b7cb959c85cac597160692fc503d22032ba41a4c39",
        "observed.private.json": "b7c0a1a149a639dc9594d1d7603058c44086dc0fe29060c3491fce39267c033b",
    }
    candidates = json.loads(
        verified(
            comparison / "candidate_gates.private.json",
            pins["candidate_gates.private.json"],
        )
    )
    outputs = json.loads(
        verified(packet / "completed.private.json", pins["completed.private.json"])
    )["rows"]
    readings = json.loads(
        verified(packet / "observed.private.json", pins["observed.private.json"])
    )["cards"]
    by_task = {row["task"]: row for row in candidates}
    by_image = {row["screen_sha256"]: row for row in readings}
    selected_cases = {
        task
        for task, row in by_task.items()
        if row["common_only_selector"].get("choice")
    }
    require(
        len(by_task) == 10
        and len(outputs) == len(by_image) == len(readings) == len(selected_cases)
        and {r["task"] for r in outputs} == selected_cases,
        "Incomplete common-only frame set",
    )
    counts = {arm: Counter(assigned=len(candidates)) for arm in ("L5b", "L5c")}
    for row in outputs:
        case = by_task[row["task"]]
        choice = case["common_only_selector"]
        seen = by_image[row["screen_sha256"]]
        source_hash = choice["native_sha256"]
        receipt_path = Path(row["receipt"])
        receipt = json.loads(verified(receipt_path, row["receipt_sha256"]))
        require(
            row["content_sha256"] == case["content_sha256"] == receipt["content_sha256"]
            and row["source_sha256"] == case["source_sha256"]
            and row["choice"] == choice["choice"] == seen["choice"]
            and row["task"] == seen["task"] == receipt["task"]
            and receipt["host"] == host
            and source_hash
            == row["input_sha256"]
            == receipt["input_sha256"]
            == receipt["input_return_sha256"]
            and row["screen_sha256"]
            == receipt["screenshot_sha256"]
            == row["audit"]["screenshot_sha256"]
            and receipt["status"] == "captured",
            "Common-only input or frame differs",
        )
        verified(receipt_path.parent / "received-input.jsonl", source_hash)
        verified(row["screen"], row["screen_sha256"])
        complete = complete_reading(
            row["audit"]["reported_controls"], seen["assistant_read_from_pixels"]
        )
        counts["L5c"].update(
            with_verified_frame=1, all_emitted_text_observed=int(complete)
        )
        first = case["candidate_checks"][case["frozen_choice"]]["fit"]
        if first["pass"]:
            require(
                first["native_sha256"] == source_hash,
                "L5b requires its own first frame",
            )
            counts["L5b"].update(
                with_verified_frame=1, all_emitted_text_observed=int(complete)
            )
    return {
        "by_arm": counts,
        "frame_origin": dict(Counter(r["origin"] for r in outputs)),
        "source_sha256": pins,
    }


def build(root):
    common, commercial, index, verification, transcriptions = [
        json.loads(verified(root / name, pin)) for name, pin in PINS.items()
    ]
    tasks = {r["task_id"]: r["strict"] for r in verification["verified"]}
    require(
        len(tasks) == 10 and sum(tasks.values()) == 7,
        "Development planning strata changed",
    )
    scores = {}
    unique_images = {}

    def record(row, native_sha):
        receipt_file = Path(row["receipt"])
        receipt = json.loads(verified(receipt_file, row["receipt_sha256"]))
        require(
            receipt["task"] == row["task"]
            and receipt["content_sha256"] == row["content_sha256"]
            and receipt["host"] == commercial["host"]
            and receipt["status"] == "captured"
            and native_sha == receipt["input_sha256"] == receipt["input_return_sha256"]
            and receipt["screenshot_sha256"] == row["screenshot_sha256"],
            "First-frame provenance differs",
        )
        verified(receipt_file.parent / "received-input.jsonl", native_sha)
        path = Path(row["screenshot"])
        verified(path, receipt["screenshot_sha256"])
        with Image.open(path) as image:
            rgb = image.convert("RGB")
            key = hashlib.sha256(str(rgb.size).encode() + rgb.tobytes()).hexdigest()
        short = key[:8]
        require(
            short in transcriptions and unique_images.setdefault(short, key) == key,
            "Missing or ambiguous pixel transcript",
        )
        controls = row["reported_controls"]
        require(
            controls and all(c["type"] in {"Text", "Button"} for c in controls),
            "Unrecognized reported text control",
        )
        return complete_reading(controls, transcriptions[short])

    for row in common["rows"]:
        key = ("common", row["arm"], row["task"])
        require(key not in scores, "Duplicate common seat")
        scores[key] = record(row, row["input_sha256"])

    matched = {
        (r["task_id"], arm)
        for r in verification["verified"]
        for arm, v in r["arms"].items()
        if v["pass"]
    }
    require(
        len(verification["verified"]) == 10
        and matched == {(a[2], a[1]) for a in scores},
        "Common screenshots do not cover every successful seat",
    )
    commercial_frames = {}
    for row in commercial["records"]:
        key = (row["task"], row["content_sha256"], row["native_sha256"])
        require(
            key not in commercial_frames
            and all(
                row[k] == row["native_audit"][k]
                for k in ("receipt_sha256", "screenshot_sha256", "task")
            ),
            "Commercial input differs",
        )
        commercial_frames[key] = record(
            {**row, "reported_controls": row["native_audit"]["reported_controls"]},
            row["native_sha256"],
        )
    scope = root / "supplement_v2"
    commercial_seats = set()
    for entry in index["results"]:
        if not entry["enhanced"]:
            continue
        seat = json.loads(verified(scope / entry["receipt"], entry["sha256"]))
        key = ("commercial_enhanced", seat["arm"], seat["task"])
        require(key not in commercial_seats, "Duplicate commercial seat")
        commercial_seats.add(key)
        if seat["status"] == "pass":
            scores[key] = commercial_frames[
                seat["task"], seat["content_sha256"], seat["native_sha256"]
            ]
    require(
        commercial_seats
        == {("commercial_enhanced", a, t) for a in ("L5b", "L5c") for t in tasks}
        and set(unique_images) == set(transcriptions),
        "Incomplete coverage",
    )
    arms = {}
    for renderer, arm, _ in sorted(scores):
        name = renderer + "/" + arm
        if name in arms:
            continue
        arms[name] = {}
        for subset, ids in (
            ("all", set(tasks)),
            ("complete_ownership", {t for t in tasks if tasks[t]}),
        ):
            values = [
                v
                for (r, a, t), v in scores.items()
                if (r, a) == (renderer, arm) and t in ids
            ]
            arms[name][subset] = {
                "assigned": len(ids),
                "with_verified_frame": len(values),
                "all_emitted_text_observed": sum(values),
                "visible_text_differs": values.count(False),
            }
    return {
        "scope": "Exploratory assistant pixel transcription, previously exposed cases. The original and enhanced renderer comparison reuses 19 images. The separate original-menu common-only replay has its own capture count. Checks all emitted wording at fixed samples; other UX, intent and action execution are separate.",
        "distinct_images_transcribed": len(unique_images),
        "independent_human_ratings_added": 0,
        "new_model_selection_calls": 0,
        "new_device_captures_for_original_and_enhanced_comparison": 0,
        "by_renderer_and_arm": arms,
        "additional_original_menu_common_only": common_gate_frames(
            root, commercial["host"]
        ),
        "source_sha256": PINS,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial_root", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.trial_root), indent=2))
