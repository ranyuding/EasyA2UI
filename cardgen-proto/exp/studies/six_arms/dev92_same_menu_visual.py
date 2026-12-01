"""Measure frozen DEV92 same-menu selections with different native bytes in one renderer."""

import argparse
import json
import socket
from collections import Counter
from hashlib import sha256
from ipaddress import ip_address
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from . import dev92_visual_metrics as metrics
from . import dev92_visual_render as render
from . import web_geometry_browser as web
from .dev92_visual_pairs import SELECTOR, pixel_delta, summarize_pixels
from .dev92_width_pixels import PIXEL_PINS
from .packing_projection.dev8_capacity_bounds import save_once, verified

CHOICES = "dev92_same_menu_choice_20261201"
CHOICES_SHA = "bdd4287e7737c26f6ae5f37b66b7610dcb8bda94efa8c6d9b7c2428bbaf1e97c"
SUMMARY = next(k for k in PIXEL_PINS if k.endswith("/summary.private.json"))


def craft_pairs(vault, reference):
    """Use only verified private selection and exact existing bytes. No prompts are read."""
    choices = vault / CHOICES
    base = vault / "layout_4arm_dev92_20261201"
    rows = json.loads(verified(choices / "choices.private.json", CHOICES_SHA))
    if len(rows) != len({r["task_id"] for r in rows}) or len(rows) != 92:
        raise ValueError("The sealed selection roster is incomplete")
    index = json.loads(
        verified(
            vault / "dev92_offline_web_geometry_20261201/seat_index.private.json",
            reference["source_index"],
        )
    )
    originals = {row["key"]: row["source"] for row in index if row["key"]}
    folders = {
        "expanded": vault / SELECTOR,
        "prior_extension": base / "posthoc_titled_peers_bc/output",
        "original": base / "runner/output",
    }

    pairs, cards = [], {}
    same = 0
    for row in rows:
        if row["program_verdict"] != "pass" or row["archived_verdict"] != "pass":
            continue
        a, b = row["program_sha256"], row["archived_sha256"]
        if a == b:
            same += 1
            continue
        task, size = row["task_id"], row["size"]
        left, right = f"{size}:{a}", f"{size}:{b}"
        if (
            row.get("program_text_audit", row["program_text_ink"]) != "clean"
            or row["archived_text_ink"] != "clean"
        ):
            raise ValueError("This pair lacks exact prior Text clipping evidence")
        if "program_artifact_ref" in row:
            p_root, first = choices, choices / row["program_artifact_ref"]
        else:
            p_root, first = base, base / originals[left]
        m_root = folders[row["lineage"]]
        chosen = m_root / "cases" / task / "L5c/native.jsonl"
        for key, digest, path, custody in (
            (left, a, first, p_root),
            (right, b, chosen, m_root),
        ):
            if not path.resolve().is_relative_to(custody):
                raise ValueError(
                    "Artifact path escaped the registered custody directory"
                )
            raw = verified(path, digest)
            cards.setdefault(key, {"key": key, "size": size, "a2ui": raw})
        pairs.append(
            {
                "task_id": task,
                "size": size,
                "content_sha256": row["content_sha256"],
                "left_sha256": a,
                "right_sha256": b,
                "left_key": left,
                "right_key": right,
            }
        )
    if same != 29 or Counter(r["size"] for r in pairs) != {"2x2": 14, "2x4": 2}:
        raise ValueError(
            "The changed-byte visual cohort differs from the sealed comparison"
        )
    return pairs, list(cards.values()), same


def row_bands(leaves):
    """Record side-by-side Text pairs with ≥50% overlap of the shorter vertical box."""
    flags = set()
    for (a, l), (b, r) in combinations(sorted(leaves.items()), 2):
        x1, y1, right1, bottom1 = metrics.rectangle(l)
        x2, y2, right2, bottom2 = metrics.rectangle(r)
        small_height = min(bottom1 - y1, bottom2 - y2)
        if (
            (right1 <= x2 or right2 <= x1)
            and small_height > 0
            and (min(bottom1, bottom2) - max(y1, y2) >= small_height / 2)
        ):
            flags.add((a, b))
    return flags


def compare_visible(program, model):
    sides = [f["leaves"] for f in (program, model)]
    if Counter((l["role"], l["text"]) for l in sides[0]) != Counter(
        (r["role"], r["text"]) for r in sides[1]
    ):
        raise ValueError(
            "Paired visible leaf inventories differ despite a shared input"
        )
    a, b = (metrics.measure(frame) for frame in (program, model))
    out = {}
    for role in ("Text", "Button"):
        left, right = ([leaf for leaf in s if leaf["role"] == role] for s in sides)
        left_keys, right_keys = (
            {x["text"]: x for x in leaves} for leaves in (left, right)
        )
        unambiguous = len(left_keys) == len(right_keys) == len(left)
        tag = role.lower()
        out[f"{tag}_leaves"] = len(left)
        out[f"{tag}_content_match_unambiguous"] = unambiguous
        out[f"{tag}_box_changes"] = (
            sum(left_keys[k]["box"] != right_keys[k]["box"] for k in left_keys)
            if unambiguous
            else None
        )
        if role == "Text":
            row_band_changes = (
                len(row_bands(left_keys) ^ row_bands(right_keys))
                if unambiguous
                else None
            )
            out["text_side_by_side_relations_changed"] = row_band_changes
            has_lines = (
                bool(left)
                and unambiguous
                and all(
                    type(leaf["lines"]) is int and leaf["lines"] > 0
                    for leaf in (*left, *right)
                )
            )
            out["text_leaves_with_line_count_change"] = (
                sum(left_keys[k]["lines"] != right_keys[k]["lines"] for k in left_keys)
                if has_lines
                else None
            )
    for feature in (
        "leaves_outside_canvas",
        "overlapping_button_pairs",
        "extra_text_lines",
        "minimum_button_width",
        "minimum_button_height",
    ):
        out[feature] = [a[feature], b[feature]]
    return out


def summarize_geometry(rows):
    result = {}
    for size in ("all", "2x2", "2x4"):
        cohort = [r["geometry"] for r in rows if size == "all" or r["size"] == size]
        metrics = {}
        for k in (
            "text_box_changes",
            "text_side_by_side_relations_changed",
            "text_leaves_with_line_count_change",
            "button_box_changes",
        ):
            role = "button" if k.startswith("button") else "text"
            measured = [
                r[k] for r in cohort if r[f"{role}_leaves"] and r[k] is not None
            ]
            metrics[k] = {
                "cases_measured": len(measured),
                "cases_changed": sum(x > 0 for x in measured),
                "changed_leaves_or_relations": sum(measured),
            }
        extrema = {}
        for k in (
            "leaves_outside_canvas",
            "overlapping_button_pairs",
            "extra_text_lines",
            "minimum_button_width",
            "minimum_button_height",
        ):
            observed = [r[k] for r in cohort]
            complete = [(a, b) for a, b in observed if a is not None and b is not None]
            extrema[k] = {
                "cases_measured": len(complete),
                "program_positive": sum(a > 0 for a, _ in complete),
                "model_positive": sum(b > 0 for _, b in complete),
                "model_lower": sum(b < a for a, b in complete),
                "equal": sum(a == b for a, b in complete),
                "model_higher": sum(b > a for a, b in complete),
            }
        result[size] = {
            "cases": len(cohort),
            "with_button": sum(bool(r["button_leaves"]) for r in cohort),
            "visible_text_multiset_mismatches": 0,
            **metrics,
            **extrema,
        }
    return result


def run(vault, out):
    reference = json.loads(verified(vault / SUMMARY, PIXEL_PINS[SUMMARY]))
    pairs, cards, identical = craft_pairs(vault, reference)
    out.mkdir(exist_ok=False)
    connect = socket.socket.connect

    def local_connect(sock, address):
        if not isinstance(address, tuple) or not ip_address(address[0]).is_loopback:
            raise AssertionError("Renderer attempted non-loopback connection")
        return connect(sock, address)

    with patch.object(socket.socket, "connect", local_connect):
        frames, pixels, runtime = render.capture(cards, out)
    if runtime != reference["runtime"]:
        raise ValueError("Pinned browser runtime changed")
    observed, receipts = {}, {}
    for card, frame, rgb in zip(cards, frames, pixels, strict=True):
        if tuple(frame["canvas"]) != web.SIZES[card["size"]]:
            raise ValueError("Logical viewport changed")
        key = card["key"]
        observed[key] = (frame, rgb)
        receipts[key] = {
            "canvas": frame["canvas"],
            "png_sha256": sha256(frame["png"]).hexdigest(),
            "rgb_sha256": sha256(rgb).hexdigest(),
            "leaves": [
                {k: v for k, v in leaf.items() if k != "text"}
                for leaf in frame["leaves"]
            ],
        }
    for row in pairs:
        (left, a), (right, b) = (observed[row[k]] for k in ("left_key", "right_key"))
        row["different_pixels"] = pixel_delta(a, b)
        row["total_pixels"] = len(a) // 3
        row["geometry"] = compare_visible(left, right)
    save_once(out / "pairs.private.json", pairs)
    save_once(out / "frames.private.json", receipts)
    result = {
        "scope": "The 16 distinct-native-byte pairs from 45 common-pass DEV92 cases. Identical frozen content and legal L5c menus. Left is program-first, right archived model choice. Objective Blink first-frame measurements only.",
        "both_pass_total": 45,
        "excluded_identical_native_bytes": identical,
        "unique_artifacts_rendered": len(cards),
        "browser_runtime": runtime["product"],
        "capture_origin_css_px": [20, 20],
        "same_artifact_repeat_pixels_equal": True,
        "table": summarize_pixels(pairs),
        "geometry": summarize_geometry(pairs),
        "grouping_rule": "Two nonoverlapping-horizontal Text boxes share a band when their vertical overlap is at least half the shorter box. Pairs with duplicate same-role leaf strings are unmeasured for per-leaf alignment; only Text leaf line counts with a rendered positive DOM line count are compared.",
        "button_scope": "Visible DOM control bounds only. No judgment of button text clipping, touch targets, action behavior, native frames or design preference.",
        "new_provider_calls": 0,
        "new_device_runs": 0,
        "source_sha256": {
            "selection": CHOICES_SHA,
            "reference_browser": PIXEL_PINS[SUMMARY],
            "reference_artifacts": reference["source_index"],
            "renderer": web.RENDERER_SHA256,
            "pairs": sha256((out / "pairs.private.json").read_bytes()).hexdigest(),
            "frames": sha256((out / "frames.private.json").read_bytes()).hexdigest(),
        },
    }
    save_once(out / "summary.public.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault or out.exists():
        parser.error("Use a new directory directly under evidence custody")
    report = run(vault, out)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
