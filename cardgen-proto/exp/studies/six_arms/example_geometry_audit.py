"""Replay the shared synthetic example and audit its two Text styles on formal first artifacts.

Set SIX_ARMS_MEASURE_PY, SIX_ARMS_FONT_REGULAR and SIX_ARMS_FONT_BOLD to the
original dependencies. Run with --formal-root and optionally --output. No model,
network, device, original data edits or per-seat publication.
"""

import argparse
import copy
import json
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path, PureWindowsPath

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms.fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
from six_arms.paired_delivery_bounds import verified
from six_arms.portable_layout_engine import load_engine
from six_arms.web_geometry_inputs import load_inputs

EXAMPLE_SHA = "26406503bd93208ff3ad41dc245ea727dc845a7aa5a6588ccf96f0a95c8726fb"
MEASURED = {"no_change", "unresolved", "repaired"}
DEPENDENCIES = {
    "measure.py": "measure.py",
    "regular.ttf": "HarmonyOS_Sans_SC_Regular.ttf",
    "bold.ttf": "HarmonyOS_Sans_SC_Bold.ttf",
}
COVERAGE = (
    "assigned",
    "original_present",
    "original_exit_measured",
    "original_exit_unsupported",
    "original_exit_skipped_source",
    "independent_geometry_measurable",
    "exit_text_height_any",
    "exit_measured_one_line_text_height_any",
    "all_recorded_violations_are_matching_text_heights",
)
MATCH = (
    "style",
    "style_with_explicit_line_height",
    "style_width_and_padding",
    "original_exit_text_height",
    "original_exit_single_line_short_exactly_1vp",
    "original_exit_width_padding_and_single_line_short_exactly_1vp",
    "unmeasured_by_original_exit",
)
PROFILES = ("caption", "value")
SENSITIVITY = ("matching_width_and_padding", "typography_only_any_width")
IMPACTS = (
    "assigned",
    "modified_seats",
    "modified_leaves",
    "first_pass_original",
    "first_pass_with_edits",
    "final_pass_original",
    "final_pass_with_edits",
    "first_gained",
    "first_lost",
    "final_gained",
    "final_lost",
    "changed_seats_still_failing_first",
    "changed_seats_still_failing_final",
    "changed_seats_with_persisting_prior_violation",
    "changed_seats_with_new_violation",
    "changed_seats_with_larger_prior_violation",
    "lost_final_no_geometry_clean_trial",
    "lost_final_clean_trial_blocked_by_moved_protected_boxes",
    "lost_final_clean_trial_moved_an_edited_now_protected_box",
)


def typography(style):
    # Same defaults as native.inspect. Missing fontSize/maxLines cannot match.
    return (
        style.get("fontSize"),
        style.get("fontWeight", 400),
        style.get("lineHeight", 1.35),
        style.get("maxLines"),
        style.get("height"),
    )


def example(engine):
    native = engine.native
    raw = engine.model._example_native().encode("utf-8")
    check(digest(raw) == EXAMPLE_SHA, "The shared native demonstration changed")
    messages = native.parse(raw)
    issues, _, metrics = native.inspect(messages)
    nodes = {n["id"]: n for n in messages[1]["updateComponents"]["components"]}
    data = messages[2]["updateDataModel"]["value"]
    profiles, rows = {}, {}
    for profile in PROFILES:
        n = nodes[profile]
        s = n["styles"]
        profiles[typography(s)] = profile
        text = native.render_text(n, data)
        font = engine.program._measure()._font(s["fontSize"], s["fontWeight"] >= 600)
        rows[profile] = {
            "declared": {
                k: s[k]
                for k in (
                    "width",
                    "height",
                    "fontSize",
                    "fontWeight",
                    "lineHeight",
                    "maxLines",
                )
            },
            "padding": s.get("padding", 0),
            "reference_font": "bold",
            "reference_text_width_vp": font.getlength(text) / 4,
            "reference_lines": metrics[profile][0],
            "reference_height_vp": metrics[profile][1],
            "reference_deficit_vp": issues[(profile, "text_height")],
        }
    exits = {}
    for name, heights in (
        ("original", (23, 34)),
        ("minimum_one_line", (24, 35)),
        ("existing_repair_test_fixture", (24, 36)),
    ):
        replay = copy.deepcopy(messages)
        for n in replay[1]["updateComponents"]["components"]:
            if n["id"] in PROFILES:
                n["styles"]["height"] = heights[PROFILES.index(n["id"])]
        result = {"entry": {"status": "valid"}}
        engine._finish(replay, engine.model._EXAMPLE_SOURCE, result)
        report = result["exit"]
        exits[name] = {
            "source_check_pass": not result["first_native"]["checks"]["errors"],
            "status": report["status"],
            "before": report["before"],
            "after": report["after"],
            "rounds": [
                {
                    "accepted": r["accepted"],
                    "shifted_previously_good": r["moved_previously_valid_boxes"],
                    "edits": [
                        [v["id"], v["key"], v["old"], v["new"]] for v in r["actions"]
                    ],
                }
                for r in report["rounds"]
            ],
        }
    return profiles, {
        "native_example_sha256": EXAMPLE_SHA,
        "text_nodes": rows,
        "exit": exits,
    }


@lru_cache(maxsize=219)
def source_for_file(package, file_id):
    from six_arms.harness_v2.trial import source_for

    name = file_id + ".json"
    request = json.loads((package / "requests" / name).read_bytes())
    registry = json.loads((package / "registry" / name).read_bytes())
    return source_for(request, registry["data_model"])


def local_edit(engine, row, messages, original_issues, targets, source_sha):
    proposal = copy.deepcopy(messages)
    changed = 0
    for node in proposal[1]["updateComponents"]["components"]:
        if node["id"] in targets:
            node["styles"]["height"] += 1
            changed += 1
    check(
        changed == len(targets)
        and engine.native.material(proposal) == engine.native.material(messages),
        "Sensitivity edit changed a protected field or missed a target",
    )
    # Source is identical to the envelope/registry checked by load_inputs.
    case_dir = row.path.parent.parent
    source = source_for_file(case_dir.parent.parent / "queue/package", case_dir.name)
    check(
        digest(canonical(source)) == source_sha,
        "Reconstructed source differs from the frozen input",
    )
    outcome = {"entry": {"status": "valid"}}
    engine._finish(proposal, source, outcome)
    exit_report = outcome["exit"]
    check(
        not outcome["first_native"]["checks"]["errors"]
        and exit_report["status"] in MEASURED,
        "A size-only edit changed source acceptance or geometry support",
    )
    after = {(v["id"], v["code"]): v["excess"] for v in exit_report["before"]}
    check(
        all((n, "text_height") not in after for n in targets),
        "One-vp edit failed to correct an eligible Text's measured deficit",
    )
    clean_rounds = [r for r in exit_report["rounds"] if not r["candidate_violations"]]
    protected = [
        r
        for r in clean_rounds
        if r["moved_previously_valid_boxes"]
        and r["protected_semantics_equal"]
        and r["actions"]
    ]
    return {
        "first": not after,
        "final": outcome["status"] == "accepted",
        "persisting": bool(after.keys() & original_issues.keys()),
        "new": bool(after.keys() - original_issues.keys()),
        "clean_trial": bool(clean_rounds),
        "clean_trial_moved": bool(protected),
        "clean_trial_moved_edited": any(
            targets.intersection(r["moved_previously_valid_boxes"]) for r in protected
        ),
        "worse": any(
            after[k] > original_issues[k] for k in after.keys() & original_issues.keys()
        ),
    }


def record_sensitivity(engine, row, impact, messages, before, run, selected, measured):
    first = measured and not before
    final = run["status"] == "accepted"
    cache = {}
    for mode, ids in zip(SENSITIVITY, selected, strict=True):
        counts = impact[mode]
        counts["first_pass_original"] += first
        counts["final_pass_original"] += final
        edited_first, edited_final = first, final
        if ids:
            key = frozenset(ids)
            if key not in cache:
                cache[key] = local_edit(
                    engine, row, messages, before, key, run["source_canonical_sha256"]
                )
            replay = cache[key]
            edited_first, edited_final = replay["first"], replay["final"]
            counts["modified_seats"] += 1
            counts["modified_leaves"] += len(ids)
            counts["changed_seats_still_failing_first"] += not edited_first
            counts["changed_seats_still_failing_final"] += not edited_final
            counts["changed_seats_with_persisting_prior_violation"] += replay[
                "persisting"
            ]
            counts["changed_seats_with_new_violation"] += replay["new"]
            if final and not edited_final:
                counts["lost_final_no_geometry_clean_trial"] += not replay[
                    "clean_trial"
                ]
                counts["lost_final_clean_trial_blocked_by_moved_protected_boxes"] += (
                    replay["clean_trial_moved"]
                )
                counts["lost_final_clean_trial_moved_an_edited_now_protected_box"] += (
                    replay["clean_trial_moved_edited"]
                )
            counts["changed_seats_with_larger_prior_violation"] += replay["worse"]
        counts["first_pass_with_edits"] += edited_first
        counts["final_pass_with_edits"] += edited_final
        counts["first_gained"] += edited_first and not first
        counts["first_lost"] += first and not edited_first
        counts["final_gained"] += edited_final and not final
        counts["final_lost"] += final and not edited_final


def count_seat(engine, row, counts, hits, nodes_hit, impact, profiles):
    counts["assigned"] += 1
    for mode in SENSITIVITY:
        impact[mode]["assigned"] += 1
    if row.path is None:
        return
    counts["original_present"] += 1
    # load_inputs has already checked this receipt and original wire against the endpoint.
    run = json.loads((row.path.parent / "outcome.json").read_bytes())["execution"]
    report = run["exit"]
    measured = report["status"] in MEASURED
    if measured:
        counts["original_exit_measured"] += 1
    else:
        key = {
            "unsupported": "original_exit_unsupported",
            "skipped_source_check": "original_exit_skipped_source",
        }[report["status"]]
        counts[key] += 1
    raw = row.path.read_bytes()
    check(digest(raw) == row.artifact_sha256, "Original bytes changed during replay")
    messages = [json.loads(line) for line in raw.splitlines()]
    metrics = {}
    try:
        parsed = engine.native.parse(raw)
        issues, _, metrics = engine.native.inspect(parsed)
    except (KeyError, ValueError, TypeError, RecursionError):
        check(not measured, "Previously assessed original is no longer measurable")
    else:
        counts["independent_geometry_measurable"] += 1
        if measured:
            check(
                engine.native.issue_list(issues) == report["before"],
                "Replayed reference diagnoses differ from the frozen first-artifact receipt",
            )
        check(
            report["status"] != "unsupported",
            "Previously unsupported geometry now differs",
        )

    before = {(i["id"], i["code"]): i["excess"] for i in report.get("before") or []}
    matching_errors, flags, general = set(), set(), set()
    narrow, broad = set(), set()
    for n in messages[1]["updateComponents"]["components"]:
        if n.get("component") != "Text" or not isinstance(n.get("styles"), dict):
            continue
        s = n["styles"]
        node_id = n["id"]
        measured_height_error = before.get((node_id, "text_height"))
        single_line = bool(metrics.get(node_id) and metrics[node_id][0] == 1)
        if measured_height_error is not None:
            general.add("exit_text_height_any")
            if single_line and s.get("maxLines") == 1:
                general.add("exit_measured_one_line_text_height_any")
        profile = profiles.get(typography(s))
        if profile is None:
            continue
        categories = {"style"}
        same_box = s.get("width") == 126 and s.get("padding", 0) == 0
        if same_box:
            categories.add("style_width_and_padding")
        if "lineHeight" in s:
            categories.add("style_with_explicit_line_height")
        if not measured:
            categories.add("unmeasured_by_original_exit")
        if measured_height_error is not None:
            categories.add("original_exit_text_height")
            matching_errors.add((node_id, "text_height"))
            if measured_height_error == 1 and single_line:
                categories.add("original_exit_single_line_short_exactly_1vp")
                broad.add(node_id)
                if same_box:
                    categories.add(
                        "original_exit_width_padding_and_single_line_short_exactly_1vp"
                    )
                    narrow.add(node_id)
        for key in categories:
            for group in (profile, "either"):
                nodes_hit[group, key] += 1
                flags.add((group, key))
    if matching_errors and before.keys() == matching_errors:
        general.add("all_recorded_violations_are_matching_text_heights")
    counts.update(general)
    hits.update(flags)
    record_sensitivity(
        engine, row, impact, messages, before, run, (narrow, broad), measured
    )


def audit(batch):
    plan = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))
    pins = {PureWindowsPath(k).name: v for k, v in plan["dependencies"].items()}
    engine = load_engine()
    for key, name in DEPENDENCIES.items():
        verified(engine.native.dependency_files()[key], pins[name])
    profiles, example_results = example(engine)
    rows = [row for row in load_inputs(batch) if row.checkpoint == "raw_first"]
    totals = {}
    for arm in (*engine.trial.ARMS, "all"):
        totals[arm] = (
            Counter(),
            Counter(),
            Counter(),
            {mode: Counter() for mode in SENSITIVITY},
        )
    for row in rows:
        count_seat(engine, row, *totals[row.arm], profiles)
    for arm in engine.trial.ARMS:
        for total, arm_count in zip(totals["all"][:3], totals[arm][:3], strict=True):
            total.update(arm_count)
        for mode in SENSITIVITY:
            totals["all"][3][mode].update(totals[arm][3][mode])
    check(
        totals["all"][0]["assigned"] == 1314
        and totals["all"][0]["original_present"] == 984,
        "Unexpected first-artifact denominator",
    )
    summary = {}
    for arm, (counts, seats, nodes, impact) in totals.items():
        summary[arm] = {"coverage_seats": {key: counts[key] for key in COVERAGE}}
        for label, counter in (
            ("matching_seats", seats),
            ("matching_text_nodes", nodes),
        ):
            summary[arm][label] = {
                profile: {key: counter[profile, key] for key in MATCH}
                for profile in (*PROFILES, "either")
            }
        summary[arm]["one_vp_sensitivity"] = {
            mode: {key: impact[mode][key] for key in IMPACTS} for mode in SENSITIVITY
        }
        for mode in SENSITIVITY:
            stats = impact[mode]
            for moment in ("first", "final"):
                check(
                    stats[moment + "_pass_with_edits"]
                    - stats[moment + "_pass_original"]
                    == stats[moment + "_gained"] - stats[moment + "_lost"],
                    "Paired sensitivity totals differ",
                )
    return {
        "schema": "shared-example-geometry-audit-v1",
        "formal_plan_sha256": FORMAL_PLAN,
        "reference_dependency_sha256": {
            key: pins[name] for key, name in DEPENDENCIES.items()
        },
        "sample": "219 assigned tasks per arm; raw_first, before the common exit; 984 artifacts",
        "style_match": "Flat Text with identical numerical fontSize, fontWeight, lineHeight, maxLines and height. Absent lineHeight defaults to 1.35; explicitly-declared subset listed. Matching is independent of node id, content, role or position.",
        "width_padding_match": "Also width 126 and effective padding 0. No comparison of business text or color.",
        "post_hoc_edit": "Within each original artifact, enlarge only eligible Text heights by 1 vp. Eligibility requires matching typography, actual one-line measurement and original exit text_height exactly 1 vp. The narrow analysis also requires width 126 and padding 0. Unchanged assignments retain frozen results. Changed originals run all original source/geometry checks and the ordinary exit repair on a copy. First-pass here is the first native artifact before common exit, including upstream-entry corrections when applicable. Final-pass uses accepted exit after the ordinary repair allowance. New or larger violations compare node/code pairs on the edited first card, before ordinary repair. This does not simulate an alternative prompt response.",
        "interpretation": "Paired descriptive artifact observations. Original-exit violations are replayed using the pinned reference engine and fonts. Unreached artifacts and skipped/unsupported checks remain unassessed. Association cannot establish prompt copying, causal failure counts, native clipping or an alternative arm ranking.",
        "example": example_results,
        "arms": summary,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formal-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = (
        json.dumps(
            audit(args.formal_root), ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n"
    )
    if args.output:
        args.output.write_text(output, encoding="utf-8", newline="\n")
    else:
        print(output, end="")
