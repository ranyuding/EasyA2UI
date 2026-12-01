"""Check affirmative current-date requests against the original native first frames."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from . import formal_clock_readout as clock
from . import formal_three_day_forecast as forecast
from .fixed_content_repeats import check
from .packing_projection.dev8_capacity_bounds import verified

COUNTDOWN = clock.step.countdown
PRIOR = forecast.TABLE.with_name("formal_three_day_forecast.json")
PRIOR_SHA = "75409d9274a5e363dd834a5c2c0d1b9b5054be41502b05c727898f6e5ae4265c"
TABLE = PRIOR.with_name("formal_date_readout.json")
AFFIRMATIVE = re.compile(r"(?:显示|展示)(?:当前日期|今天的日期)")
DATE_PATH = "/data/time/currentDate"
DATE_NAMES = re.compile(
    r"元旦|春节|除夕|清明|端午|中秋|重阳|冬至|国庆|元宵|圣诞|正月|腊月|闰月"
)
DATE_PART = re.compile(r"\s*(?:年|月|日|号)\s*")


def screen(batch):
    selected = {}
    for case, original, package in COUNTDOWN.verified_requests(batch):
        query = package["originalQuery"] or package["userQuery"]
        if not any(
            not clock.NEGATED.search(query[: match.start()])
            for match in AFFIRMATIVE.finditer(query)
        ):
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
            "Date registry or candidate bindings changed",
        )
        paths = {
            binding["writeResultTo"].rstrip("/") + "/" + field.lstrip("/")
            for binding in bindings
            for field in binding["candidateOutputFields"]
        }
        samples = registry["binding_samples"]
        check(
            DATE_PATH in paths and samples.get(DATE_PATH) == "示例",
            "Explicit date request does not have the registered placeholder",
        )
        selected[case["id"]] = case, samples
    check(len(selected) == 7, "Explicit current-date roster changed")
    return selected


def observe(batch, row, recorded, frames):
    case, samples = recorded
    provenance = row["provenance"]
    check(
        (
            provenance["packaged_request_sha256"],
            provenance["raw_request_sha256"],
            provenance["registry_sha256"],
        )
        == (case["request_sha256"], case["original_sha256"], case["registry_sha256"]),
        "Date observation comes from a different frozen input",
    )
    capture = provenance["capture"]
    if capture is None:
        return "no_capture", None
    raw = verified(batch / provenance["artifact_ref"], row["artifact_sha256"])
    COUNTDOWN.frames.verified_paths(batch, row, raw, frames)
    audit = frames[capture["proof_ref"]].audit
    graph, _, prefix = COUNTDOWN.surface_data(raw)
    # Reject any unparsed expression, non-whitelisted numeric field or literal
    # with numeric characters. That includes alternate calendar date paths.
    leaves = clock.closed_source(graph, samples)
    if prefix or leaves is None or audit["state"] != "all_control_text_matches":
        return "unconfirmed_source_or_alternative", None
    texts = clock.native_inventory(
        batch, capture, audit, leaves, require_original_box=False
    )
    if texts is None:
        return "unconfirmed_native_inventory", None
    if any(DATE_NAMES.search(v) or DATE_PART.fullmatch(v) for v in texts.values()):
        return "unconfirmed_source_or_alternative", None
    return "confirmed_date_absent", (
        row["artifact_sha256"],
        capture["screenshot_sha256"],
    )


def build(batch, *, on_cohort=None):
    prior = json.loads(verified(PRIOR, PRIOR_SHA))
    selected = screen(batch)
    forecast_requests, forecast_counts = forecast.screen(batch)
    check(
        forecast_counts == prior["request_scope_counts"],
        "Prior forecast roster changed",
    )
    frames = COUNTDOWN.frames.load_frame_index(batch)
    cohorts, dates, forecasts, identities = {}, {}, {}, set()

    def accumulate(key, tasks, phase, grid, states, _):
        updated = states.copy()
        for task in sorted(forecast_requests.keys() & tasks):
            for arm in COUNTDOWN.entries.ARMS:
                seat = task, arm, phase
                if seat not in forecasts:
                    forecasts[seat] = forecast.observe(
                        batch, grid[seat], forecast_requests[task], frames
                    )[1]
                if forecasts[seat] is not None:
                    check(
                        updated[seat] in {"unknown", "fail"},
                        "Forecast conflicts with pass",
                    )
                    updated[seat] = "fail"
        check(
            COUNTDOWN.previous.summarize(updated, tasks, phase)
            == prior["cohorts"][key]["delivery"],
            "Prior supported delivery states changed",
        )

        observed, added, overlap = Counter(), Counter(), Counter()
        for task in sorted(selected.keys() & tasks):
            for arm in COUNTDOWN.entries.ARMS:
                seat = task, arm, phase
                if seat not in dates:
                    dates[seat] = observe(batch, grid[seat], selected[task], frames)
                verdict, identity = dates[seat]
                observed[verdict] += 1
                if identity is None:
                    continue
                identities.add(identity)
                check(updated[seat] in {"unknown", "fail"}, "Date conflicts with pass")
                if updated[seat] == "fail":
                    overlap[arm] += 1
                else:
                    added[arm] += 1
                    updated[seat] = "fail"
        same = clock.step.previous.same
        pair_bounds = {}
        for other in ("L4", "L6"):
            flags = same.pair_rows(batch, grid, tasks, phase, other)
            summary = same.summarize(same.histogram(flags, updated, phase, other))
            pair_bounds[f"L5-{other}"] = summary["net_bounds_if_equal"]
        cohorts[key] = {
            "explicit_date_requests": len(selected.keys() & tasks),
            "observations": dict(sorted(observed.items())),
            "additional_failures_by_arm": dict(sorted(added.items())),
            "prior_failure_overlap_by_arm": dict(sorted(overlap.items())),
            "delivery": COUNTDOWN.previous.summarize(updated, tasks, phase),
            "equal_outcome_for_matching_cards_bounds": pair_bounds,
        }
        if on_cohort is not None:
            on_cohort(key, tasks, phase, grid, updated)

    check(
        clock.build(batch, on_cohort=accumulate)
        == json.loads(verified(forecast.TABLE, forecast.PRIOR_SHA)),
        "Prior clock evidence changed",
    )
    return {
        "scope": "Retrospective check of affirmative requests for the current date. The frozen currentDate field contains a placeholder. Confirm absence only in complete source text and matching same-artifact native controls, ruling out supported alternate date representations.",
        "limits": "The finding concerns the archived first frame. It does not test a later device refresh, rate the visual appearance, attribute a shared input limitation to an arm, or replace independent mandatory-content scoring. Unconfirmed alternatives and missing frames supply no new negative evidence.",
        "explicit_date_requests_with_registered_placeholder": len(selected),
        "distinct_confirmed_artifact_image_pairs": len(identities),
        "cohorts": cohorts,
        "source_sha256": {
            "prior_direct_delivery": PRIOR_SHA,
            "frozen_inputs": COUNTDOWN.entries.MANIFEST,
            "original_request_index": COUNTDOWN.entries.REQUEST_INDEX_SHA,
            "native_control_text": COUNTDOWN.PINS["control_text"],
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path, required=True)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    result = build(args.formal_root.resolve())
    if args.emit_aggregate:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        check(
            result == json.loads(TABLE.read_bytes()), "Published date evidence differs"
        )
        print(
            json.dumps(
                result["cohorts"]["219/after_common_repair"]["delivery"], indent=2
            )
        )
