"""Reconstruct the overlap of feasibility and selection from the public wide-menu table."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "paper/out/tables/wide_menu_outcomes.json"
SOURCE_SHA256 = "f738c7442bd5e92ccbe1cfac54b0d075e86a5d92e115be88fc3c10af2f58ea68"
# Git stores LF; the original frozen Windows checkout used CRLF.
SOURCE_GIT_SHA256 = "e5954bb9ed865e7e926061fd4da72a94127b5e8392b94b0c8cfb469af3b2b804"
HISTOGRAM = SOURCE.with_name("wide_menu_feasible_histogram.json")
DECISIONS = "56e9346e3080e1e6b0b151f3aed770dce3a8edf930e679fc34a690635c1728ba"
INDEPENDENT = "08369f05b47dffad10d7b457e64ecc4a3d97dd327386e1368c1a37210bf82a05"


def verified(path, *pins):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() not in pins:
        raise ValueError(f"Unexpected archive: {path.name}")
    return raw


def export_frequencies(folder):
    decisions = [json.loads(line) for line in verified(folder / "decisions.private.jsonl", DECISIONS).splitlines()]
    reference = json.loads(verified(folder / "independent_rows.private.json", INDEPENDENT))
    by_task = {r["task"]: r for r in reference}
    original = [r for r in decisions if r["state"] in ("forced", "multiple")]
    if len(by_task) != len(reference) or len(original) != len(reference) or set(by_task) != {r["task_id"] for r in original}:
        raise ValueError("Original and independent menu cohorts differ")
    frequencies = Counter()
    for row in original:
        replay = by_task[row["task_id"]]
        candidates = replay["candidate"]
        if {k: v["v"] for k, v in candidates.items()} != row["oracle"] or not candidates:
            raise ValueError("Independent candidate verdicts differ")
        passed = set()
        hashes = set()
        for key, item in candidates.items():
            if item["v"] == "pass" and isinstance(item["sha"], str) and len(item["sha"]) == 64:
                passed.add(key)
                hashes.add(item["sha"])
            elif item != {"v": "fail", "sha": None}:
                raise ValueError("Missing, unknown or inconsistent native artifact")
        m, p = row["model_choice"], row["program_choice"]
        if m not in candidates or p not in candidates or row["model"] != candidates[m]["v"] or row["program"] != candidates[p]["v"]:
            raise ValueError("Original choice and candidate verdicts differ")
        both_pass_different = m in passed and p in passed and candidates[m]["sha"] != candidates[p]["sha"]
        frequencies[len(candidates), len(passed), len(hashes), both_pass_different] += 1
    return {
        "columns": ["original_options", "valid_options", "distinct_valid_native_hashes", "both_original_picks_pass_different_bytes", "tasks"],
        "rows": [[*key, n] for key, n in sorted(frequencies.items())],
        "decision_source_sha256": DECISIONS, "independent_source_sha256": INDEPENDENT,
    }


def exact_routes(histogram, data):
    cells = histogram["rows"]
    if (histogram["decision_source_sha256"], histogram["independent_source_sha256"]) != (DECISIONS, INDEPENDENT):
        raise ValueError("Unexpected candidate evidence")
    if any(not (type(n) is int and n > 0 and isinstance(diff, bool) and 0 <= distinct <= valid <= size and size > 0)
           or (diff and distinct < 2) or bool(valid) != bool(distinct) for size, valid, distinct, diff, n in cells):
        raise ValueError("Invalid candidate frequencies")
    if sum(n * size for size, _, _, _, n in cells) != data["candidate_count"] or sum(n * v for _, v, _, _, n in cells) != data["candidate_verdicts"]["pass"]:
        raise ValueError("Total candidates do not match the original publication")
    multi = [r for r in cells if r[0] > 1]
    bins = Counter()
    for _, valid, _, _, n in multi:
        bins[valid] += n
    if sum(bins.values()) != data["multiple"]["tasks"] or sum(n for s, _, _, _, n in cells if s == 1) != data["forced"]["tasks"]:
        raise ValueError("Raw single and multiple menu counts differ")
    return {
        "surviving_options_to_tasks_among_original_multi": dict(sorted(bins.items())),
        "zero": bins[0], "one": bins[1], "two_or_more": sum(n for k, n in bins.items() if k >= 2),
        "two_or_more_distinct_valid_native_artifacts": sum(n for _, _, distinct, _, n in multi if distinct >= 2),
        "original_choices_both_pass_and_different_native_artifacts": sum(n for _, _, _, diff, n in multi if diff),
        "model_requests_saved_under_conditional_rule_vs_original": bins[0] + bins[1],
        "new_post_screen_model_calls_executed": 0,
    }


def partition(section):
    """Each pair has a selection-ID agreement flag and two known technical verdicts."""
    cells = section["model_by_program"]
    count = section["tasks"]
    if section["assessed_pairs"] != count or section["families"] != count:
        raise ValueError("All original wide tasks must have independent families and known verdicts")
    both_pass = cells["pass"]["pass"]
    both_fail = cells["fail"]["fail"]
    discordant = cells["pass"]["fail"] + cells["fail"]["pass"]
    same_id = section["same_selected_id"]
    if both_pass + both_fail + discordant != count or not 0 <= same_id <= count - discordant:
        raise ValueError("Invalid paired counts or identical ID with opposite verdicts")
    return {
        "tasks": count, "same_selected_id": same_id, "different_selected_ids": count - same_id,
        "both_selected_pass": both_pass, "both_selected_fail": both_fail,
        "opposite_verdicts": discordant,
    }


def subtract(whole, subset):
    result = {key: value - subset[key] for key, value in whole.items()}
    if min(result.values()) < 0:
        raise ValueError("Contradictory counts in nested subsets")
    return result


def summarize(data):
    multiple = partition(data["multiple"])
    any_pass = partition(data["multiple_with_any_known_pass"])
    mixed = partition(data["multiple_with_known_pass_and_fail"])
    none = subtract(multiple, any_pass)
    all_pass = subtract(any_pass, mixed)
    forced = partition(data["forced"])
    if none["tasks"] != none["both_selected_fail"] or all_pass["tasks"] != all_pass["both_selected_pass"]:
        raise ValueError("A homogeneous menu contains inconsistent original choices")
    if forced["tasks"] != forced["both_selected_pass"]:
        raise ValueError("This published cohort's only forced choices pass")
    if sum(data["candidate_verdicts"].values()) != data["candidate_count"] or set(data["candidate_verdicts"]) != {"pass", "fail"}:
        raise ValueError("An unjudged candidate would make the exhaustive endpoint unknown")
    patterns = data["nonempty_menu_patterns"]
    if (all_pass["tasks"] + forced["tasks"], mixed["tasks"], none["tasks"]) != (
        patterns["pass"], patterns["pass+fail"], patterns["fail"]
    ):
        raise ValueError("Independent candidate and paired classifications disagree")

    # In the mixed stratum, opposite technical verdicts force different IDs.
    # The other differing pairs must come from either the both-pass or both-fail cell.
    free = mixed["different_selected_ids"] - mixed["opposite_verdicts"]
    mixed_both_pass_lo = max(0, free - mixed["both_selected_fail"])
    mixed_both_pass_hi = min(free, mixed["both_selected_pass"])
    complete = any_pass["tasks"]
    return {
        "scope": "Post-hoc decomposition of the fixed wide-menu benchmark. Unit: original request.",
        "source_sha256": SOURCE_SHA256,
        "raw_multiple_menus": multiple,
        "raw_multiple_by_candidate_verdicts": {"none_pass": none, "mixed": mixed, "all_pass": all_pass},
        "paired_first_choices_different_ids_and_both_pass_bounds": [
            all_pass["different_selected_ids"] + mixed_both_pass_lo,
            all_pass["different_selected_ids"] + mixed_both_pass_hi,
        ],
        "exhaustive_technical_screen": {
            "multiple_menu_denominator": multiple["tasks"], "at_least_one_feasible": complete,
            "gain_over_original_model_first_choice": complete - data["multiple"]["model"]["pass"],
            "gain_over_original_program_first_choice": complete - data["multiple"]["program"]["pass"],
            "original_assigned_denominator": data["all_assigned"]["tasks"],
            "pass_including_singleton": complete + forced["tasks"],
            "requests_with_multiple_feasible_bounds_from_published_partition": [all_pass["tasks"], complete],
        },
        "interpretation": "Exhaustive screening reuses every existing candidate verdict. Any surviving choice passes that technical gate. "
        "The public partition omits surviving option counts within mixed menus. No post-screen online call, latency, screenshot preference, or business outcome is measured here.",
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export-frequencies", type=Path, metavar="CUSTODIAN_MENU_DIR")
    args = ap.parse_args()
    if args.export_frequencies:
        report = export_frequencies(args.export_frequencies)
    else:
        source = json.loads(verified(SOURCE, SOURCE_SHA256, SOURCE_GIT_SHA256))
        report = summarize(source)
        report["conditional_route_from_archived_verdicts"] = exact_routes(json.loads(HISTOGRAM.read_bytes()), source)
        report["interpretation"] = (
            "Post-hoc offline counts reuse all frozen candidate verdicts. The original public partition "
            "gives bounds; the anonymous candidate frequencies resolve the exact conditional routing. "
            "Changed menus have no measured post-screen model decision time or preference verdict."
        )
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
