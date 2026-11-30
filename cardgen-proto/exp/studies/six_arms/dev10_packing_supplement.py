"""Recompute the development-only commercial skeleton packing supplement from sealed receipts."""

import argparse
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path, PureWindowsPath
from statistics import mean, median

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms.fixed_content_repeats import check, digest

PINS = {
    "planning/index.json": "2a59ef199f19d1f3e5e667624d932d760790210dc5a82c81624c1fe48ebbfa47",
    "supplement_v2/paired_index.json": "c3972c7d86f2bb933079afa09295fa777513cf449bd71eeb2a233fdf43378310",
    "supplement_v2/run_index.json": "be1ab62c9218612ce985305a319cd972a4b1d6710b89e0e2e2e9362b973e074f",
    "supplement_v2/device/coverage.private.json": "a333bdd7284961bce485da29ed47123a87ed1a17c1e2ed1bcd8542f7c47908e8",
}
ARMS = ("L5b", "L5c")
METADATA = ("content_sha256", "source_sha256", "strict_upstream")
TRIAL_FILES = (
    "planning/plan_dev10.py",
    "runtime/catalog14.py",
    "runtime/wide_empty_probe.py",
    "runtime/pilot.py",
    "runtime/commercial_endpoint.py",
    "supplement_v2/packing.py",
    "supplement_v2/fidelity.py",
    "supplement_v2/run_comparison.py",
    "supplement_v2/device_check.py",
    "visual/collect.py",
)
STAGED_FILES = (
    "commercial_pair_dev/artifact_audit.py",
    "emit_fidelity.py",
    "entry_repair_dev/entry_repair.py",
    "harness_v2/model_stages.py",
    "harness_v2/program_stages.py",
    "harness_v2/trial.py",
    "preregistration/staged_runner/stage_execution.py",
    "preregistration/staged_runner/transport.py",
    "shared_repair_dev/evaluate_dev.py",
    "shared_repair_dev/native_repair.py",
)
TRIAL_SHA = "9783706bd0e58da3eaf1e8027f934d63c35b208b4c0327666d7eee12715f3d31"
STAGED_SHA = "933b4ec7ebaadb0252480d5b4eb7275bfbd8a043ba78c1a6c5c0e708bba8b4c1"
VENDOR_COMMIT = "be66c6f12d839f788388c1f327b5669ab9641e43"
VENDOR_TREE_SHA = "31756def6d43ba163df7aaf40c9055d9d41dea4456ab35b8978e3b9fcbb9769c"
CAPTURE_SHA = "0c8fce8ca7760115a8986540d7616a23ef3da7f1febbca625243f9bdf52bee5b"


def read(path, expected=None):
    raw = path.read_bytes()
    if expected is not None:
        check(digest(raw) == expected, "Receipt digest mismatch")
    return json.loads(raw)


def sha(path):
    return digest(path.read_bytes())


def source_files(root, files, expected):
    values = {name: sha(root / name) for name in files}
    manifest = json.dumps(values, sort_keys=True, separators=(",", ":")).encode("utf8")
    check(digest(manifest) == expected, "Source snapshot checksum differs")
    return values


def source_evidence(root, plan, staged_source, commercial_source):
    qualified = read(
        root / "catalog14_qualification.private.json",
        "c69ad0930e56f6d36c965dc03eda9485b837fcd0b5c3af74432373c02c3f5367",
    )
    legacy = read(
        root / "qa/four_arm_verified.private.json",
        "633308fc7aefd6589c8d8937d239edde601790ff9380ecc599e1df6fc9bc808b",
    )
    files = source_files(root, TRIAL_FILES, TRIAL_SHA)
    for name in ("catalog14.py", "wide_empty_probe.py", "pilot.py"):
        check(
            files["runtime/" + name] == legacy["runtime_source_sha"][name],
            "Archived adapter checksum mismatch",
        )
    check(
        files["runtime/catalog14.py"] == qualified["menu_sha256"],
        "Menu hash differs from qualification",
    )
    helper = Path(__file__).resolve().parents[1] / "fixed_layout/capture.py"
    check(sha(helper) == CAPTURE_SHA, "Capture helper differs from archived evidence")
    if staged_source is not None:
        source_files(staged_source, STAGED_FILES, STAGED_SHA)
    if commercial_source is not None:

        def git(*args):
            return subprocess.check_output(["git", "-C", str(commercial_source), *args])

        scope = "widget_service/cloud"
        check(
            git("rev-parse", "HEAD").decode().strip() == VENDOR_COMMIT,
            "Commercial revision differs",
        )
        check(
            not git("status", "--porcelain", "--untracked-files=normal", "--", scope),
            "Commercial tree modified",
        )
        check(
            digest(git("ls-tree", "-r", "-z", "HEAD", "--", scope)) == VENDOR_TREE_SHA,
            "Commercial tree differs",
        )
        converter = (
            commercial_source / scope / "services/compact/compact_dsl_a2ui_converter.py"
        )
        check(
            sha(converter) == qualified["native_converter_sha256"],
            "Compiler differs from original qualification",
        )
    return {
        "scope": "Post-run implementation inventory. Earlier receipt-backed identifiers are listed separately. "
        "The external source snapshots are verifiable with the two optional CLI arguments. "
        "The initial live pass is accounted for by receipts; the current runner is the paired replay version.",
        "hash_rule": "File hashes cover original bytes; group hashes cover sorted compact UTF-8 JSON mapping relative paths to SHA-256.",
        "paired_implementation": {"files_sha256": files, "group_sha256": TRIAL_SHA},
        "imported_staged_python_modules": {
            "files": list(STAGED_FILES),
            "group_sha256": STAGED_SHA,
        },
        "commercial_checkout": {
            "commit": VENDOR_COMMIT,
            "scope": "widget_service/cloud",
            "sha256_of_git_ls_tree_recursive_nul": VENDOR_TREE_SHA,
        },
        "earlier_receipt_pins": {
            "ux_spec_sha256": qualified["ux_spec_sha256"],
            "converter_entrypoint_sha256": qualified["native_converter_sha256"],
            "information_plan_source_sha256": plan["planner_source_sha"],
            "information_plan_prompt_sha256": plan["prompt_sha"],
            "native_capture_helper_sha256": CAPTURE_SHA,
        },
    }


def load_index(folder, index, folders, tasks):
    rows = {}
    expected = {
        (upgrade, arm, task)
        for upgrade in (False, True)
        for arm in ARMS
        for task in tasks
    }
    for entry in index["results"]:
        upgrade = entry["enhanced"]
        parts = PureWindowsPath(entry["receipt"]).parts
        check(
            len(parts) == 4
            and parts[0] == folders[upgrade]
            and parts[3] == "result.json",
            "Invalid receipt location",
        )
        arm, task = parts[1:3]
        key = (upgrade, arm, task)
        check(
            key in expected and key not in rows,
            "Unexpected or repeated development seat",
        )
        data = read(folder.joinpath(*parts), entry["sha256"])
        check(
            (data["arm"], data["task"], data["case"]) == (arm, task, tasks[task]),
            "Index and seat differ",
        )
        rows[key] = data
    check(rows.keys() == expected, "Incomplete paired allocation")
    return rows


def check_inputs_and_cards(root, rows, tasks):
    for task in tasks:
        for arm in ARMS:
            old, new = (rows[upgrade, arm, task] for upgrade in (False, True))
            original_dir = root / "commercial_only/outputs" / task / arm
            original = read(original_dir / "result.json")
            plan = root / "planning/cases" / task
            if not old["strict_upstream"]:
                plan /= "incomplete_owner_replay_only"
            frozen = (
                sha(plan / "content.json"),
                sha(plan / "selected_source.json"),
                old["strict_upstream"],
            )
            for receipt in (old, new, original, rows[False, ARMS[0], task]):
                check(
                    tuple(receipt[k] for k in METADATA) == frozen,
                    "Four seats require the same fixed input",
                )
            for field in ("status", "choice", "native_sha256"):
                check(
                    old.get(field) == original.get(field),
                    "Baseline differs from original commercial run",
                )
            for mode, row in (("baseline", old), ("enhanced", new)):
                directory = root / "supplement_v2" / ("paired_" + mode) / arm / task
                is_pass = row["status"] == "pass"
                check(
                    row["status"] in {"failed", "pass"}
                    and is_pass == (row["choice"] in row["feasible"]),
                    "Wrong verdict",
                )
                native = directory / "native.jsonl"
                check(
                    native.is_file() == is_pass,
                    "Missing or unexpected selected artifact",
                )
                if is_pass:
                    check(
                        sha(native) == row["native_sha256"],
                        "Native bytes differ from selected artifact",
                    )
                model = row["model"]
                row["eligible_count"] = len(original["eligible"])
                if model["required"]:
                    source = (
                        root
                        / ("outputs" if arm == "L5b" else "commercial_only/outputs")
                        / task
                        / arm
                    )
                    read(source / "calls/pick/call.json", model["receipt_sha256"])
                check(
                    model["new"] == 0
                    and math.isclose(
                        row["layout_ms"],
                        row["local_ms"] + model["historical_ms"],
                        abs_tol=0.001,
                    ),
                    "Paired timing must use local computation plus archived selection",
                )
            if old["status"] == "pass":
                check(
                    new.get("native_sha256")
                    == old["native_sha256"]
                    == sha(original_dir / "commercial-native.jsonl"),
                    "Previously successful artifact changed",
                )


def check_frames(root, rows, coverage):
    expected = {
        task: row
        for (up, arm, task), row in rows.items()
        if up and arm == "L5c" and row["status"] == "pass"
    }
    sources = {
        "fresh_supplement": [root / "supplement_v2/device/captures"],
        "frozen_host_capture": [
            root / "visual/captures",
            root / "zero_fit_audit/device/captures",
        ],
    }
    observed = set()
    origins = Counter()
    warned = 0
    for record in coverage["records"]:
        task = record["task"]
        check(
            task in expected and task not in observed,
            "Unmatched or repeated first-frame evidence",
        )
        observed.add(task)
        seat = expected[task]
        origin = record["origin"]
        files = [
            p
            for base in sources[origin]
            for p in (base / task).rglob("receipt.json")
            if sha(p) == record["receipt_sha256"]
        ]
        check(len(files) == 1, "Expected one matching capture receipt")
        path = files[0]
        native = read(path)
        check(
            native["capture_helper_sha256"] == CAPTURE_SHA,
            "Capture receipt records another helper",
        )
        check(
            native["task"] == task
            and native["host"] == record["host"] == coverage["host"]
            and native["content_sha256"]
            == record["content_sha256"]
            == seat["content_sha256"],
            "Wrong device/input",
        )
        check(
            native["input_sha256"]
            == record["native_sha256"]
            == seat["native_sha256"]
            == native["input_return_sha256"]
            == sha(path.parent / "received-input.jsonl"),
            "Device readback differs",
        )
        check(
            native["screenshot_sha256"]
            == record["screenshot_sha256"]
            == sha(path.parent / "card.png")
            and native["status"] == "captured"
            and native["terminal"]["state"] == record["terminal"]
            and record["terminal"] in {"READY", "READY_WITH_WARNINGS"},
            "Missing captured first frame",
        )
        origins[origin] += 1
        warned += record["terminal"] == "READY_WITH_WARNINGS"
    check(
        observed == set(expected) and coverage["first_frame_only"],
        "First frames do not cover qualifying seats",
    )
    return {
        "qualified_l5c_first_frames": len(observed),
        "with_host_warnings": warned,
        **dict(sorted(origins.items())),
    }


def execution_overhead(folder, runs):
    request_ids = set()
    by_arm = Counter({arm: 0 for arm in ARMS})
    for (up, arm, task), row in runs.items():
        model = row["model"]
        if model["new"]:
            path = (
                folder
                / ("results" if up else "baseline_replay")
                / arm
                / task
                / "calls/pick/call.json"
            )
            receipt = read(path)
            check(
                receipt == model["live_receipt"]
                and receipt["http_status"] == 200
                and receipt["physical_attempts"] == model["new"] == 1,
                "Physical request ledger differs",
            )
            check(
                receipt["request_id"] not in request_ids, "Duplicate physical request"
            )
            request_ids.add(receipt["request_id"])
            by_arm[arm] += 1
    return dict(by_arm)


def tie_break_evidence(folder, rows):
    folder = folder / "tie_break"
    pins = {
        "timing_receipt": (
            "timings.private.json",
            "d9921851d7be704780e21c8be22848c97a88d2f91eefbd80824c47316c752026",
        ),
        "different_choice_frames": (
            "health.private.json",
            "fe51a2ee234e5073581bf5b68b2a6859736709caa290062fd9a1a3a870db5b70",
        ),
        "timing_code": (
            "measure.py",
            "2896d46976e914d059ed3cb9232b87e594fb3d1d1c6245fa4294e3c17b5a84a8",
        ),
        "capture_check_code": (
            "check_health.py",
            "f6971c30c973e289c05a8b36ce1bdb3ff013e4418a9fed1660e9746a604ba910",
        ),
    }
    for file, expected in pins.values():
        check(sha(folder / file) == expected, "Tie-break receipt or script differs")
    timings = read(folder / pins["timing_receipt"][0])
    frames = read(folder / pins["different_choice_frames"][0])
    runs = {(r["case"], r["rep"], r["policy"]): r for r in timings["readings"]}
    repeats = timings["local_repeats_per_case_per_policy"]
    seats = [r for (up, arm, _), r in rows.items() if up and arm == "L5c"]
    policies = ("conditional", "first")
    check(
        len(runs) == len(timings["readings"]) == len(seats) * len(policies) * repeats,
        "Missing or repeated tie-break timing",
    )
    choices = Counter()
    per_task_times = {policy: [] for policy in policies}
    for seat in seats:
        signatures = {}
        for policy in policies:
            samples = [runs[seat["case"], rep, policy] for rep in range(repeats)]
            check(
                all(r["candidate_count"] == len(seat["feasible"]) for r in samples),
                "Feasible menu changed",
            )
            expected = (
                seat["choice"]
                if policy == "conditional"
                else next(iter(seat["feasible"]), None)
            )
            outputs = {r["native_sha256"] for r in samples}
            check(
                all(r["choice"] == expected for r in samples) and len(outputs) == 1,
                "Policy changed across repeats",
            )
            signatures[policy] = outputs.pop()
            check(
                bool(signatures[policy]) == bool(expected), "Choice and artifact differ"
            )
            per_task_times[policy].append(
                median(r["estimated_with_prior_selector_ms"] for r in samples)
            )
        check(
            signatures["conditional"] == seat.get("native_sha256"),
            "Conditional policy differs from paired seat",
        )
        if not signatures["conditional"]:
            choices["neither_produced"] += 1
        elif signatures["conditional"] == signatures["first"]:
            choices["both_same_native"] += 1
        else:
            choices["both_different_native"] += 1
            for policy, branch in zip(
                policies, ("model_pick", "first_feasible"), strict=True
            ):
                check(
                    frames["arms"][branch]["sha256"] == signatures[policy],
                    "Frame and selected artifact differ",
                )
    check(
        timings["new_model_calls"] == frames["new_model_requests"] == 0,
        "Tie-break replay issued requests",
    )
    passed = choices["both_same_native"] + choices["both_different_native"]
    return {
        "scope": "Post-hoc fixed-feasible-menu comparison on the same development tasks. Visual preference was not measured.",
        "assigned": len(seats),
        "technical_pass_each_policy": passed,
        **dict(sorted(choices.items())),
        "multiple_feasible": sum(len(s["feasible"]) > 1 for s in seats),
        "repeats_per_task_policy": repeats,
        "new_model_calls": 0,
        "estimated_layout_ms_from_per_task_medians": {
            p: {"mean": round(mean(v), 3), "median": round(median(v), 3)}
            for p, v in per_task_times.items()
        },
        "source_sha256": {name: v[1] for name, v in pins.items()},
    }


def cell(rows, arm):
    passed = [r for r in rows if r["status"] == "pass"]
    result = {
        "assigned": len(rows),
        "technical_pass": len(passed),
        "selection_calls_required": sum(r["model"]["required"] for r in rows),
        "new_calls_in_paired_replay": sum(r["model"]["new"] for r in rows),
        "passing_seats_missing_action_arguments": sum(
            bool(r["missing_arguments"]) for r in passed
        ),
        "missing_action_arguments_on_passing_seats": sum(
            len(r["missing_arguments"]) for r in passed
        ),
    }
    for key in ("local_ms", "layout_ms"):
        values = [row[key] for row in rows]
        result[key] = {
            "median": round(median(values), 3),
            "mean": round(mean(values), 3),
        }
    if arm == "L5c":
        sizes = [len(row["feasible"]) for row in rows]
        key = "feasible_skeletons_per_task"
        required = sum(size > 1 for size in sizes)
    else:
        sizes = [row["eligible_count"] for row in rows]
        key = "eligible_skeletons_per_task_before_geometry"
        required = sum(size > 0 for size in sizes)
    result[key] = {
        "none": sizes.count(0),
        "one": sizes.count(1),
        "multiple": sum(size > 1 for size in sizes),
    }
    check(
        result["selection_calls_required"] == required,
        "Model-selection trigger differs from menu count",
    )
    return result


def anonymous_observations(folder, tasks, rows, runs, coverage):
    """Keep only paired verdict frequencies. Other observation windows have no shared row order."""
    from six_arms.public_dev10_packing import METHODS

    timings = read(folder / "tie_break/timings.private.json")
    by_policy = {(s["case"], s["policy"], s["rep"]): s for s in timings["readings"]}
    blocks = {}
    for stratum, strict in (("strict_upstream", True), ("owner_incomplete", False)):
        subset = [
            t for t in tasks if rows[False, "L5b", t]["strict_upstream"] == strict
        ]
        counts = Counter()
        methods = {}
        for task in subset:
            marks = "".join(
                "1" if rows[up, arm, task]["status"] == "pass" else "0"
                for up in (False, True)
                for arm in ARMS
            )
            first, model = (
                by_policy[tasks[task], policy, 0]["native_sha256"]
                for policy in ("first", "conditional")
            )
            check(bool(first) == bool(model), "Tie-break feasibility mismatch")
            tie = (
                "neither_produced"
                if first is None
                else ("both_same_native" if first == model else "both_different_native")
            )
            counts[marks, tie] += 1
        for method in METHODS:
            mode, arm = method.split("_")
            group = [rows[mode == "enhanced", arm, t] for t in subset]
            sizes = [
                r["eligible_count"] if arm == "L5b" else len(r["feasible"])
                for r in group
            ]
            methods[method] = {
                key: sorted(r[key] for r in group) for key in ("local_ms", "layout_ms")
            }
            methods[method].update(
                menu_class=sorted(min(size, 2) for size in sizes),
                missing_arguments_on_pass=sorted(
                    len(r["missing_arguments"]) for r in group if r["status"] == "pass"
                ),
                new_calls=sum(r["model"]["new"] for r in group),
            )
        blocks[stratum] = {
            "paired_verdict_frequencies": [[v, *k] for k, v in sorted(counts.items())],
            "methods": methods,
        }
    repeats = timings["local_repeats_per_case_per_policy"]
    source_times = {
        policy: sorted(
            sorted(
                by_policy[case, policy, rep]["estimated_with_prior_selector_ms"]
                for rep in range(repeats)
            )
            for case in tasks.values()
        )
        for policy in ("first", "conditional")
    }
    capture_counts = Counter(
        (r["origin"], r["terminal"] == "READY_WITH_WARNINGS")
        for r in coverage["records"]
    )
    return {
        "schema": "dev10-anonymous-packing-v1",
        "method_order": list(METHODS),
        "readme": {
            "paired_verdict_frequencies": "[frequency, four acceptance bits in method_order, first-feasible vs conditional output identity].",
            "method_arrays": "Each array is sorted separately. Array positions do not correspond across fields, methods or observation windows.",
            "menu_class": "0 = no skeleton, 1 = one, 2 = at least two. L5b is before geometry; L5c is after screening.",
            "times": "All times in ms. local_ms was measured offline; layout_ms includes the archived selection time when used.",
            "missing_arguments_on_pass": "One count per successful seat, also sorted independently.",
            "tie_break": "Each unlabelled five-value row is one case's five local measurements plus archived selector time when required. Repetitions and rows are sorted separately for each policy.",
            "capture_frequencies": "[frequency, original-frame source category, host warning present].",
            "preliminary_calls_per_policy_window": "Physical calls in the preliminary baseline and enhanced windows. Excluded from paired replay.",
        },
        "strata": blocks,
        "tie_break": {
            "repeats_per_task_policy": repeats,
            "new_calls": timings["new_model_calls"],
            "layout_ms": source_times,
        },
        "capture_frequencies": [[v, *k] for k, v in sorted(capture_counts.items())],
        "preliminary_calls_per_policy_window": {
            arm: [
                sum(runs[up, arm, task]["model"]["new"] for task in tasks)
                for up in (False, True)
            ]
            for arm in ARMS
        },
    }


def same_artifact_timing(rows, tasks):
    pairs = []
    for task in tasks:
        left, right = (rows[True, arm, task] for arm in ARMS)
        if left["status"] == right["status"] == "pass" and left["native_sha256"] == right["native_sha256"]:
            pairs.append((left, right))
    if not pairs:
        return {"pairs": 0}
    return {
        "pairs": len(pairs),
        "l5b_median_ms": round(median(b["layout_ms"] for b, _ in pairs), 3),
        "l5c_median_ms": round(median(c["layout_ms"] for _, c in pairs), 3),
        "median_paired_l5b_minus_l5c_ms": round(median(b["layout_ms"] - c["layout_ms"] for b, c in pairs), 3),
        "pairs_where_only_l5b_requested_selection": sum(b["model"]["required"] and not c["model"]["required"] for b, c in pairs),
        "pairs_where_both_requested_selection": sum(b["model"]["required"] and c["model"]["required"] for b, c in pairs),
    }


def build(root, staged_source=None, commercial_source=None, public_observations=None):
    root = Path(root)
    plan, paired, live, coverage = [
        read(root / file, expected) for file, expected in PINS.items()
    ]
    tasks = {r["task_id"]: r["index"] for r in plan["rows"]}
    check(
        len(tasks) == len(plan["rows"]) == 10, "Expected the frozen ten-case allocation"
    )
    folder = root / "supplement_v2"
    rows = load_index(folder, paired, ("paired_baseline", "paired_enhanced"), tasks)
    runs = load_index(folder, live, ("baseline_replay", "results"), tasks)
    check_inputs_and_cards(root, rows, tasks)
    groups = {}
    for name, strict in (
        ("strict_upstream", True),
        ("all_including_conditional", False),
    ):
        groups[name] = {
            mode: {
                arm: cell(
                    [
                        r
                        for (up, a, _), r in rows.items()
                        if up == enhanced
                        and a == arm
                        and (not strict or r["strict_upstream"])
                    ],
                    arm,
                )
                for arm in ARMS
            }
            for mode, enhanced in (("baseline", False), ("enhanced", True))
        }
    result = {
        "scope": "Development replay only. The inclusive cohort contains the strict cohort and three owner-incomplete plans.",
        "timing": "Layout ms is measured local replay plus archived selector time, excluding shared planning and device rendering.",
        "endpoint": "Technical acceptance of the selected layout. Missing action arguments are reported separately.",
        "cohorts": groups,
        "enhanced_l5c_device": check_frames(root, rows, coverage),
        "preliminary_physical_requests_excluded_from_paired_table": execution_overhead(
            folder, runs
        ),
        "source_manifest_sha256": {Path(k).name: v for k, v in PINS.items()},
        "implementation": source_evidence(root, plan, staged_source, commercial_source),
        "first_feasible_vs_conditional_model_pick": tie_break_evidence(folder, rows),
        "enhanced_same_native_timing": same_artifact_timing(rows, tasks),
    }
    if public_observations is not None:
        from six_arms.public_dev10_packing import check_published, recompute

        observations = anonymous_observations(folder, tasks, rows, runs, coverage)
        check_published(recompute(observations), result)
        public_observations.write_bytes(
            (json.dumps(observations, indent=2, allow_nan=False) + "\n").encode("utf-8")
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("custodian_root", type=Path)
    parser.add_argument(
        "--public-observations",
        type=Path,
        help="Export anonymous observations for a standalone standard-library replay",
    )
    parser.add_argument(
        "--staged-source",
        type=Path,
        help="Also verify the archived staged Python modules",
    )
    parser.add_argument(
        "--commercial-source",
        type=Path,
        help="Also verify the commercial source checkout",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            build(
                args.custodian_root,
                args.staged_source,
                args.commercial_source,
                args.public_observations,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
