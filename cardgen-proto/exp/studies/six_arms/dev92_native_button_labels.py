"""Recount visible DEV92 button ellipses from already captured first frames."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from PIL import ImageFont

from .button_pixel_frames import ELLIPSIS, capture, locate, pixels
from .packing_projection.dev8_capacity_bounds import REGULAR, save_once, verified

PAIRED = "dev92_selector_paired_visual_v2_20261201"
READABILITY = "dev92_reference_readability_20261201/native_followup"
ARCHIVES = {
    f"{PAIRED}/native_followup/summary.public.json": "e81337d2996cb6f8d85af75f40326b284ba26e0e1570895e2f7a405d459e0022",
    f"{PAIRED}/native_compatibility/comparison.public.json": "6159befb91d971f4bd55fe0139b7130271811ae0fd4d09d70078fb5b31d70d0c",
    f"{PAIRED}/native_compatibility_combined/comparison.public.json": "9cf1ed0cd43fb85e483cbad90b09e426995e8d4db6c8caff07fb191a44d070b7",
    f"{READABILITY}/audit.private.json": "dc20ee0eb4e4332e68536da31fc095401f4d41d61347ee930d15a7502813089d",
}

# Single visual reading of each distinct crop, with the expected labels visible to
# the reader. This is an observation list, not a model or font-based classifier.
ELLIPSIS_CROPS = frozenset(
    {
        "74f873690a9f050c9a237ca693650f26bed86a4ab1cecdb453642bf1cdd6915d",
        "0acae00427fc02f0871da8b552d280b96acf7037156b7fdc0868ec37891f8dd7",
        "c4b58a652208bd61cd4c86a5f0ca6e7d31725502094ce410a93e76a789744a94",
        "72e98e4760c75b14daca8572836c0b9e1223925bc112d3d9c604471d282825a6",
        "223a71edcef1ccda71fd5ae496ab3ab43eb7fc5dfe2df0fd5c85b80988ca2d7d",
        "441b0efea09f5e1e0ef3c9fb11c2d68fb12fdcc80cc2ecb4d77aaa9600389399",
        "3873a3bf8f6c61a6863145c325469ef1df301aee92fd11a3e1c2f299085180ba",
    }
)
CLEAR_CROPS = frozenset(
    {
        "56908c666d34dcff959d05a51e30073997cf6dc178acd8e84691a79475ac79a5",
        "58dae3296ba27207a592bfcca50acb17c36cb7fccf2314ca4e58cf4125ff3992",
        "39131543371061868be7026bbad514478969c6de2fc3516486e1266ac806d292",
        "2368c451646df2599bdecbcb329b2d69328f7af1c4be84d87df1c3e8a72d6470",
        "0aa9e01baafd92a9a5e37f1e74bb33ef2132537c64e4198a7c86cbe1102effc2",
    }
)


def collect(vault, font_path):
    verified(font_path, REGULAR)
    font = ImageFont.truetype(str(font_path), size=14 * 4)
    summaries = {
        path: json.loads(verified(vault / path, sha)) for path, sha in ARCHIVES.items()
    }
    sealed, receipts, rows = set(), set(), []
    for path, summary in summaries.items():
        expected = (
            set(summary["receipt_sha256"])
            if isinstance(summary, dict)
            else {row["new_receipt_sha256"] for row in summary}
        )
        sealed.update(expected)
        for receipt in sorted((vault / path).parent.glob("frame-*/receipt.json")):
            raw_receipt = receipt.read_bytes()
            seal = hashlib.sha256(raw_receipt).hexdigest()
            if seal not in expected:
                raise ValueError("Device receipt was not registered with this study")
            receipts.add(seal)
            context = json.loads(raw_receipt)
            artifact = context["input_return_sha256"]
            raw = verified(receipt.with_name("received-input.jsonl"), artifact)
            messages = tuple(map(json.loads, raw.splitlines()))
            (graph,) = (
                m["updateComponents"] for m in messages if "updateComponents" in m
            )
            buttons = [
                node for node in graph["components"] if node["component"] == "Button"
            ]
            if not buttons:
                continue
            spec = {
                "task": context["task"],
                "arm": context["arm"],
                "receipt": receipt,
                "receipt_sha256": seal,
                "artifact_sha256": artifact,
            }
            card, frame, controls, failure = capture(spec, vault)
            if failure:
                raise ValueError(f"Unverified native capture {failure}")
            for button in buttons:
                label = button["label"]
                style = button["styles"]
                matches = controls.get(button["id"], [])
                _, rect = locate(matches, frame)
                if (
                    rect is None
                    or not isinstance(label, str)
                    or not label.strip()
                    or ELLIPSIS.search(label)
                    or matches[0].get("text") != label
                    or style.get("fontSize") != 14
                    or style.get("fontWeight") != 500
                    or style.get("maxLines") != 1
                    or "padding" in style
                ):
                    raise ValueError("Unexpected button evidence or typography")
                crop, _ = pixels(card, rect, frame)
                rows.append(
                    {
                        "task": context["task"],
                        "arm": context["arm"],
                        "receipt_sha256": seal,
                        "artifact_sha256": artifact,
                        "button_id": button["id"],
                        "label": label,
                        "width_vp": style["width"],
                        "width_px": rect[2] - rect[0],
                        "reference_width_vp": font.getlength(label) / 4,
                        "rgb_crop_sha256": crop,
                    }
                )
    if receipts != sealed:
        raise ValueError("Not all distinct registered receipts were found")
    return rows


def summarize(rows, ellipsis=ELLIPSIS_CROPS, clear=CLEAR_CROPS):
    if ellipsis & clear:
        raise ValueError("Conflicting visual readings")
    labels = {**dict.fromkeys(ellipsis, "ellipsis"), **dict.fromkeys(clear, "clear")}
    observed = {row["rgb_crop_sha256"] for row in rows}
    if observed != labels.keys():
        raise ValueError("Visual readings must cover precisely the observed crops")
    groups = defaultdict(set)
    for row in rows:
        groups[row["reference_width_vp"], row["width_vp"]].add(row["rgb_crop_sha256"])
    return {
        "scope": "Captured DEV92 wide-card buttons at 14fp and weight 500; one unblinded visual reader; no host-version or universal width inference.",
        "button_observations": len(rows),
        "distinct_requests": len({row["task"] for row in rows}),
        "distinct_labels": len({row["label"] for row in rows}),
        "distinct_rgb_crops": len(observed),
        "visual_verdicts_including_repeats": dict(
            Counter(labels[row["rgb_crop_sha256"]] for row in rows)
        ),
        "visual_verdicts_distinct_rgb_crops": dict(Counter(labels.values())),
        "distinct_crops_by_width": [
            {
                "reference_width_vp": reference,
                "button_width_vp": width,
                "headroom_vp": width - reference,
                "visual_verdicts": dict(Counter(labels[key] for key in keys)),
            }
            for (reference, width), keys in sorted(groups.items())
        ],
        "new_device_runs": 0,
        "new_model_calls": 0,
        "source_sha256": ARCHIVES,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", required=True, type=Path)
    parser.add_argument("--font", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    vault, out = args.vault.resolve(), args.out.resolve()
    if out.parent != vault:
        parser.error("Expected a new private output directory directly under the vault")
    rows = collect(vault, args.font.resolve())
    summary = summarize(rows)
    out.mkdir()
    observations = out / "observations.private.json"
    save_once(observations, rows)
    summary["observations_sha256"] = hashlib.sha256(
        observations.read_bytes()
    ).hexdigest()
    save_once(out / "summary.public.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
