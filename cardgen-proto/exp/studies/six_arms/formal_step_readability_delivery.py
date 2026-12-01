"""Join sealed step-count pixel omissions to the frozen delivery evidence."""

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from io import BytesIO
from pathlib import Path

from . import formal_same_card_countdown_bounds as previous
from . import formal_subday_countdown as countdown
from . import native_repeated_facts as repeated
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import save_once, verified

STEP = "explicit_content_evidence_20261128"
LATEST_DELIVERY_SHA = "586f8647b3e8fbce0367c454e6f6934afed34d20b3aa9b22f8457d4c2f5a1947"
PINS = {
    "registered": (
        "metrics/registered.private.jsonl",
        "4a98522c72bfdc56d79defb5bba8cb2c8a06024c0e516bf14945bb946ebeaff1",
    ),
    "native": (
        "native/step_checks.private.jsonl",
        "5258dbc9317d8f362dfb7339dffd4630110b6781d27a61dafe7c4c7f08403e77",
    ),
    "crop_index": (
        "native/control_crops/index.private.json",
        "5c52116a3b5384e4bfbb26996943806bab6d723f338d340a9b4c72440728234c",
    ),
    "masked_read": (
        "native/control_crops/pixel_reading.json",
        "930c93daef690fced12b63a6410a19859a9635997a4310ac1ca113bcc1e43bc8",
    ),
}
STEP_SAMPLE = 6200
STEP_LABEL = re.compile(r"^(?:今日|今天|当前|累计)?步数:?6200步?$")
COUNT_WORDS = set(
    "零〇一二两三四五六七八九十百千万亿壹贰貳叁參肆伍陆陸柒捌玖拾佰仟萬億廿卅卌半几倆俩仨双雙对對打旬"
)
DECISIONS = ("clearly_readable", "only_prefix_visible", "partial_numeral_or_uncertain")
CONTROL_KINDS = {"Text", "Button", "Column", "Row", "Stack", "__Common__"}
SOURCE_KINDS = {"Text", "Button", "Column", "Row"}


def seat_key(row):
    return row["task_id"], row["arm"], row["checkpoint"]


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def strict_labels(target, others):
    """Accept only an ordinary 6200 step label and number-free CJK alternatives."""
    if not STEP_LABEL.fullmatch(normalize(target).replace(",", "")):
        return False
    for kind, text in others:
        text = normalize(text)
        if kind == "Button" and text.startswith(("拨打", "打开")):
            text = text[2:]
        if not all(
            not ch.isnumeric()
            and ch not in COUNT_WORDS
            and ("\u3400" <= ch <= "\u9fff" or unicodedata.category(ch).startswith("P"))
            for ch in text
        ):
            return False
    return True


def read_sources(batch):
    raw = {
        name: verified(batch / STEP / path, sha) for name, (path, sha) in PINS.items()
    }
    registered = [json.loads(s) for s in raw["registered"].splitlines()]
    requests = {row["task_id"]: row for row in registered}
    check(len(requests) == len(registered) == 14, "Step register differs")
    rows = [json.loads(s) for s in raw["native"].splitlines()]
    native = {seat_key(row): row for row in rows}
    check(
        len(native) == len(rows) == 168
        and native.keys()
        == {
            (task, arm, phase)
            for task in requests
            for arm in countdown.entries.ARMS
            for phase in countdown.entries.POINTS
        },
        "Step native grid differs",
    )
    index = json.loads(raw["crop_index"])
    read = json.loads(raw["masked_read"])
    patches = {row["patch"]: row for row in index["patches"]}
    answers = {ref: name for name in DECISIONS for ref in read[name]}
    check(
        len(patches) == len(answers) == sum(len(read[k]) for k in DECISIONS) == 56,
        "Duplicate or missing masked read",
    )
    check(
        {p["ref"] for p in patches.values()} == answers.keys(),
        "Unregistered crop label",
    )
    crops = {seat_key(row): row for row in index["entries"]}
    check(
        len(crops) == len(index["entries"]) == 150 and crops.keys() <= native.keys(),
        "Crop does not identify one captured control per seat",
    )
    return requests, native, crops, patches, answers


def verify_crop(batch, row, obs, crop, patch, request, index):
    from PIL import Image

    p = obs["provenance"]
    cap = p["capture"]
    check(
        cap is not None
        and row["capture"]
        and cap["proof_ref"] == row["proof_ref"]
        and row["artifact"] == obs["artifact_sha256"]
        and cap["screenshot_sha256"] == row["screen"] == crop["screen"]
        and row["tree"] == crop["tree"]
        and (
            p["packaged_request_sha256"],
            p["raw_request_sha256"],
            p["registry_sha256"],
        )
        == (
            request["input_sha256"],
            request["original_sha256"],
            request["registry_sha256"],
        )
        and type(request["sample"]) is int
        and request["sample"] == STEP_SAMPLE,
        "Step crop refers to different frozen input, artifact or capture",
    )
    native = countdown.native
    raw = verified(batch / p["artifact_ref"], obs["artifact_sha256"])
    matched_paths = countdown.frames.verified_paths(batch, obs, raw, index)
    check(
        request["path"] in matched_paths,
        "The step sample is not verified in the host control",
    )
    proof = batch / cap["proof_ref"]
    receipt = json.loads(verified(proof, cap["proof_sha256"]))
    roi = receipt["terminal"]["cropPx"]
    rect = (
        roi["left"],
        roi["top"],
        roi["left"] + roi["width"],
        roi["top"] + roi["height"],
    )
    audit = index[cap["proof_ref"]].audit
    check(
        audit["layout_sha256_at_audit"] == row["tree"],
        "Masked crop names the wrong host layout",
    )
    tree = json.loads(verified(proof.with_name("native-layout.json"), row["tree"]))
    controls = native.control_index(tree, rect)
    (selected,) = controls[crop["node_id"]]
    bounds = native.box(selected["bounds"])
    check(bounds is not None, "The cropped control has no bounds")
    (declared,) = [l for l in row["declared"] if l["id"] == crop["node_id"]]
    check(
        declared["matched"]
        and declared["text"] == selected["text"]
        and request["path"] in declared["paths"]
        and crop["node_id"] in row["node_ids"]
        and list(bounds) == declared["box"]
        and tuple(crop["bounds_in_card_px"])
        == tuple(v - rect[n % 2] for n, v in enumerate(bounds)),
        "Readability evidence did not crop the verified step control",
    )
    frame = Image.open(
        BytesIO(verified(batch / cap["screenshot_ref"], row["screen"]))
    ).convert("RGB")
    check(frame.size == (roi["width"], roi["height"]), "Wrong screenshot dimensions")
    pixels = frame.crop(tuple(crop["bounds_in_card_px"]))
    digest = hashlib.sha256(
        repr(pixels.size).encode() + b"\0" + pixels.tobytes()
    ).hexdigest()
    check(
        digest == patch["patch"] and list(pixels.size) == patch["size"],
        "Crop pixels changed",
    )
    box = batch / STEP / "native/control_crops" / (patch["ref"] + ".png")
    masked = Image.open(box).convert("RGB")
    check(
        masked.size == pixels.size and masked.tobytes() == pixels.tobytes(),
        "Masked reading refers to different pixels",
    )
    return raw, tree, controls, rect, selected


def outcome(row, raw, tree, controls, crop, rect, target):
    if not row["closed"]:
        return "unconfirmed_inventory"
    native = countdown.native
    (frame,) = [
        n
        for n in native.nodes(tree)
        if n.get("attributes", {}).get("id") == "a2ui_capture_root"
    ]
    graph, _, _ = countdown.surface_data(raw)
    declared = {
        n["id"]: n["component"]
        for n in graph["components"]
        if n["component"] in ("Text", "Button")
    }
    check(
        all(n["component"] in SOURCE_KINDS for n in graph["components"]),
        "Unaccounted source component",
    )
    visible = [n["attributes"] for n in native.nodes(frame)]
    check(
        {l["id"] for l in row["declared"]} == declared.keys()
        and all(
            n.get("type") in CONTROL_KINDS
            and n.get("backgroundImage") in (None, "", "empty source")
            for n in visible
        )
        and all(
            not (n.get("text") and n.get("visible") == "true")
            or n.get("id") in declared
            for n in visible
        ),
        "The closed frame has unaccounted visible content",
    )
    others = []
    for leaf in row["declared"]:
        (control,) = controls[leaf["id"]]
        check(
            control.get("visible") == "true"
            and leaf["matched"]
            and leaf["fully_in_card"]
            and control.get("type") == leaf["kind"] == declared[leaf["id"]]
            and control.get("text") == leaf["text"]
            and repeated.inside(native.box(control["bounds"]), rect)
            and repeated.inside(native.box(control["origBounds"]), rect),
            "Unaccounted or clipped native label",
        )
        if leaf["id"] != crop["node_id"]:
            others.append((leaf["kind"], leaf["text"]))
    return (
        "confirmed_no_alternative"
        if strict_labels(target["text"], others)
        else "other_labels_unresolved"
    )


def audit(batch, grid):
    recorded, native, crops, patches, answers = read_sources(batch)
    check(
        set(recorded) <= {t for t, _, _ in grid},
        "Step register is outside the formal cohort",
    )
    frames = countdown.frames.load_frame_index(batch)
    output = {}
    for key, row in native.items():
        obs = grid[key]
        crop = crops.get(key)
        check(
            (crop is not None) == bool(obs["provenance"]["capture"]),
            "Step crop coverage changed",
        )
        if crop is None:
            continue
        patch = patches[crop["patch"]]
        decision = answers[patch["ref"]]
        if decision != "only_prefix_visible":
            continue
        proof = verify_crop(batch, row, obs, crop, patch, recorded[key[0]], frames)
        raw, tree, controls, rect, target = proof
        output[key] = outcome(row, raw, tree, controls, crop, rect, target)
    check(len(output) == 68, "Frozen masked step-prefix evidence changed")
    return output


def build(batch, *, on_cohort=None):
    latest = json.loads(verified(previous.TABLE, LATEST_DELIVERY_SHA))["cohorts"]
    matched, _ = countdown.screen(batch)
    ((task, witness),) = matched.items()
    frames = countdown.frames.load_frame_index(batch)
    cohorts = {}
    diagnostic = None
    identities = set()
    for key, tasks, phase, grid, _, scenarios in countdown.previous.checked_cohorts(
        batch
    ):
        if diagnostic is None:
            diagnostic = audit(batch, grid)
        baseline = previous.checked_transition(
            batch, grid, scenarios["direct"], phase, task, witness, frames
        )
        current = baseline.copy()
        classes = Counter()
        arms = Counter()
        units = set()
        for seat, decision in diagnostic.items():
            if seat[0] not in tasks or seat[2] != phase:
                continue
            classes[decision] += 1
            if decision == "confirmed_no_alternative":
                check(
                    current[seat] == "unknown",
                    "Step omission overlaps resolved delivery evidence",
                )
                current[seat] = "fail"
                arms[seat[1]] += 1
                observed = grid[seat]
                units.add(
                    (
                        observed["artifact_sha256"],
                        observed["provenance"]["capture"]["screenshot_sha256"],
                    )
                )
        identities.update(units)
        paired = {}
        for other in ("L4", "L6"):
            comparison = "L5-" + other
            flags = previous.same.pair_rows(batch, grid, tasks, phase, other)
            before = previous.same.histogram(flags, baseline, phase, other)
            check(
                before == latest[key][comparison]["bins"],
                "Latest delivery state did not reproduce",
            )
            after = previous.same.histogram(flags, current, phase, other)
            paired[comparison] = {
                "bins": after,
                "summary": previous.same.summarize(after),
            }
        cohorts[key] = {
            "masked_prefix_only": dict(sorted(classes.items())),
            "confirmed_omissions_by_arm": dict(sorted(arms.items())),
            "distinct_confirmed_artifact_image_pairs": len(units),
            "delivery": countdown.previous.summarize(current, tasks, phase),
            "paired": paired,
        }
        if on_cohort is not None:
            on_cohort(key, tasks, phase, grid, current, cohorts[key])
    return {
        "scope": "Post-hoc additional direct evidence on the archived input-only explicit step-count subset. This reuses blinded AI-assisted original-size target-control pixel reads, matched to the registered first-frame value and a closed inventory of all other labels. Only number-free CJK alternatives qualify as a direct omission.",
        "limits": "Ordinary CJK phone and open-action button prefixes are allowed. English, spelled or otherwise complex number carriers and incomplete inventories remain unresolved. Independent OCR absence does not establish omission. These observations concern one frozen sample, not runtime refresh or newly generated cards.",
        "step_requests_registered_before_step_audit": 14,
        "distinct_confirmed_artifact_image_pairs_across_checkpoints": len(identities),
        "cohorts": cohorts,
        "source_sha256": {
            **{key: value[1] for key, value in PINS.items()},
            "previous_delivery": LATEST_DELIVERY_SHA,
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root, out = args.formal_root.resolve(), args.out.resolve()
    if out.parent.parent != root.parent or out.is_relative_to(root):
        parser.error("Use a separate output subdirectory in custody")
    report = build(root)
    save_once(out, report)
    print(
        json.dumps(
            {
                k: {
                    "prefix": v["masked_prefix_only"],
                    "delivery": v["delivery"]["total"],
                }
                for k, v in report["cohorts"].items()
            }
        )
    )


if __name__ == "__main__":
    main()
