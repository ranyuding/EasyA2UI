"""Apply a narrow three-day forecast check to frozen requests and native first frames."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from . import emit_fidelity as emit
from . import formal_clock_readout as clock
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import save_once, verified

TABLE = clock.TABLE.with_name("formal_clock_readout.json")
PRIOR_SHA = "ec135b2bc00b9989d3bd2d8f660f977954d6fe64613ae12235777ed7e17378de"
THREE_DAYS = re.compile(r"未来(?:三|3)天")
GENERAL = re.compile(
    r"(?:显示|展示)[^。，；\n]{0,24}当前(?:天气|温度)[^。；\n]{0,24}未来(?:三|3)天(?:的)?(?:天气)?预报"
)
FACT_LIST = re.compile(r"(?:需要)?展示的外部事实\s*[）):：]\s*(.+)", re.DOTALL)
CHINESE_DATE = re.compile(r"(?<!\d)(?:\d{4}年)?(\d{1,2})月(\d{1,2})[日号]")
DATE = re.compile(
    r"(?<!\d)(?:\d{4}[年/.-])?(\d{1,2})[月/.\-](\d{1,2})(?:[日号]|(?!\d))"
)
DAY = re.compile(r"/data/weather/daily/(\d+)/([^/]+)")
PERCENT = re.compile(r"(?<!\d)\d+(?:\.\d+)?\s*[%％]")
ALTERNATE_DAY = re.compile(
    r"今天|明天|后天|明日|后日|(?:星期|周)[一二三四五六日天]|[〇零一二三四五六七八九十]+月|(?<!\d)\d{1,2}[日号]"
)
STATIC_FORECAST = re.compile(r"晴|阴|多云|阵雨|小雨|[°℃]|\d+\s*(?:毫米|mm)")
FORECAST_FIELDS = {"condition", "temperatureRangeText", "rainProbabilityPercent"}
OTHER_NUMBER_FORMATS = {
    "/data/calendar/events/0/dtStart": re.compile(
        r"(?<!\d)\d{1,2}[:：]\d{2}(?:[:：]\d{2})?(?!\d)"
    ),
    "/data/healthSport/nightSleepDurationText": re.compile(
        r"(?<!\d)\d+\s*小时\s*\d+\s*分(?:钟)?"
    ),
}


def dates(text, rule=DATE):
    return {
        (int(m), int(d))
        for m, d in rule.findall(text)
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31
    }


def classify_request(query, samples):
    days = {m.group(1) for path in samples if (m := DAY.fullmatch(path))}
    facts = FACT_LIST.search(query)
    if facts and re.search(r"降雨概率|天气预报", facts[1]):
        requested = dates(facts[1], CHINESE_DATE)
        if len(requested) == 3 and days == {"0", "1", "2"}:
            dated_samples = [
                samples.get(f"/data/weather/daily/{i}/date") for i in range(3)
            ]
            registered = dates(" ".join(str(value) for value in dated_samples))
            if (
                len(registered) == 1
                and all(
                    isinstance(v, str) and dates(v) == registered for v in dated_samples
                )
                and not registered & requested
            ):
                return "explicit_dates_conflict", requested
    if days == {"0"} and any(
        not clock.NEGATED.search(query[: m.start()]) for m in GENERAL.finditer(query)
    ):
        return "single_source_day", set()
    return "unassessed_request_or_registry", set()


def screen(batch):
    selected, counts = {}, Counter()
    for case, original, package in clock.step.countdown.verified_requests(batch):
        query = package["originalQuery"] or package["userQuery"]
        if not THREE_DAYS.search(query):
            continue
        registry = json.loads(
            verified(
                batch / "queue/package/registry" / (case["file_id"] + ".json"),
                case["registry_sha256"],
            )
        )
        check(registry["id"] == case["id"], "Forecast registry belongs to another task")
        kind, requested = classify_request(query, registry["binding_samples"])
        if (
            original["content"]["candidateDataBindings"]
            != package["candidateDataBindings"]
        ):
            kind, requested = "unassessed_request_or_registry", set()
        counts[kind] += 1
        selected[case["id"]] = (case, kind, requested)
    return selected, dict(sorted(counts.items()))


def single_day_absence(leaves, reported_paths):
    prefixes = (
        "/data/weather/current/",
        "/data/weather/location/",
        "/data/weather/daily/0/",
    )
    if any(not path.startswith(prefixes) for path in reported_paths):
        return False
    for node in leaves.values():
        value = node["content"] if node["component"] == "Text" else node["label"]
        parts = emit.tokens(value)
        if parts is emit.UNKNOWN:
            return False
        refs = [path for typ, path in parts if typ == "path"]
        literal = "".join(text for typ, text in parts if typ == "text")
        if any(not path.startswith(prefixes) for path in refs) or THREE_DAYS.search(
            literal
        ):
            return False
        if not refs and (
            STATIC_FORECAST.search(literal)
            or ALTERNATE_DAY.search(literal)
            or PERCENT.search(literal)
            or any(ch.isnumeric() for ch in literal.replace("一键", ""))
        ):
            return False
    return True


def explicit_date_absence(texts, leaves, requested, paths):
    forecast_days = {
        m.group(1)
        for path in paths
        if (m := DAY.fullmatch(path)) and m.group(2) in FORECAST_FIELDS
    }
    if forecast_days != {"0", "1", "2"}:
        return False
    for identifier, text in texts.items():
        if dates(text) & requested:
            return False
        rest = PERCENT.sub("", DATE.sub("", text)).replace("一键", "")
        node = leaves[identifier]
        parts = emit.tokens(
            node["content"] if node["component"] == "Text" else node["label"]
        )
        if parts is emit.UNKNOWN:
            return False
        for typ, value in parts:
            if typ == "path" and value in OTHER_NUMBER_FORMATS:
                rest = OTHER_NUMBER_FORMATS[value].sub("", rest)
        if ALTERNATE_DAY.search(rest) or any(ch.isnumeric() for ch in rest):
            return False
    # A literal may split the month and day into different text nodes.
    combined = " ".join(texts[identifier] for identifier in leaves)
    compact = "".join(combined.split())
    return not dates(compact) & requested


def observe(batch, row, recorded, frames):
    case, kind, requested = recorded
    provenance = row["provenance"]
    check(
        (
            provenance["packaged_request_sha256"],
            provenance["raw_request_sha256"],
            provenance["registry_sha256"],
        )
        == (case["request_sha256"], case["original_sha256"], case["registry_sha256"]),
        "Forecast observation comes from a different frozen input",
    )
    cap = provenance["capture"]
    if cap is None:
        return "no_capture", None
    if kind == "unassessed_request_or_registry":
        return kind, None
    raw = verified(batch / provenance["artifact_ref"], row["artifact_sha256"])
    paths = clock.step.countdown.frames.verified_paths(batch, row, raw, frames)
    audit = frames[cap["proof_ref"]].audit
    graph, _, prefix = clock.step.countdown.surface_data(raw)
    leaves = clock.closed_components(graph)
    if prefix or leaves is None or audit["state"] != "all_control_text_matches":
        return "unconfirmed_alternative_or_inventory", None
    # No date in even the matching full text remains an absence if some glyphs are clipped.
    texts = clock.native_inventory(
        batch,
        cap,
        audit,
        {k: node["component"] for k, node in leaves.items()},
        require_original_box=False,
    )
    if texts is None:
        return "unconfirmed_alternative_or_inventory", None
    absent = (
        single_day_absence(leaves, paths)
        if kind == "single_source_day"
        else explicit_date_absence(texts, leaves, requested, paths)
    )
    if absent:
        return kind, (row["artifact_sha256"], cap["screenshot_sha256"])
    return "unconfirmed_alternative_or_inventory", None


def build(batch):
    prior = json.loads(verified(TABLE, PRIOR_SHA))
    selected, counts = screen(batch)
    frames = clock.step.countdown.frames.load_frame_index(batch)
    cohorts, cache, identities = {}, {}, set()

    def accumulate(key, tasks, phase, grid, states, baseline):
        check(
            baseline == prior["cohorts"][key], "Prior direct-delivery decisions changed"
        )
        updated = states.copy()
        observed, added, added_by_arm = Counter(), Counter(), Counter()
        for task in sorted(selected.keys() & tasks):
            for arm in clock.step.countdown.entries.ARMS:
                seat = task, arm, phase
                if seat not in cache:
                    cache[seat] = observe(batch, grid[seat], selected[task], frames)
                verdict, identity = cache[seat]
                observed[verdict] += 1
                if identity is None:
                    continue
                identities.add(identity)
                check(
                    states[seat] in {"unknown", "fail"},
                    "Direct forecast evidence conflicts with a pass",
                )
                if states[seat] == "unknown":
                    updated[seat] = "fail"
                    added[verdict] += 1
                    added_by_arm[arm] += 1
        same = clock.step.previous.same
        pair_bounds = {}
        for other in ("L4", "L6"):
            flags = same.pair_rows(batch, grid, tasks, phase, other)
            summary = same.summarize(same.histogram(flags, updated, phase, other))
            pair_bounds["L5-" + other] = summary["net_bounds_if_equal"]
        cohorts[key] = {
            "forecast_requests": len(selected.keys() & tasks),
            "observations": dict(sorted(observed.items())),
            "newly_confirmed_by_reason": dict(sorted(added.items())),
            "additional_failures_by_arm": dict(sorted(added_by_arm.items())),
            "delivery": clock.step.countdown.previous.summarize(updated, tasks, phase),
            "equal_outcome_for_matching_cards_bounds": pair_bounds,
        }

    check(
        clock.build(batch, on_cohort=accumulate) == prior, "Earlier clock audit changed"
    )
    return {
        "scope": "Post-hoc explicit three-day forecast requests. A one-day registered forecast with a closed native inventory supplies no alternative three-day content. A separate explicit date-list case has three candidate indices but one different registered date and no requested date visible or encoded in the complete controls.",
        "limits": "Evidence concerns the archived samples and first frame. Cases allowing an aggregate interpretation, alternate wording or unconfirmed controls remain open. Shared input insufficiency does not isolate generation-arm performance and is kept separate from the preregistered endpoint.",
        "request_scope_counts": counts,
        "distinct_confirmed_artifact_image_pairs": len(identities),
        "cohorts": cohorts,
        "source_sha256": {
            "prior_direct_delivery": PRIOR_SHA,
            **{
                k: v
                for k, v in prior["source_sha256"].items()
                if k != "prior_direct_delivery"
            },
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
                "screen": report["request_scope_counts"],
                "final": report["cohorts"]["219/after_common_repair"],
            }
        )
    )
