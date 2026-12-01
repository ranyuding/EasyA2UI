"""Check explicit current-time requests against the archived first-frame controls."""

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from . import emit_fidelity as emit
from . import formal_step_readability_delivery as step
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import save_once, verified

PHRASE = re.compile(r"(?:显示|展示)(?:当前时间|现在时间|实时时间|当前日期、时间和星期)")
SCREEN = re.compile(r"当前时间|现在时间|实时时间|当前日期、时间和星期")
NEGATED = re.compile(
    r"(?:不必|不要|不需要|无需|无须|不用|别|不|禁止)[^，。；！？]{0,2}$"
)
TIME_PATH = re.compile(
    r"/data/(?:time|currentTime)/(?:currentDate|dayOfWeek|lunarDate|updatedAt)"
)
NON_CLOCK_SAMPLES = {
    "/data/battery/batterySOC": r"\d{1,3}",
    "/data/battery/batterySOCText": r"\d{1,3}%",
    "/data/weather/current/temperatureText": r"[+\-−]?\d+(?:\.\d+)?\s*(?:℃|°C)",
}
CJK_SAMPLE_PATHS = {
    "/data/battery/chargingStatusDesc",
    "/data/weather/current/condition",
}
NON_CLOCK_FIELDS = {
    *NON_CLOCK_SAMPLES,
    *CJK_SAMPLE_PATHS,
    "/data/weather/location/cityCode",
}
TABLE = step.previous.TABLE.with_name("formal_step_readability_delivery.json")
PRIOR_SHA = "0acec3876c67945aadadcf0635a12ef1f35ee323a385e29c9c25d3ac84c47e85"


def request_class(text):
    if not SCREEN.search(text):
        return "outside"
    if any(not NEGATED.search(text[: m.start()]) for m in PHRASE.finditer(text)):
        return "explicit"
    return "screened_only"


def non_clock_label(text):
    text = unicodedata.normalize("NFKC", text).replace("一键", "")
    return all(
        not ch.isnumeric()
        and ch not in step.COUNT_WORDS
        and (
            "\u3400" <= ch <= "\u9fff"
            or ch.isspace()
            or unicodedata.category(ch).startswith("P")
        )
        for ch in text
    )


def non_clock_sample(path, value):
    if TIME_PATH.fullmatch(path):
        return value == "示例"
    if path in NON_CLOCK_SAMPLES:
        return bool(re.fullmatch(NON_CLOCK_SAMPLES[path], str(value)))
    return (
        path in CJK_SAMPLE_PATHS and isinstance(value, str) and non_clock_label(value)
    )


def screen(batch):
    selected, counts, shape = {}, Counter(), Counter()
    for case, original, package in step.countdown.verified_requests(batch):
        status = request_class(package["originalQuery"] or package["userQuery"])
        counts[status] += 1
        if status != "explicit":
            continue
        bindings = package["candidateDataBindings"]
        registry = json.loads(
            verified(
                batch / "queue/package/registry" / (case["file_id"] + ".json"),
                case["registry_sha256"],
            )
        )
        samples = registry["binding_samples"]
        check(
            original["content"]["candidateDataBindings"] == bindings
            and (
                "candidateDataBindings" not in original
                or original["candidateDataBindings"] == bindings
            )
            and registry["id"] == case["id"],
            "Different candidate registration",
        )
        paths = {
            binding["writeResultTo"].rstrip("/") + "/" + field.lstrip("/")
            for binding in bindings
            for field in binding["candidateOutputFields"]
        }
        no_clock = (
            paths <= set(samples)
            and any(TIME_PATH.fullmatch(p) for p in paths)
            and all(
                p in NON_CLOCK_FIELDS or (TIME_PATH.fullmatch(p) and sample == "示例")
                for p, sample in samples.items()
            )
        )
        shape["no_clock_value" if no_clock else "unassessed_registry"] += 1
        selected[case["id"]] = case, samples, no_clock
    return selected, dict(counts), dict(shape)


def closed_components(graph):
    leaves = {}
    for node in graph["components"]:
        kind = node["component"]
        allowed = {"id", "component", "styles", "itemMargin"}
        props = {
            "Text": {"content"},
            "Button": {"label", "onClick"},
            "Row": {"children"},
            "Column": {"children"},
        }
        if (
            kind not in props
            or set(node) - allowed - props[kind]
            or set(node.get("styles", {}))
            - step.countdown.ALLOWED_STYLES
            - {"backgroundColor"}
        ):
            return None
        if kind not in {"Text", "Button"}:
            continue
        leaves[node["id"]] = node
    return leaves or None


def closed_source(graph, samples):
    leaves = closed_components(graph)
    if leaves is None:
        return None
    for node in leaves.values():
        kind = node["component"]
        parts = emit.tokens(node["content" if kind == "Text" else "label"])
        if parts is emit.UNKNOWN or any(
            not (
                non_clock_label(value)
                if t == "text"
                else value in samples and non_clock_sample(value, samples[value])
            )
            for t, value in parts
        ):
            return None
    return {identifier: node["component"] for identifier, node in leaves.items()}


def observe(batch, row, input_evidence, frames):
    case, samples, no_clock = input_evidence
    prov = row["provenance"]
    check(
        (
            prov["packaged_request_sha256"],
            prov["raw_request_sha256"],
            prov["registry_sha256"],
        )
        == (case["request_sha256"], case["original_sha256"], case["registry_sha256"]),
        "Artifact belongs to different request or samples",
    )
    cap = prov["capture"]
    if cap is None:
        return "no_capture", None
    if not no_clock:
        return "unassessed_registry", None
    raw = verified(batch / prov["artifact_ref"], row["artifact_sha256"])
    step.countdown.frames.verified_paths(batch, row, raw, frames)
    audit = frames[cap["proof_ref"]].audit
    graph, _, prefix = step.countdown.surface_data(raw)
    leaves = closed_source(graph, samples)
    if prefix or not leaves or audit["state"] != "all_control_text_matches":
        return "unconfirmed_alternative_or_inventory", None
    if native_inventory(batch, cap, audit, leaves) is None:
        return "unconfirmed_alternative_or_inventory", None
    return "confirmed_clock_absent", (row["artifact_sha256"], cap["screenshot_sha256"])


def native_inventory(batch, cap, audit, leaves, *, require_original_box=True):
    """Resolve a closed inventory of exact, visible Text and Button controls."""
    native = step.countdown.native
    proof = batch / cap["proof_ref"]
    tree = json.loads(
        verified(proof.with_name("native-layout.json"), audit["layout_sha256_at_audit"])
    )
    (root,) = [
        n
        for n in native.nodes(tree)
        if n.get("attributes", {}).get("id") == "a2ui_capture_root"
    ]
    c = json.loads(verified(proof, cap["proof_sha256"]))["terminal"]["cropPx"]
    rect = c["left"], c["top"], c["left"] + c["width"], c["top"] + c["height"]
    index = native.control_index(tree, rect)
    visible = [n["attributes"] for n in native.nodes(root)]
    if any(
        item.get("type") not in step.CONTROL_KINDS
        or item.get("backgroundImage") not in (None, "", "empty source")
        or (
            item.get("text")
            and item.get("visible") == "true"
            and item.get("id") not in leaves
        )
        for item in visible
    ):
        return None
    check(
        {leaf["id"]: leaf["kind"] for leaf in audit["leaves"]} == leaves,
        "Native audit does not cover the closed text and button graph",
    )
    texts = {}
    for identifier, kind in leaves.items():
        controls = index[identifier]
        if len(controls) != 1:
            return None
        (control,) = controls
        if not (
            control.get("type") == kind
            and control.get("visible") == "true"
            and step.repeated.positive_opacity(control)
            and step.repeated.inside(native.box(control.get("bounds")), rect)
            and (
                not require_original_box
                or step.repeated.inside(native.box(control.get("origBounds")), rect)
            )
        ):
            return None
        texts[identifier] = control["text"]
    return texts


def build(batch, *, on_cohort=None):
    expected = json.loads(verified(TABLE, PRIOR_SHA))
    selected, screen_counts, registries = screen(batch)
    frames = step.countdown.frames.load_frame_index(batch)
    computed, cohorts, identities = {}, {}, set()

    def accumulate(key, tasks, phase, grid, states, baseline):
        check(
            baseline == expected["cohorts"][key],
            "Earlier confirmed delivery states changed",
        )
        results, additions, overlaps = Counter(), Counter(), Counter()
        updated = states.copy()
        for task in sorted(selected.keys() & tasks):
            for arm in step.countdown.entries.ARMS:
                seat = (task, arm, phase)
                if seat not in computed:
                    computed[seat] = observe(batch, grid[seat], selected[task], frames)
                verdict, identity = computed[seat]
                results[verdict] += 1
                if verdict != "confirmed_clock_absent":
                    continue
                identities.add(identity)
                check(
                    states[seat] in {"fail", "unknown"},
                    "Clock observation conflicts with prior pass",
                )
                if states[seat] == "fail":
                    overlaps[arm] += 1
                else:
                    additions[arm] += 1
                    updated[seat] = "fail"
        same = step.previous.same
        pair_bounds = {}
        for other in ("L4", "L6"):
            flags = same.pair_rows(batch, grid, tasks, phase, other)
            counts = same.histogram(flags, updated, phase, other)
            pair_bounds["L5-" + other] = same.summarize(counts)["net_bounds_if_equal"]
        cohorts[key] = {
            "clock_requests": len(selected.keys() & tasks),
            "evaluated_seats": dict(sorted(results.items())),
            "additional_failures_by_arm": dict(sorted(additions.items())),
            "previous_failures_confirmed_by_arm": dict(sorted(overlaps.items())),
            "delivery": step.countdown.previous.summarize(updated, tasks, phase),
            "equal_outcome_for_matching_cards_bounds": pair_bounds,
        }
        if on_cohort is not None:
            on_cohort(key, tasks, phase, grid, updated, cohorts[key])

    check(
        step.build(batch, on_cohort=accumulate) == expected, "Prior step audit changed"
    )
    return {
        "scope": "Retrospective first-frame-clock sensitivity. An affirmative original request for current clock time and a closed frozen source and matching original native control inventory without a clock readout are required. A label, date, weekday or example value is not clock time.",
        "limits": "These are omissions on the frozen input and renderer. A registry with no clock value is an upstream limitation shared by the arms. Unconfirmed alternatives and uncaptured seats carry no new negative evidence. No independent mandatory-content review, runtime refresh check or replacement of the preregistered endpoint is implied.",
        "request_screen": screen_counts,
        "candidate_registries": registries,
        "distinct_confirmed_artifact_image_pairs": len(identities),
        "cohorts": cohorts,
        "source_sha256": {
            "prior_direct_delivery": PRIOR_SHA,
            "frozen_inputs": step.countdown.entries.MANIFEST,
            "original_request_index": step.countdown.entries.REQUEST_INDEX_SHA,
            "native_control_text": step.countdown.PINS["control_text"],
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    batch, out = args.formal_root.resolve(), args.out.resolve()
    if out.parent.parent != batch.parent or out.is_relative_to(batch):
        parser.error("Use a separate output subdirectory in custody")
    report = build(batch)
    save_once(out, report)
    print(
        json.dumps(
            {
                "screen": report["request_screen"],
                "registries": report["candidate_registries"],
                "cohorts": report["cohorts"],
            }
        )
    )
