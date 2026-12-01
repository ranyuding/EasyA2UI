"""Inspect explicit bilateral battery requests against archived native control readouts."""

import json
import re
import unicodedata

from . import emit_fidelity as emit
from . import formal_clock_readout as clock
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import verified

COUNTDOWN = clock.step.countdown
PATHS = {
    "左": "/data/earphone/leftBatteryLevel",
    "右": "/data/earphone/rightBatteryLevel",
}
STATIC_BLOCK = "\n本轮卡片静态内容（用作展示的外部事实）"
CLAUSE = re.compile(r"[。；！？.!?;\n]")
REQUEST = re.compile(r"(?:展示|显示)[^。；！？.!?;\n]*?左右耳(?:机)?电量")
NON_OBLIGATORY = re.compile(
    r"不(?:要|必|用|需|显示|展示)|无须|无需|禁止|(?<!分)别|可选|任选|任一|是否|或者"
)
SIDE = re.compile(r"左|右|(?<![A-Za-z])(?:left|right|L|R)(?![A-Za-z])", re.IGNORECASE)
READING = re.compile(
    r"(左|右)(?:耳(?:机)?)?(?:电量)?[:：]?([0-9]{1,3})%(?:未充电|充电中|已充满)?"
)
PAIR_SEPARATOR = re.compile(r"[·|、，,;/；]")
INDETERMINATE = "unconfirmed_alternative_or_inventory"


def explicit_request(query):
    """Screen only an affirmative instruction in the original user sentence."""
    text = query.replace("\r\n", "\n").split(STATIC_BLOCK, 1)[0]
    return any(
        REQUEST.search(sentence) and not NON_OBLIGATORY.search(sentence)
        for sentence in CLAUSE.split(text)
    )


def screen(batch):
    selected = {}
    for case, original, package in COUNTDOWN.verified_requests(batch):
        if not explicit_request(package["originalQuery"] or package["userQuery"]):
            continue
        registry = json.loads(
            verified(
                batch / "queue/package/registry" / (case["file_id"] + ".json"),
                case["registry_sha256"],
            )
        )
        bindings = package["candidateDataBindings"]
        check(
            registry["id"] == case["id"]
            and original["content"]["candidateDataBindings"] == bindings
            and original.get("candidateDataBindings", bindings) == bindings,
            "Candidate fields differ from the frozen input",
        )
        candidates = {
            binding["writeResultTo"].rstrip("/") + "/" + field.lstrip("/")
            for binding in bindings
            for field in binding["candidateOutputFields"]
        }
        values = {
            side: registry["binding_samples"].get(path) for side, path in PATHS.items()
        }
        check(
            set(PATHS.values()) <= candidates
            and all(type(v) is int and 0 <= v <= 100 for v in values.values())
            and values["左"] != values["右"],
            "Need two distinct registered ear-specific battery readings",
        )
        check(case["id"] not in selected, "Duplicate bilateral request")
        selected[case["id"]] = case, {"left": values["左"], "right": values["右"]}
    check(len(selected) == 5, "Bilateral input roster changed")
    return selected


def classify(nodes, texts, expected):
    """Return paired evidence only for complete, explicitly side-labelled percentages.

    Each qualifying Text has percent signs and side labels in the same control.
    Ordered display dependencies must also corroborate the value on each side.
    No visual pass is implied by the presence of matching native control text.
    """
    readings = {}
    for ref, node in nodes.items():
        text = "".join(unicodedata.normalize("NFKC", texts[ref]).split())
        field = "content" if node["component"] == "Text" else "label"
        parts = emit.tokens(node[field])
        if parts is emit.UNKNOWN:
            return INDETERMINATE
        deps = [v for typ, v in parts if typ == "path" and v in PATHS.values()]
        if not SIDE.search(text) and not deps:
            continue
        if node["component"] != "Text":
            return INDETERMINATE
        segments = PAIR_SEPARATOR.split(text)
        matches = [READING.fullmatch(segment) for segment in segments]
        if len(deps) != len(matches) or not all(matches):
            return INDETERMINATE
        for match, path in zip(matches, deps, strict=True):
            side, value = match.groups()
            if side in readings:
                return INDETERMINATE
            readings[side] = (int(value), path)
    if readings == {
        "左": (expected["left"], PATHS["左"]),
        "右": (expected["right"], PATHS["右"]),
    }:
        return "both_visible_order_supported"
    if readings == {
        "左": (expected["right"], PATHS["右"]),
        "右": (expected["left"], PATHS["左"]),
    }:
        return "confirmed_pair_swapped"
    # A missing text match cannot rule out an alternative representation.
    return INDETERMINATE


def observe(batch, row, recorded, frames):
    case, values = recorded
    provenance = row["provenance"]
    check(
        (
            row["task_id"],
            provenance["packaged_request_sha256"],
            provenance["raw_request_sha256"],
            provenance["registry_sha256"],
        )
        == (
            case["id"],
            case["request_sha256"],
            case["original_sha256"],
            case["registry_sha256"],
        ),
        "Bilateral observation belongs to different input",
    )
    capture = provenance["capture"]
    if capture is None:
        return "no_capture", None
    raw = verified(batch / provenance["artifact_ref"], row["artifact_sha256"])
    matched_paths = COUNTDOWN.frames.verified_paths(batch, row, raw, frames)
    graph, _, prefix = COUNTDOWN.surface_data(raw)
    audit = frames[capture["proof_ref"]].audit
    nodes = clock.closed_components(graph)
    if (
        prefix
        or nodes is None
        or audit["state"] != "all_control_text_matches"
        or not set(PATHS.values()) <= matched_paths
    ):
        return INDETERMINATE, None
    leaves = {ref: node["component"] for ref, node in nodes.items()}
    texts = clock.native_inventory(batch, capture, audit, leaves)
    if texts is None:
        return INDETERMINATE, None
    status = classify(nodes, texts, values)
    if status == "confirmed_pair_swapped":
        return status, (row["artifact_sha256"], capture["screenshot_sha256"])
    return status, None
