"""Verify development transfer first-frame receipts and assistant text readings in custody.

Run from cardgen-proto/exp/studies with python -m six_arms.packing_projection.dev8_native_frames.
Only aggregate counts are written to the public table.
"""

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from six_arms import native_capture_check as geometry
from six_arms import native_text_audit as audit
from six_arms.fixed_content_repeats import check
from six_arms.paired_delivery_bounds import verified

HOST_PLAN = "b590ea99bc6c27578624c5ec96569435c45bf6d161f685cbbb6934d479d4fb05"
COMMERCIAL = {
    "registration": "ad3be6434d387f44078cedc20269418600bade25ed3322ac1af48fb1a8a9ecba",
    "transcription": "0f8c3373ce449f39783d451242a350d82a48f30d770308d7c10692b42c9d9e5e",
    "proofs": (
        "d25427e40c282e9fe09543debbe39037bc006ffe9fab755c2f66f2935d71d7af",
        "706099bb2cc9bda87939ffd1554bec013b23941c5c0d14f663fb147691a42451",
    ),
}
COMMON = {
    "registration": "49c68aaa7780eaf4b6da745edabbbd77b0ac26afa73cb41fe19b537a63f47ede",
    "transcription": "4180e911cbb50ab8b1df9a25035ed31b88cc592f448d410d655db22fe2e80602",
    "proofs": (
        "d750b6e8b2ef7bbe288200238acd7da0f83b78b695ed83ba383a6a39247dc06d",
        "1e290975f2606ea54b818eead943ae84177cdc3641aa65ef134f7c04331d5123",
    ),
}


def read(path):
    return json.loads(path.read_bytes())


def text_key(text):
    return "".join(unicodedata.normalize("NFC", text).split())


def expected_lines(content):
    lines = [content["title"]] if content.get("title") else []
    for item in content["items"]:
        val = item["text"]
        label = item.get("label", "")
        unit = item.get("unit", "")
        lines.append(
            (label + " " if label and not val.startswith(label) else "")
            + val
            + (unit if unit and not val.endswith(unit) else "")
        )
    return lines + [a["label"] for a in content["actions"]]


def anchored_image(directory, receipt, tree):
    from PIL import Image, ImageChops

    term = receipt["terminal"]
    x, y, w, h = (term["cropPx"][k] for k in ("left", "top", "width", "height"))
    with (
        Image.open(directory / "card.png") as card,
        Image.open(directory / "screen.jpeg") as full,
    ):
        check(
            card.format == "PNG"
            and card.size == (w, h)
            and list(full.size) == receipt["screen_px"]
            and 0 <= x < x + w <= full.width
            and 0 <= y < y + h <= full.height
            and ImageChops.difference(
                card.convert("RGB"), full.crop((x, y, x + w, y + h)).convert("RGB")
            ).getbbox()
            is None,
            "PNG decoding or full-screen crop differs",
        )
    crop = (x, y, x + w, y + h)
    anchors = audit.control_index(tree, crop)["a2ui_capture_root"]
    check(
        len(anchors) == 1
        and anchors[0]["hostWindowId"] == receipt["foreground"]["windowId"]
        and audit.box(anchors[0]["origBounds"]) == crop,
        "Tree belongs to another frame/window",
    )
    return crop


def inspect(proof, proof_sha, host, item, content, evidence):
    receipt = json.loads(verified(proof, proof_sha))
    directory = proof.parent
    term = receipt["terminal"]
    check(
        receipt["task"] == item["task"]
        and receipt["content_sha256"] == item["content_sha256"]
        and receipt["selected_source_sha256"] == item["selected_source_sha256"]
        and receipt["input_sha256"]
        == receipt["input_return_sha256"]
        == item["input_sha256"]
        and receipt["host"] == host
        and receipt["status"] == "captured"
        and receipt["clicks"] == 0
        and not receipt.get("tree_error"),
        "Receipt input, state or host differs",
    )
    check(
        receipt["vp"] == item["vp"] == [term["widthVp"], term["heightVp"]]
        and term["state"] in ("READY", "READY_WITH_WARNINGS")
        and term["runId"] == receipt["run_id"]
        and receipt["started"] <= receipt["captured_utc"]
        and receipt["foreground"]["window"].split()[0] == host["window_name"],
        "Unqualified capture",
    )
    runner = (directory / "runner.log").read_text(encoding="utf8")
    check(
        term in [json.loads(s) for s in re.findall(r"A2UI_RUN\s+([^\n]+)", runner)],
        "Terminal absent from runner log",
    )
    raw = verified(directory / "received-input.jsonl", item["input_sha256"])
    verified(directory / "card.png", receipt["screenshot_sha256"])
    verified(directory / "screen.jpeg", receipt["full_sha256"])
    tree = json.loads(
        verified(directory / "native-layout.json", receipt["tree_sha256"])
    )
    crop = anchored_image(directory, receipt, tree)
    msgs = [json.loads(line) for line in raw.splitlines() if line.strip()]
    components = msgs[1]["updateComponents"]["components"]
    data = msgs[2]["updateDataModel"]["value"]
    samples = {i["path"]: i["text"] for i in content["items"] if "path" in i}
    states, overlaps = geometry.inspect_tree(tree, crop, components, data, samples)
    index = audit.control_index(tree, crop)
    node_texts = [
        row.get("text", "")
        for n in components
        if n["component"] in ("Text", "Button")
        for row in index.get(n["id"], [])
        if row.get("visible") == "true"
    ]
    wanted = Counter(map(text_key, expected_lines(content)))
    visible = Counter(map(text_key, evidence["read_lines"]))
    if "visual_lines" in evidence:
        check(
            [text_key("".join(lines)) for lines in evidence["visual_lines"]]
            == list(map(text_key, evidence["read_lines"])),
            "Transcribed line wraps do not preserve the text reading",
        )
    # One line per logical label/value; normal wrapping and whitespace are ignored.
    return {
        "frozen_text_visible": wanted == visible,
        "tree_text_complete": wanted == Counter(map(text_key, node_texts)),
        "inside_no_overlap": bool(states)
        and all(s["geometry"] == "inside" for s in states)
        and not overlaps,
        "observed_ellipsis": evidence["visible_ellipsis"],
        "observed_clipping": evidence["visible_clipping"],
        "wrap": evidence.get("line_breaks_within_labels_or_values"),
        "warning": term["state"] == "READY_WITH_WARNINGS",
        "actions": bool(content["actions"]),
    }


def batch_summary(vault, name):
    commercial = name == "commercial"
    batch = vault / "dev_generalization_7p0_20261130"
    pair = (
        batch / "layout_pair" if commercial else vault / "dev8_common_geometry_20261130"
    )
    folder = vault / f"dev8_{name}_native_20261130"
    pins = COMMERCIAL if commercial else COMMON
    reg = json.loads(
        verified(folder / "registration.private.json", pins["registration"])
    )
    reads = json.loads(
        verified(folder / "transcription.private.json", pins["transcription"])
    )["cards"]
    official = json.loads(
        verified(
            vault
            / "six_arm_formal219_preparation_20261127/native_live/assignment.json",
            HOST_PLAN,
        )
    )
    if commercial:
        wraps = json.loads(
            verified(
                folder / "line_wrap.private.json",
                "46117c1100e491a373a583cd9a0b351d668047dd5ec57c9746103cbc7e936b0d",
            )
        )["cards"]
        for original, wrap in zip(reads, wraps, strict=True):
            check(
                original["ordinal"] == wrap["ordinal"],
                "Additional line-break evidence covers another case",
            )
            original.update(wrap)
        plan = json.loads(
            verified(pair / "registration.json", reg["layout_registration_sha256"])
        )
        ids = plan["ids"]
        arms = ("L5b", "L5c")
        totals = json.loads(verified(pair / "aggregate.json", reg["aggregate_sha256"]))
        check(totals["assigned"] == len(ids), "Wrong commercial denominator")
    else:
        plan = json.loads(
            verified(
                pair / "registration-v2.private.json", reg["source_registration_sha256"]
            )
        )
        obs = json.loads(
            verified(pair / "observations.json", reg["source_observations_sha256"])
        )
        check(
            obs["registration_sha256"] == reg["source_registration_sha256"],
            "Different common observations",
        )
        check(
            reg["previous_capture_sha256"] == COMMERCIAL["registration"],
            "Earlier capture registry differs",
        )
        ids = [r["task_id"] for r in plan["cases"]]
        arms = ("L5", "L6")
    check(len(ids) == len(set(ids)) == 8, "Wrong eight-task roster")
    check(
        reg["official_assignment_sha256"] == HOST_PLAN
        and reg["host"] == official["host"],
        "Unexpected formal assignment",
    )
    keys = {}
    seat_paths = {}
    failed = both = 0
    actual_pairs = Counter()
    for idx, task in enumerate(ids):
        successes = 0
        states = []
        for arm in arms:
            if commercial:
                proof = pair / task / "result.json"
                seat = read(proof)[arm]
                ref = pair / task / (arm + ".jsonl")
                passed = seat["pass"]
                sha = seat.get("artifact_sha")
            else:
                proof = pair / "cases" / task / arm / "result.json"
                seat = read(proof)
                ref = proof.parent / "native.jsonl"
                passed = seat["passed"]
                sha = seat.get("native_sha256")
                check(seat["task_id"] == task, "Common seat identity mismatch")
            states.append(passed)
            check(ref.is_file() == passed, "Extraneous or missing arm output")
            if passed:
                verified(ref, sha)
                keys.setdefault((task, sha), []).append(arm)
                seat_paths[(task, arm)] = proof
                successes += 1
        failed += successes == 0
        both += successes == 2
        if not commercial:
            actual_pairs[(plan["cases"][idx]["size"], *states)] += 1
    if not commercial:
        # Published observation rows were anonymized and permuted within the cohort.
        check(
            actual_pairs
            == Counter(
                (r["size"], *(r[a]["passed"] for a in arms)) for r in obs["rows"]
            ),
            "Actual by-size paired output pattern differs from sealed aggregate",
        )
    items = reg["cases"]
    check(
        len(items) == len(keys) == len(reads) == len(pins["proofs"])
        and {(r["task"], r["input_sha256"]) for r in items} == keys.keys(),
        "Capture scope differs",
    )
    if not commercial:
        prior = json.loads(
            verified(
                vault / "dev8_commercial_native_20261130/registration.private.json",
                COMMERCIAL["registration"],
            )
        )
        prev_keys = {(r["task"], r["input_sha256"]) for r in prior["cases"]}
        check(
            not keys.keys() & prev_keys,
            "A cross-endpoint capture should have been reused",
        )
    frames = []
    for i, (item, evidence, pin) in enumerate(
        zip(items, reads, pins["proofs"], strict=True), 1
    ):
        task = item["task"]
        check(
            item["arms"] == keys[(task, item["input_sha256"])]
            and evidence["ordinal"] == i,
            "Wrong grouped arm seats",
        )
        for arm in item["arms"]:
            if commercial:
                seat = json.loads(verified(seat_paths[task, arm], item["seat_sha256"]))[
                    "proof"
                ]
                hashes = (seat["content.json"], seat["selected_source.json"])
            else:
                seat = json.loads(
                    verified(seat_paths[task, arm], item["seat_sha256"][arm])
                )
                hashes = (seat["content_sha256"], seat["selected_source_sha256"])
            check(
                hashes == (item["content_sha256"], item["selected_source_sha256"]),
                "Capture linked to another input",
            )
        shared = batch / "cases" / task / "shared"
        content = json.loads(verified(shared / "content.json", item["content_sha256"]))
        verified(shared / "selected_source.json", item["selected_source_sha256"])
        check(
            item["vp"] == [150 if content["size"] == "2x2" else 300, 150],
            "Different card size",
        )
        frames.append(
            inspect(
                folder / f"card-{i}" / "receipt.json",
                pin,
                official["host"],
                item,
                content,
                evidence,
            )
        )
    represented = sum(map(len, keys.values()))
    return {
        "assigned": len(ids),
        "both_passed": both,
        "passing_seats_by_arm": {
            arm: sum(arm in v for v in keys.values()) for arm in arms
        },
        "neither_has_passing_artifact": failed,
        "both_pass_same_bytes": sum(len(v) == 2 for v in keys.values()),
        "unique_native_captures": len(frames),
        "represented_passing_arm_seats": represented,
        "all_frozen_text_visible": sum(s["frozen_text_visible"] for s in frames),
        "all_frozen_tree_text_present": sum(s["tree_text_complete"] for s in frames),
        "inside_without_overlap": sum(s["inside_no_overlap"] for s in frames),
        "observed_ellipsis": sum(s["observed_ellipsis"] for s in frames),
        "observed_clipping": sum(s["observed_clipping"] for s in frames),
        "word_wrapping_assessed": sum(s["wrap"] is not None for s in frames),
        "word_wrapping_observed": sum(s["wrap"] is True for s in frames),
        "host_ready_with_warnings": sum(s["warning"] for s in frames),
        "action_bearing_frames": sum(s["actions"] for s in frames),
        "model_calls_for_capture": 0,
        "device_clicks": 0,
        "independent_human_ratings": 0,
    }


def selected_replay(vault):
    folder = vault / "dev8_common_pick_native_20261130"
    common = vault / "dev8_common_geometry_20261130"
    upstream = vault / "dev_generalization_7p0_20261130"
    reg = json.loads(
        verified(
            folder / "registration.private.json",
            "8bff3b514225e8872bcedd8a5c33f8608a46dfbbb689c32b44ccb61c26ff17a8",
        )
    )
    replay = json.loads(
        verified(
            common / "selector_replay.private.json",
            "8afa0d310badf7ab54f698355cd0682d53ca8e41d192478794bf5f449f4fa098",
        )
    )
    registered = json.loads(
        verified(
            common / "registration-v2.private.json", reg["common_assignment_sha256"]
        )
    )
    check(
        len(reg["cases"]) == 1
        and len(replay) == 8
        and {r["task"] for r in replay} == {r["task_id"] for r in registered["cases"]},
        "Different replay roster",
    )
    item = reg["cases"][0]
    winners = [
        (r["task"], a, s) for r in replay for a, s in r["arms"].items() if s["passed"]
    ]
    check(
        len(winners) == 2
        and set(item["arms"]) == {a for _, a, _ in winners} == {"L5b", "L5c"}
        and all(
            task == item["task"]
            and s["native_sha256"] == item["input_sha256"]
            and s["choice"] == item["choice"]
            and s["evidence"] == "exact_reply"
            and s["messages_sha256"] == reg["messages_sha256"]
            for task, _, s in winners
        ),
        "Wrong selected pair or artifact",
    )
    task = item["task"]
    base = common / "cases" / task / "DEFAULT14"
    trial = json.loads(verified(base / "result.json", item["seat_sha256"]))
    opts = trial["trials"]
    ids = [op["id"] for op in opts]
    check(
        ids == [op["id"] for op in opts if op["passed"]]
        and all(s["ids"] == ids for _, _, s in winners),
        "Different eligible/feasible replay messages",
    )
    check(
        any(
            t["id"] == item["choice"] and t["native_sha256"] == item["input_sha256"]
            for t in opts
        ),
        "Missing chosen artifact",
    )
    verified(base / item["choice"] / "native.jsonl", item["input_sha256"])
    shared = upstream / "cases" / task / "shared"
    content = json.loads(verified(shared / "content.json", item["content_sha256"]))
    verified(shared / "selected_source.json", item["selected_source_sha256"])
    check(
        (trial["content_sha256"], trial["selected_source_sha256"])
        == (item["content_sha256"], item["selected_source_sha256"]),
        "Selected source or content differs",
    )
    loc = upstream / "layout_pair/requests" / reg["messages_sha256"] / "calls/pick"
    msg = json.loads(verified(loc / "messages.json", reg["messages_sha256"]))
    request = json.loads(msg[1]["content"])
    seal = json.loads(verified(loc / "seal.json", reg["seal_sha256"]))
    call = json.loads(verified(loc / "call.json", reg["receipt_sha256"]))
    choice = json.loads(verified(loc / "response.txt", reg["response_sha256"]))
    check(
        choice == {"id": item["choice"]}
        and request["content"] == content
        and [x["id"] for x in request["choices"]] == ids
        and call["http_status"] == 200
        and seal["state"] == "completed"
        and (seal["messages_sha256"], seal["raw_sha256"], seal["receipt_sha256"])
        == (reg["messages_sha256"], reg["response_sha256"], reg["receipt_sha256"]),
        "Replay does not match completed historical choice",
    )
    host = json.loads(
        verified(
            vault
            / "six_arm_formal219_preparation_20261127/native_live/assignment.json",
            HOST_PLAN,
        )
    )["host"]
    check(
        host == reg["host"] and reg["official_assignment_sha256"] == HOST_PLAN,
        "Wrong replay device",
    )
    transcription = json.loads(
        verified(
            folder / "transcription.private.json",
            "333e1b19876ce4f4f65e506bb28b8180f74c87add5fda9c153aefa9a636bbeb3",
        )
    )["cards"]
    check(
        len(transcription) == 1 and transcription[0]["ordinal"] == 1,
        "Missing replay visual reading",
    )
    result = inspect(
        folder / "card-1/receipt.json",
        "ad0bde36dd4304b652b190f323a45e902742e24bf7143ef89bad2874a15aac1d",
        host,
        item,
        content,
        transcription[0],
    )
    same_screens = 0
    picture = (folder / "card-1/card.png").read_bytes()
    for previous, pin in reg["previous_registrations"].items():
        reg_prev = json.loads(
            verified(vault / previous / "registration.private.json", pin)
        )
        for i, r in enumerate(reg_prev["cases"], 1):
            if r["task"] == task:
                check(
                    r["input_sha256"] != item["input_sha256"],
                    "Should reuse an already captured exact artifact",
                )
                same_screens += (
                    picture
                    == (vault / previous / f"card-{i}" / "card.png").read_bytes()
                )
    return {
        "assigned": len(replay),
        "passing_seats_by_arm": {"L5b": 1, "L5c": 1},
        "unique_selected_artifacts": 1,
        "new_native_captures": 1,
        "represented_passing_arm_seats": len(winners),
        "same_task_prior_artifacts_with_byte_identical_png": same_screens,
        "all_frozen_text_visible": int(result["frozen_text_visible"]),
        "all_frozen_tree_text_present": int(result["tree_text_complete"]),
        "inside_without_overlap": int(result["inside_no_overlap"]),
        "observed_ellipsis": int(result["observed_ellipsis"]),
        "observed_clipping": int(result["observed_clipping"]),
        "word_wrapping_observed": int(result["wrap"]),
        "host_ready_with_warnings": int(result["warning"]),
        "device_clicks": 0,
        "new_selector_calls": 0,
        "independent_human_ratings": 0,
        "scope": "Both replay selectors used one matching archived response. Only the chosen artifact was photographed. Identical image bytes do not add an independent visual preference observation.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path)
    parser.add_argument("table", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    packet = {
        "scope": "Frozen first-frame samples on the registered physical host. Assistant transcription after access to the examples, with no independent human scoring, dynamic updates or interaction testing. An absent passing artifact contributes no visual observation.",
        "commercial": batch_summary(args.vault, "commercial"),
        "common": batch_summary(args.vault, "common"),
        "common_selected_replay": selected_replay(args.vault),
    }
    if args.write:
        with args.table.open("x", encoding="utf8", newline="\n") as out:
            json.dump(packet, out, ensure_ascii=False, indent=2)
            out.write("\n")
    check(read(args.table) == packet, "Public counts differ")
    print(json.dumps(packet))


if __name__ == "__main__":
    main()
