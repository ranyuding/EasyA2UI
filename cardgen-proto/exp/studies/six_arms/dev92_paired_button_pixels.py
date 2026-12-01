"""Measure complete visible button captions on paired DEV92 first frames."""

import argparse
import hashlib
import json
import os
import runpy
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from .button_pixel_frames import ELLIPSIS, capture, locate, pixels
from .dev92_native_button_labels import ARCHIVES, PAIRED
from .dev92_visual_native import HELPER_SHA256, SIZES
from .dev92_visual_native_followup import FIRST_FRAME_HELPER, HOST_PLAN, PRIOR_PROBE
from .dev92_visual_pairs import SELECTOR_TERMINAL, checked, load_pairs, read
from .emit_fidelity import json_key
from .native_compatibility import normalize
from .packing_projection.dev8_capacity_bounds import save_once, verified

ARMS = ("L5c", "L6")
ARCHIVE = f"{PAIRED}/native_compatibility_combined/comparison.public.json"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def buttons(raw):
    updates = [json.loads(line) for line in raw.splitlines() if line.strip()]
    (graph,) = (r["updateComponents"] for r in updates if "updateComponents" in r)
    result = {}
    for button in graph["components"]:
        if button["component"] != "Button":
            continue
        label = button["label"]
        key = json_key([label, button["onClick"]])
        if (
            not isinstance(label, str)
            or not label
            or ELLIPSIS.search(label)
            or key in result
        ):
            raise ValueError("Button does not have a unique full label and action")
        result[key] = button
    return result


def roster(vault):
    pairs, cards = load_pairs(vault)
    matched, frames = [], {}
    for pair in pairs:
        raw = {
            arm: cards[pair[f"{side}_key"]]["a2ui"]
            for arm, side in zip(ARMS, ("left", "right"), strict=True)
        }
        reference = {arm: buttons(source) for arm, source in raw.items()}
        if reference["L5c"].keys() != reference["L6"].keys():
            raise ValueError(
                "The layout arms differ in button content or action payload"
            )
        if not reference["L5c"]:
            continue
        vp = list(SIZES[pair["size"]])
        row = {
            "task": pair["task_id"],
            "size": pair["size"],
            "content_sha256": pair["content_sha256"],
            "sources": {},
            "button_count": len(reference["L5c"]),
        }
        for arm in ARMS[:: 1 if len(matched) % 2 == 0 else -1]:
            wire, _ = normalize(raw[arm], row_alignment="intent", dot_bindings=True)
            if reference[arm] != buttons(wire):
                raise ValueError("Wire normalization changed a button")
            digest = sha(wire)
            row["sources"][arm] = {"wire": digest, "original": sha(raw[arm])}
            if digest in frames and frames[digest]["vp"] != vp:
                raise ValueError("Matched wire used for different viewports")
            frames.setdefault(
                digest, {"wire": wire, "vp": vp, "task": row["task"], "arm": arm}
            )
        matched.append(row)
    if (len(matched), sum(r["button_count"] for r in matched), len(frames)) != (
        9,
        12,
        11,
    ):
        raise ValueError("The paired development cohort changed")
    return matched, frames


def sealed_archive(vault, frames, host):
    summary = checked(vault / ARCHIVE, ARCHIVES[ARCHIVE])
    files = sorted((vault / ARCHIVE).parent.glob("frame-*/receipt.json"))
    seals = set(summary["receipt_sha256"])
    reused = {}
    for file in files:
        seal = sha(file.read_bytes())
        if seal not in seals:
            raise ValueError("Unregistered native receipt")
        rec = checked(file, seal)
        digest = rec["input_sha256"]
        if (
            digest in frames
            and rec["host"] == host
            and rec["vp"] == frames[digest]["vp"]
        ):
            reused[digest] = (file, seal)
    if len(reused) != 4:
        raise ValueError("The verified archive changed")
    return reused


def observe_frame(vault, proof, seal, digest, frame, host, crops):
    rec = checked(proof, seal)
    card, bounds, controls, error = capture(
        {
            "receipt": proof,
            "receipt_sha256": seal,
            "artifact_sha256": digest,
            "task": rec["task"],
            "arm": rec["arm"],
        },
        vault,
    )
    if (
        error
        or rec["host"] != host
        or rec["vp"] != frame["vp"]
        or rec["clicks"] != 0
        or rec["foreground"]["window"].split()[0] != host["window_name"]
        or rec["terminal"]["state"] not in {"READY", "READY_WITH_WARNINGS"}
        or controls["a2ui_capture_root"][0]["hostWindowId"]
        != rec["foreground"]["windowId"]
    ):
        raise ValueError("Expected a verified frame and matching foreground tree")
    rows = {}
    for key, button in buttons(frame["wire"]).items():
        native = controls.get(button["id"], [])
        state, rect = locate(native, bounds)
        crop = None
        if rect is not None:
            crop, tile = pixels(card, rect, bounds)
            image = crops / f"{crop}.png"
            if not image.exists():
                with image.open("xb") as handle:
                    tile.save(handle, format="PNG")
        rows[key] = {
            "crop": crop,
            "state": state,
            "label": button["label"],
            "tree_text_match": len(native) == 1
            and native[0].get("text") == button["label"],
            "width_vp": button.get("styles", {}).get("width"),
        }
    return rows


def collect(vault, out, *, do_capture):
    cases, frames = roster(vault)
    helper = vault / "dev8_commercial_native_20261130/collect.py"
    verified(helper, FIRST_FRAME_HELPER)
    verified(vault / "layout_4arm_dev10_20261130/visual/collect.py", PRIOR_PROBE)
    probe = runpy.run_path(str(helper))
    cap, prior = probe["cap"], probe["prior"]
    verified(Path(cap.__file__), HELPER_SHA256)
    host = checked(probe["FORMAL"], HOST_PLAN)["host"]
    reused = sealed_archive(vault, frames, host)
    out.mkdir(exist_ok=True)
    crops = out / "blind-crops"
    crops.mkdir(exist_ok=True)
    save_once(
        out / "registration.private.json",
        {
            "cases": cases,
            "host": host,
            "capture_helper_sha256": HELPER_SHA256,
            "prior_archive_sha256": ARCHIVES[ARCHIVE],
            "reused": {k: v[1] for k, v in reused.items()},
            "order": list(frames),
            "selector_terminal_sha256": SELECTOR_TERMINAL,
        },
    )
    os.environ["GENUI_ROOT"] = str(prior["GENUI"])
    device = cap.Device(
        SimpleNamespace(
            hdc="hdc", **{k: host[k] for k in ("serial", "bundle", "window_name")}
        )
    )
    lock = Path(tempfile.gettempdir()) / (
        "fixed-layout-device-" + sha(device.serial.encode())
    )
    lock.mkdir(exist_ok=True)
    new_frames = [digest for digest in frames if digest not in reused]
    observations, receipts = {}, {}
    with cap.single_writer(out), cap.single_writer(lock):
        if do_capture and (device.info() != host or not prior["focused"](device)):
            raise ValueError("The registered device is not ready")
        for index, (digest, frame) in enumerate(frames.items(), 1):
            if digest in reused:
                proof, seal = reused[digest]
            else:
                folder = out / f"frame-{new_frames.index(digest) + 1:02d}"
                proof = folder / "receipt.json"
                if not proof.exists():
                    if not do_capture or folder.exists():
                        raise ValueError("Missing native frame or prior interruption")
                    prior["focused"](device)
                    source = out / f"{digest}.jsonl"
                    if not source.exists():
                        with source.open("xb") as stream:
                            stream.write(frame["wire"])
                    verified(source, digest)
                    folder.mkdir()
                    rec = {
                        "task": frame["task"],
                        "arm": frame["arm"],
                        "input_sha256": digest,
                        "vp": frame["vp"],
                        "host": host,
                        "clicks": 0,
                        "capture_helper_sha256": HELPER_SHA256,
                    }
                    try:
                        cap.capture(device, source, frame["vp"], folder, rec)
                        if (
                            rec.get("tree_error")
                            or device.focused() != rec["foreground"]
                        ):
                            raise ValueError(
                                "The foreground changed or the native tree was missing"
                            )
                        rec["tree_sha256"] = prior["sha"](folder / "native-layout.json")
                        save_once(proof, rec)
                    except Exception as exc:
                        save_once(
                            folder / "interrupted.private.json",
                            {"class": type(exc).__name__, "receipt": rec},
                        )
                        raise
                seal = sha(proof.read_bytes())
            receipts[digest] = seal
            observations[digest] = observe_frame(
                vault, proof, seal, digest, frame, host, crops
            )
            print(f"Verified native button frame {index}/{len(frames)}", flush=True)
        if do_capture and device.info() != host:
            raise ValueError("The device changed during capture")
    save_once(
        out / "observations.private.json",
        {"wire_frames": observations, "receipt_hashes": receipts},
    )


def summarize(out):
    reg = read(out / "registration.private.json")
    obs = read(out / "observations.private.json")["wire_frames"]
    transcripts = read(out / "transcriptions.private.json")
    ocr = read(out / "ocr.private.json")
    crops = {r["crop"] for rows in obs.values() for r in rows.values() if r["crop"]}
    if set(transcripts) != crops or set(ocr) != crops:
        raise ValueError("Expected two readings for every distinct RGB crop")
    for crop in crops:
        with Image.open(out / "blind-crops" / f"{crop}.png") as image:
            rgb = image.convert("RGB")
            box = (0, 0, *rgb.size)
            if pixels(rgb, box, box)[0] != crop:
                raise ValueError("RGB crop changed after the visual reading")

    def verdict(row):
        text = transcripts.get(row["crop"], "")
        if text == row["label"]:
            return "complete"
        ellipsis = ELLIPSIS.search(text)
        if (
            ellipsis
            and ellipsis.end() == len(text)
            and row["label"].startswith(text[: ellipsis.start()])
        ):
            return "ellipsis"
        return "unknown" if row["state"] == "cropped" else row["state"]

    case_counts, button_counts, tree_text = Counter(), Counter(), Counter()
    pairs, width_differences = [], []
    ocr_matches = set()
    observed_cropped = set()
    for case in reg["cases"]:
        left, right = (obs[case["sources"][arm]["wire"]] for arm in ARMS)
        if left.keys() != right.keys() or len(left) != case["button_count"]:
            raise ValueError("Missing button in the paired evidence")
        counts = {arm: Counter() for arm in ARMS}
        for k, row in left.items():
            b = right[k]
            results = (verdict(row), verdict(b))
            button_counts["/".join(results)] += 1
            if row["width_vp"] != b["width_vp"]:
                width_differences.append(
                    {"widths_vp": [row["width_vp"], b["width_vp"]], "results": results}
                )
            for arm, source, state in zip(ARMS, (row, b), results, strict=True):
                tree_text[arm] += source["tree_text_match"]
                counts[arm][state] += 1
                crop = source["crop"]
                if crop and "".join(ocr[crop].split()) == "".join(
                    source["label"].split()
                ):
                    ocr_matches.add(crop)
                if state == "ellipsis":
                    observed_cropped.add(crop)
        quality = (
            "all_complete"
            if c["complete"] == case["button_count"]
            else "visible_ellipsis"
            if c["ellipsis"]
            else "inconclusive"
            for c in counts.values()
        )
        case_counts["/".join(quality)] += 1
        pairs.append(
            {
                "size": case["size"],
                "buttons_per_arm": case["button_count"],
                "by_arm": counts,
            }
        )
    result = {
        "scope": "Post-hoc fixed-content comparison of visible first-frame button captions on nine DEV92 cases with technical success in both arms. Identical normalized wires at a common viewport reuse a capture.",
        "arms_in_pair_order": ARMS,
        "cases": len(pairs),
        "matched_buttons": sum(button_counts.values()),
        "identical_wire_pairs": sum(
            c["sources"]["L5c"]["wire"] == c["sources"]["L6"]["wire"]
            for c in reg["cases"]
        ),
        "distinct_wire_pairs": len(
            {tuple(c["sources"][a]["wire"] for a in ARMS) for c in reg["cases"]}
        ),
        "case_results": dict(case_counts),
        "matched_button_results": dict(button_counts),
        "exact_accessibility_tree_text_by_arm": dict(tree_text),
        "distinct_frames": len(obs),
        "reused_frames": len(reg["reused"]),
        "new_frames": len(obs) - len(reg["reused"]),
        "distinct_button_rgb_crops": len(crops),
        "distinct_crops_with_ocr_full_match": len(ocr_matches),
        "distinct_crops_with_visible_ellipsis": len(observed_cropped),
        "width_differences": width_differences,
        "case_breakdown": pairs,
        "visual_method": "Codex transcription before joining to labels and arms. A separate pass over the original anonymized crops ran Windows zh-Hans-CN OCR and independently checked the OCR-uncertain images for visible ellipses. No independent human scoring. No timing, dynamic-update or full-card preference claim.",
        "device": {k: reg["host"][k] for k in ("rom", "bundle", "window_name")},
        "model_generation_calls": 0,
        "action_clicks": 0,
        "evidence_sha256": {
            k: sha((out / f"{k}.private.json").read_bytes())
            for k in ("registration", "observations", "transcriptions", "ocr")
        },
    }
    save_once(out / "summary.public.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("stage", choices=("capture", "verify", "summarize"))
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault:
        parser.error("Output must be directly under the private vault")
    if args.stage == "summarize":
        summarize(out)
    else:
        collect(vault, out, do_capture=args.stage == "capture")
