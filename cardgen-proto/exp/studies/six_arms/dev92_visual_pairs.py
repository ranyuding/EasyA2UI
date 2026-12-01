"""Pair the exact frozen L5c and L6 first frames from development, offline."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from . import dev92_visual_metrics as metrics
from . import dev92_visual_render as render
from . import web_geometry_browser as web
from .dev92_catalog_report import previous_pixels
from .dev92_visual_native import historical_native_pairs
from .dev92_width_pixels import PIXEL_PINS
from .dev92_width_replay import PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified

SELECTOR = "dev92_expanded_selector_v2_20261201"
SELECTOR_TERMINAL = "4f8d7ef4f3a9796e729142c6a31ae0a36d911a777304612dee5de6b71ed24b59"
SELECTOR_REG = "e8d9caec5047f13faee59c4786cfa19e04d07a3299ed1652ad7c4225e8d19de9"
WIDTH_RECEIPTS = "56972f01bc78850516cf028965b19dccc181c2753e599b50b99339f429baa381"
COMMON = (
    "task_id",
    "family_id",
    "size",
    "input_sha256",
    "plan_sha256",
    "content_sha256",
    "selected_source_sha256",
    "plan_audit_sha256",
    "renderer_sha256",
)


def read(path):
    return json.loads(path.read_bytes())


def checked(path, digest):
    return json.loads(verified(path, digest))


def load_pairs(vault):
    base = vault / "layout_4arm_dev92_20261201"
    original = checked(
        base / "runner/output/completed.private.json",
        PINS["runner/output/completed.private.json"],
    )
    delta = checked(
        base / "posthoc_titled_peers_bc/output/delta.private.json",
        PINS["posthoc_titled_peers_bc/output/delta.private.json"],
    )
    new = checked(vault / SELECTOR / "completed.private.json", SELECTOR_TERMINAL)
    if new["registration_sha256"] != SELECTOR_REG:
        raise ValueError("Wrong selector terminal")
    verified(vault / SELECTOR / "registration.private.json", SELECTOR_REG)
    v2 = checked(
        vault / "dev92_width_allocation_v5_20261201/receipts.private.json",
        WIDTH_RECEIPTS,
    )
    reference = {(x["task_id"], x["arm"]): x["previous"] for x in v2}
    updates = {(r["task_id"], r["arm"]): r for r in new["seats"]}
    replacements = {(r["task_id"], r["arm"]): r for r in delta["replaced_seats"]}
    if len(original["cases"]) != 92 or len(reference) != 368:
        raise ValueError("Incomplete development roster")
    cards, pairs = {}, []
    for case in original["cases"]:
        task = case["task_id"]
        key = task, "L5c"
        left_dir = base / "runner/output/cases" / task / "L5c"
        left = case["arms"]["L5c"]
        if key in updates:
            left_dir = vault / SELECTOR / "cases" / task / "L5c"
            left = updates[key]
        elif key in replacements:
            left_dir = base / "posthoc_titled_peers_bc/output/cases" / task / "L5c"
            left = replacements[key]
        right_dir = base / "program_v2_verified" / task
        right = read(right_dir / "result.json")
        old = reference[task, "L6"]
        if (right["verdict"], right["native_sha256"], right["plan_sha256"]) != (
            old["verdict"],
            old["artifact_sha256"],
            old["plan_sha256"],
        ):
            raise ValueError("Original L6 changed since independent replay")
        if any(left[k] != right[k] for k in COMMON):
            raise ValueError("The pair did not use the same frozen sources")
        if left["verdict"] != right["verdict"]:
            raise ValueError(
                "Unexpected disagreement on the published technical result"
            )
        if left["verdict"] != "pass":
            continue
        size = case["size"]
        pair = {
            k: left[k]
            for k in (
                "task_id",
                "size",
                "content_sha256",
                "plan_sha256",
                "input_sha256",
            )
        }
        for side, row, directory in (
            ("left", left, left_dir),
            ("right", right, right_dir),
        ):
            digest = row["native_sha256"]
            raw = verified(directory / "native.jsonl", digest)
            native_key = f"{size}:{digest}"
            cards.setdefault(native_key, {"key": native_key, "size": size, "a2ui": raw})
            pair.update({f"{side}_sha256": digest, f"{side}_key": native_key})
        pairs.append(pair)
    if (
        len(pairs) != 45
        or sum(r["left_sha256"] == r["right_sha256"] for r in pairs) != 19
    ):
        raise ValueError("Comparative cohort differs from the published run")
    return pairs, cards


def summarize_pixels(pairs):
    out = {}
    for size in ("all", "2x2", "2x4"):
        relevant = [p for p in pairs if size == "all" or p["size"] == size]
        out[size] = {
            "paired": len(relevant),
            "identical_native_bytes": sum(
                p["left_sha256"] == p["right_sha256"] for p in relevant
            ),
            "identical_full_rgb": sum(p["different_pixels"] == 0 for p in relevant),
            "different_native_bytes_identical_full_rgb": sum(
                p["different_pixels"] == 0 and p["left_sha256"] != p["right_sha256"]
                for p in relevant
            ),
            "different_full_rgb": sum(p["different_pixels"] > 0 for p in relevant),
            "rgb_difference_fraction_bands": dict(
                Counter(
                    "equal"
                    if p["different_pixels"] == 0
                    else "under_1_percent"
                    if p["different_pixels"] < p["total_pixels"] / 100
                    else "1_to_under_10_percent"
                    if p["different_pixels"] < p["total_pixels"] / 10
                    else "at_least_10_percent"
                    for p in relevant
                )
            ),
        }
    return out


def pixel_delta(a, b):
    if len(a) != len(b) or len(a) % 3:
        raise ValueError("Incompatible RGB arrays")
    return sum(a[i : i + 3] != b[i : i + 3] for i in range(0, len(a), 3))


def run(vault, output):
    pairs, cards = load_pairs(vault)
    historical, native_tasks = historical_native_pairs(vault, pairs)
    previous = previous_pixels(vault)
    pixel_dir = vault / SELECTOR / "pixel_recheck"
    summary = read(pixel_dir / "summary.public.json")
    previous.update(
        checked(pixel_dir / "verdicts.private.json", summary["verdicts_sha256"])
    )
    if any(previous.get(key) != "clean" for key in cards):
        raise ValueError("A compared result lacks confirmed frozen text evidence")
    output.mkdir(parents=True, exist_ok=False)
    frames, rgb, runtime = render.capture(list(cards.values()), output)
    summary_source = next(k for k in PIXEL_PINS if k.endswith("/summary.private.json"))
    if (
        runtime
        != checked(vault / summary_source, PIXEL_PINS[summary_source])["runtime"]
    ):
        raise ValueError(
            "Edge runtime changed since the original development measurement"
        )
    screenshots = output / "frames"
    screenshots.mkdir()
    frame_index, pixels = {}, {}
    for (key, card), frame, raw in zip(cards.items(), frames, rgb, strict=True):
        if tuple(frame["canvas"]) != web.SIZES[card["size"]]:
            raise ValueError("Rendered size differs from the frozen request")
        png = frame.pop("png")
        path = screenshots / (key.replace(":", "_") + ".png")
        path.write_bytes(png)
        for leaf in frame["leaves"]:
            if leaf["role"] == "Text":
                leaf["text_clipped"] = (
                    False  # separately verified prior same native artifact
                )
            del leaf["text"]  # geometry receipts do not need to contain source values
        frame_index[key] = {
            **frame,
            "png_sha256": sha256(png).hexdigest(),
            "rgb_sha256": sha256(raw).hexdigest(),
        }
        pixels[key] = raw
    geometry = []
    for pair in pairs:
        left, right = (pair[key] for key in ("left_key", "right_key"))
        pair["different_pixels"] = pixel_delta(pixels[left], pixels[right])
        pair["total_pixels"] = len(pixels[left]) // 3
        pair["historical_native_captured"] = pair["task_id"] in native_tasks
        geometry.append(
            {
                "task_id": pair["task_id"],
                "left": frame_index[left],
                "right": frame_index[right],
            }
        )
    save_once(output / "pairs.private.json", pairs)
    save_once(output / "frames.private.json", frame_index)
    result = {
        "scope": "Frozen L5c left and original L6 right, common technical passes only; full offline Blink first frame including card colors and button captions",
        "registered_tasks": 92,
        "unique_artifacts_rendered": len(cards),
        "browser_runtime": runtime["product"],
        "renderer_sha256": web.RENDERER_SHA256,
        "same_artifact_repeat_pixels_equal": True,
        "capture_origin_css_px": [20, 20],
        "historical_native": historical,
        "table": summarize_pixels(pairs),
        "geometry": metrics.summarize_pairs(geometry),
        "source_sha256": {
            "selector_completion": SELECTOR_TERMINAL,
            "selector_registration": SELECTOR_REG,
            "independent_l6_replay": WIDTH_RECEIPTS,
            "browser_ink_summary": PIXEL_PINS[summary_source],
            "pairs": sha256((output / "pairs.private.json").read_bytes()).hexdigest(),
            "frames": sha256((output / "frames.private.json").read_bytes()).hexdigest(),
        },
    }
    save_once(output / "comparison.public.json", result)
    print(json.dumps(result["table"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault:
        parser.error("Use a fresh private output directory under the evidence vault")
    run(vault, out)
