"""Corroborate formal button captions with masked pixels and local OCR."""

import argparse
import json
import unicodedata
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw

from . import button_pixel_census as census
from . import formal_arm_content_yield as content
from . import formal_content_button_exact as exact
from .button_pixel_frames import ELLIPSIS, pixels
from .formal_reference_cost import encode
from .packing_projection.dev8_capacity_bounds import save_once, verified

FOCUS_ARMS = ("L5", "L6")
CHECKPOINT = "after_common_repair"


def canonical(text):
    return "".join(unicodedata.normalize("NFC", text).split())


def ocr_outcome(lines, expected):
    actual, expected = canonical("".join(lines)), canonical(expected)
    if not actual:
        return "blank"
    if actual == expected:
        return "full_match"
    mark = ELLIPSIS.search(actual)
    prefix = actual[: mark.start()] if mark and mark.end() == len(actual) else actual
    if prefix and prefix != expected and expected.startswith(prefix):
        return "ellipsis_with_prefix" if prefix != actual else "prefix_without_marker"
    return "other"


def frozen_inputs(batch, vault, path):
    formal_content, formal_captions, _ = (
        json.loads(verified(exact.TABLES / file, digest))
        for file, digest in exact.margins.PINS.items()
    )
    rows, roster, artifacts = content.score_checkpoints(batch, vault)
    if content.report(rows, roster) != formal_content:
        raise ValueError("Content scores differ from their published registration")
    captions = exact.caption_states(batch, formal_captions)
    joint = exact.join(rows, roster, artifacts, captions)
    published = json.loads(
        (exact.TABLES / "formal_content_button_exact.json").read_bytes()
    )
    digest = sha256(
        encode(
            [
                {
                    "task": t,
                    "arm": a,
                    "phase": p,
                    "artifact_sha256": artifacts[t, a, p],
                    **joint[t, a, p],
                }
                for t, a, p in sorted(joint)
            ]
        )
    ).hexdigest()
    if digest != published["private_seat_decisions_sha256"]:
        raise ValueError("Joint decisions no longer match the published hash")
    button_rows, historical_votes = (
        [
            json.loads(line)
            for line in verified(
                batch / exact.INPUTS[file], formal_captions["source_sha256"][file]
            ).splitlines()
            if line.strip()
        ]
        for file in ("buttons", "first_read")
    )
    ocr = json.loads(path.read_bytes())
    if ocr["language"] != "zh-Hans-CN":
        raise ValueError("Unexpected offline recognizer")
    entries = census.indexed(ocr["rows"], ("id",))
    registered = defaultdict(set)
    for row in button_rows:
        if row["state"] == "cropped":
            registered[row["blind_id"]].add(row["rgb_sha256"])
    if set(registered) != {i for (i,) in entries}:
        raise ValueError("OCR roster differs from the original masked inventory")
    images = batch / exact.CENSUS / "inventory/blind/crops"
    for alias, signatures in registered.items():
        item = entries[alias,]
        png = images / f"{alias}.png"
        verified(png, item["png_sha256"])
        with Image.open(png) as image:
            rgb = image.convert("RGB")
            rect = (0, 0, *rgb.size)
            if (
                signatures != {pixels(rgb, rect, rect)[0]}
                or list(rgb.size) != item["size"]
            ):
                raise ValueError(
                    "Masked crop pixels do not match the sealed button record"
                )

    observed = defaultdict(set)
    for row in button_rows:
        if row["state"] == "cropped":
            alias = row["blind_id"]
            observed[alias].add(
                ocr_outcome(entries[alias,]["lines"], row["source_label"])
            )
    methods = {
        alias: next(iter(states)) if len(states) == 1 else "mixed_targets"
        for alias, states in observed.items()
    }
    recorded = {row["blind_id"]: row["verdict"] for row in historical_votes}
    focus = {
        (task, arm, phase): []
        for (task, arm, phase), row in joint.items()
        if phase == CHECKPOINT and arm in FOCUS_ARMS and row["content"] == "pass"
    }
    for row in button_rows:
        key = row["task"], row["arm"], row["checkpoint"]
        if key in focus:
            alias = row["blind_id"]
            if (
                alias not in methods
                or row["source_label_ellipsis"]
                or row["source_label"] != row["native_text"]
            ):
                raise ValueError(
                    "The focused button lacks a valid masked crop or source match"
                )
            focus[key].append(alias)
    return roster, joint, focus, images, methods, recorded, ocr["os"], digest


def make_packets(out, aliases, images):
    group_size = 12
    for start in range(0, len(aliases), group_size):
        group = aliases[start : start + group_size]
        cell_w, cell_h = 470, 132
        sheet = Image.new(
            "RGB", (cell_w * 2, cell_h * ((len(group) + 1) // 2)), "#ffffff"
        )
        draw = ImageDraw.Draw(sheet)
        for n, alias in enumerate(group):
            col, row = (n % 2) * cell_w, (n // 2) * cell_h
            draw.text((col + 10, row + 5), f"{start + n + 1:02d}", fill="#101010")
            with Image.open(images / f"{alias}.png") as image:
                card = image.convert("RGB")
            card.thumbnail((cell_w - 20, cell_h - 29))
            sheet.paste(card, (col + 10, row + 22))
        png = out / f"masked-page-{start // group_size + 1:02d}.png"
        if not png.exists():
            with png.open("xb") as handle:
                sheet.save(handle, format="PNG")
        else:
            with Image.open(png) as previous:
                if (
                    previous.size != sheet.size
                    or previous.convert("RGB").tobytes() != sheet.tobytes()
                ):
                    raise ValueError("The frozen visual packet changed")


def compare(roster, joint, focus, votes):
    rows = []
    for task, meta in roster.items():
        row = {"task": task, "family": meta["family"]}
        for arm in FOCUS_ARMS:
            key = task, arm, CHECKPOINT
            current = joint[key]["joint"]
            if focus.get(key):
                values = {votes[alias] for alias in focus[key]}
                current = (
                    "fail"
                    if "ellipsis" in values
                    else "pass"
                    if values == {"clear"}
                    else "missing"
                )
            row[arm] = {"joint": current}
        rows.append(row)
    return {
        "arm_states": {
            a: dict(Counter(row[a]["joint"] for row in rows)) for a in FOCUS_ARMS
        },
        "paired": content.compare(rows, earlier="L6", later="L5"),
    }


def run(batch, vault, out, *, prepare):
    if not batch.is_relative_to(vault) or out.parent != vault:
        raise ValueError("Expected a separate output and frozen batch in custody")
    receipt = out / "ocr.private.json"
    roster, joint, focus, images, methods, recorded, os, digest = frozen_inputs(
        batch, vault, receipt
    )
    aliases = sorted({alias for values in focus.values() for alias in values})
    registration = out / "registration.private.json"
    save_once(
        registration,
        {
            "aliases_in_display_order": aliases,
            "joint_sha256": digest,
            "ocr_sha256": sha256(receipt.read_bytes()).hexdigest(),
        },
    )
    make_packets(out, aliases, images)
    if prepare:
        print(
            f"Prepared {len(aliases)} masked crops for an independent tail-ellipsis reading"
        )
        return
    read_path = out / "visual_read.private.json"
    readings = json.loads(read_path.read_bytes())
    if (
        set(readings) != {str(n) for n in range(1, len(aliases) + 1)}
        or not set(readings.values()) <= census.VOTES
    ):
        raise ValueError("The visual reading must cover every masked crop exactly once")
    visual = {alias: readings[str(n)] for n, alias in enumerate(aliases, 1)}
    agreed = {
        i: "clear"
        if visual[i] == recorded[i] == "no_ellipsis"
        else "ellipsis"
        if visual[i] == recorded[i] == "ellipsis"
        else "unknown"
        for i in aliases
    }
    ocr_only = {
        i: "clear"
        if methods[i] == "full_match"
        else "ellipsis"
        if methods[i] == "ellipsis_with_prefix"
        else "unknown"
        for i in aliases
    }
    counts = Counter((recorded[i], methods[i]) for i in methods)
    public = {
        "scope": "Independent local OCR on all historical anonymous RGB button crops. The masked visual corroboration covers every emitted button in formal L5 and L6 terminal seats already passing the technical-content check. No raw requests, answers, task IDs or transcripts are exported.",
        "ocr": {
            "engine": "Windows.Media.Ocr zh-Hans-CN",
            "os": os,
            "original_rgb_crops": len(methods),
            "source_and_ocr_comparison": {
                f"{a}/{b}": n for (a, b), n in sorted(counts.items())
            },
        },
        "focused": {
            "distinct_crops": len(aliases),
            "seats_with_emitted_buttons": {
                a: sum(bool(ids) for (_, arm, _), ids in focus.items() if arm == a)
                for a in FOCUS_ARMS
            },
            "visual_agreement": dict(
                Counter(f"{recorded[i]}/{visual[i]}" for i in aliases)
            ),
            "focus_ocr_confirmation": dict(Counter(methods[i] for i in aliases)),
        },
        "original_visual_plus_masked_visual": compare(roster, joint, focus, agreed),
        "offline_ocr_only_on_focused_seats": compare(roster, joint, focus, ocr_only),
        "interpretation": "Exact OCR matches support full visible labels. Only an explicit tail marker with a matching proper prefix supports ellipsis by OCR alone. Other transcripts are unresolved. In the focused sensitivities, pass without an emitted button and decisions outside the focus retain their earlier states. Missingness bounds conservatively allow every unresolved seat to vary independently even when identical RGB crops are reused.",
        "new_generation_model_calls": 0,
        "new_device_runs": 0,
        "source_sha256": {
            "private_joint": digest,
            "ocr_transcript": sha256(receipt.read_bytes()).hexdigest(),
            "masked_packet_registration": sha256(registration.read_bytes()).hexdigest(),
            "visual_read": sha256(read_path.read_bytes()).hexdigest(),
        },
    }
    save_once(out / "summary.public.json", public)
    print(json.dumps(public))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    run(
        args.batch.resolve(),
        args.vault.resolve(),
        args.out.resolve(),
        prepare=args.prepare,
    )
