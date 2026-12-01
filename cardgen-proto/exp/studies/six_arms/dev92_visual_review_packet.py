"""Create two local, mirrored blind packets from verified device first frames."""

import argparse
import base64
import json
import secrets
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from random import Random

from PIL import Image

from .dev92_native_compat_probe import native_identity, read_reusable
from .dev92_visual_pairs import checked, read
from .harness_v2.program_stages import _parts
from .packing_projection.dev8_capacity_bounds import save_once, verified

SCHEMA = "dev92-selector-native-visual-difference-v1"
COMPAT_SCHEMA = "dev92-selector-native-visual-compatibility-v1"
COMPAT_REGISTRATION = "4288c301faf31751104d8af535d226392d9e02b0d5bdedacfb2e2c240b72f049"
OLD_SCHEMA = "fixed-layout-report219-first-frame-v1"


def fact_prompt(content):
    rows = [f"标题　{content['title']}"] if content["title"] else []
    for item in content["items"]:
        role = "主信息" if item["role"] == "primary" else "辅助信息"
        rows.append(f"{role}　{''.join(_parts(item, item['text']))}")
    rows.extend(f"动作入口　{a['label']}" for a in content["actions"])
    return "\n".join(rows)


def review_image(raw):
    with Image.open(BytesIO(raw)) as image, BytesIO() as clean:
        image.convert("RGB").save(clean, format="PNG")
        return "data:image/png;base64," + base64.b64encode(clean.getvalue()).decode(
            "ascii"
        )


def assemble(native, *, compatible):
    summary = read(
        native / ("comparison.public.json" if compatible else "summary.public.json")
    )
    reg_digest = (
        COMPAT_REGISTRATION if compatible else summary["native_registration_sha256"]
    )
    registration = checked(native / "registration.private.json", reg_digest)
    entries = registration["entries" if compatible else "ordered_frames"]
    reuse = read_reusable(native.parent) if compatible else {}
    cases = {}
    for i, (row, digest) in enumerate(
        zip(entries, summary["receipt_sha256"], strict=True), 1
    ):
        folder = native / f"frame-{i:02d}"
        if compatible and not folder.is_dir():
            folder, pinned, _ = reuse[native_identity(row)]
            if digest != pinned:
                raise ValueError("Reused frame does not match the normalized condition")
        receipt = checked(folder / "receipt.json", digest)
        if row["arm"] == "repeat_control":
            continue
        task, arm = row["task"], row["arm"]
        if (
            receipt["task"] != task
            or receipt["arm"] != arm
            or receipt["input_sha256"] != row["input_sha256"]
        ):
            raise ValueError(
                "Native capture differs from its registered packet subject"
            )
        cases.setdefault(task, {})[arm] = (
            row,
            review_image(verified(folder / "card.png", receipt["screenshot_sha256"])),
        )
    if compatible:
        selected = [
            (task, "2x2" if pair["L5c"][0]["vp"][0] == 150 else "2x4")
            for task, pair in cases.items()
            if pair["L5c"][1] != pair["L6"][1]
        ]
        expected = summary["normalized_pair_measurements"]
        if (
            len(cases) != expected["paired"]
            or len(selected) != expected["distinct_rgb"]
        ):
            raise ValueError("The corrected review cases differ from the native audit")
        return cases, selected
    compared = read(native / "pairs.private.json")
    selected = [(r["task"], r["size"]) for r in compared if r["different_pixels"]]
    if len(compared) != 5 or set(cases) != {r["task"] for r in compared}:
        raise ValueError("Wrong paired native cohort")
    return cases, selected


def build(native, *, compatible=False):
    cases, selected = assemble(native, compatible=compatible)
    schema = COMPAT_SCHEMA if compatible else SCHEMA

    template = Path(__file__).resolve().parent.parent / "fixed_layout/review.html"
    original = template.read_text(encoding="utf-8")
    if original.count("__PACKET__") != 1:
        raise ValueError("Shared review interface changed")
    page = original.replace(OLD_SCHEMA, schema).replace(
        "卡片独立评审", "开发集真机配对评审"
    )
    out = native / "blind_review"
    out.mkdir(exist_ok=False)
    seed = secrets.randbits(128)
    rng = Random(seed)
    by_size = {}
    for task, size in selected:
        by_size.setdefault(size, []).append(task)
    first = {}
    flip = rng.randrange(2)
    for size, members in sorted(by_size.items()):
        rng.shuffle(members)
        for j, task in enumerate(members):
            first[task] = (flip + j) % 2
        flip = (flip + len(members)) % 2
    book = {"schema": schema, "seed": str(seed), "panels": {}}
    for i, name in enumerate(("评审甲.html", "评审乙.html")):
        packet = {"schema": schema, "packet_id": secrets.token_hex(12), "items": []}
        mapping = {}
        choices = selected.copy()
        rng.shuffle(choices)
        for task, size in choices:
            code = secrets.token_hex(12)
            pair = cases[task]
            arms = ("L5c", "L6")[:: (-1 if first[task] ^ i else 1)]
            row = pair[arms[0]][0]
            content = checked(Path(row["content"]), row["content_sha256"])
            packet["items"].append(
                {
                    "code": code,
                    "size": size,
                    "query": fact_prompt(content),
                    "title": "",
                    "description": "",
                    "options": [
                        {"label": k, "image": pair[a][1]}
                        for k, a in zip("AB", arms, strict=True)
                    ],
                }
            )
            mapping[code] = {
                "task": task,
                "method_positions": dict(zip("AB", arms, strict=True)),
            }
        payload = json.dumps(
            packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).replace("<", "\\u003c")
        raw = page.replace("__PACKET__", payload).encode("utf-8")
        (out / name).write_bytes(raw)
        book["panels"][packet["packet_id"]] = {
            "file": name,
            "sha256": sha256(raw).hexdigest(),
            "mapping": mapping,
        }
    save_once(native / "blind_book.private.json", book)
    print(json.dumps({"packets": 2, "pairs_per_packet": len(selected)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--compatible", action="store_true")
    args = parser.parse_args()
    build(args.native.resolve(), compatible=args.compatible)
