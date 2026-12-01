"""Join audited browser pixels, native controls and frozen six-arm execution times."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from six_arms.formal_deadline_native import (
    ARMS,
    ENDPOINT,
    NATIVE_LEDGER,
    POINTS,
    TABLES,
    TECH_LEDGER,
    before,
    join,
    point_comparison,
    read,
    require,
)
from six_arms.web_geometry_inputs import load_inputs

STAGES = ("raw_first", "after_common_repair")
TABLE = TABLES / "formal_pixel_deadline.json"


def checked(file, expected):
    raw = Path(file).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, "Frozen audit digest differs")
    return json.loads(raw)


def classification(record):
    state = record["state"]
    if state not in {"measured", "partial"}:
        return "pixel_unassessed"
    count = record["node_count"]
    require(type(count) is int and count >= 0, "Invalid measured text count")
    clip, clean = record["established_any"], record["ink_clean"]
    require(type(clip) is bool and type(clean) is bool, "Invalid pixel outcome")
    require(not (clip and clean), "Clipped card marked clean")
    if not count:
        return "no_text"
    if clip:
        return "confirmed_clip"
    if state == "measured" and clean and record["both_zero_ink"] == 0:
        return "clean"
    return "pixel_unassessed"


def collect(audits, expected):
    """Check each audited seat and keep only its validated (size, digest) observation."""
    seats, artifacts = {}, {}
    for index, rendered in audits:
        for row in index:
            slot = (row["task"], row["arm"], row["stage"])
            key = row["key"]
            require(
                slot not in seats
                and slot in expected
                and (row["size"], key) == expected[slot],
                "Audit and frozen input identify different artifacts",
            )
            seats[slot] = key
            if key is not None:
                require(key in rendered, "Emitted artifact lacks an audit record")
                observed = classification(rendered[key])
                require(
                    artifacts.setdefault(key, observed) == observed,
                    "Independent measurements disagree on a shared artifact",
                )
    require(seats.keys() == expected.keys(), "Pixel audit does not cover the full grid")
    return {
        slot: artifacts[key] if key is not None else "no_artifact"
        for slot, key in seats.items()
    }, artifacts


def stage_counts(rows, native, tasks):
    counts = {}
    for moment in STAGES:
        counts[moment] = {}
        for arm in ARMS:
            outcomes = Counter(rows[t, arm, moment] for t in tasks)
            joint = Counter(
                (native[t, arm, moment], rows[t, arm, moment]) for t in tasks
            )
            counts[moment][arm] = {
                "assigned": len(tasks),
                "pixel_outcomes": dict(sorted(outcomes.items())),
                "crossed_with_native_controls": {
                    key: {status: joint[state, status] for status in sorted(outcomes)}
                    for key, state in (
                        ("native_control_pass_observed", True),
                        ("native_control_pass_not_observed", False),
                    )
                },
            }
    return counts


def limits(rows, tasks, grid):
    axes = (
        "technical",
        "native_control",
        "browser_text_clean",
        "native_and_browser",
        "technical_native_and_browser",
    )
    time_rows = {}
    for slot, row in grid.items():
        clean = rows[(*slot, "after_common_repair")] == "clean"
        joint = clean and row["native_control"]
        time_rows[slot] = row | {
            "browser_text_clean": clean,
            "native_and_browser": joint,
            "technical_native_and_browser": row["technical"] and joint,
        }
    last = max(max(8, s["second"] or 0) for s in grid.values())
    curve = [
        {
            "seconds": sec,
            **{
                axis: {
                    arm: sum(before(time_rows[t, arm], axis, sec) for t in tasks)
                    for arm in ARMS
                }
                for axis in axes
            },
        }
        for sec in range(last + 1)
    ]
    points = [
        point_comparison(tasks, time_rows, sec, a, b, endpoint="native_and_browser")
        for sec, a, b in POINTS
    ]
    return curve, points


def report(batch, audit_files):
    exact = {
        (s.task, s.arm, s.checkpoint): (
            s.size,
            f"{s.size}:{s.artifact_sha256}" if s.path is not None else None,
        )
        for s in load_inputs(batch)
    }
    require(len(exact) == 2628, "Wrong checkpoint inventory")
    audits = [
        (checked(index, index_sha), checked(artifacts, artifacts_sha))
        for index, artifacts, index_sha, artifacts_sha in audit_files
    ]
    rows, artifacts = collect(audits, exact)
    native_rows = read(batch, NATIVE_LEDGER)
    native = {
        (r["task_id"], r["arm"], r["checkpoint"]): r["complete_no_leaf_box_issue"]
        for r in native_rows
    }
    require(
        native.keys() == exact.keys(),
        "Native controls do not cover the same checkpoints",
    )
    for row in native_rows:
        slot = row["task_id"], row["arm"], row["checkpoint"]
        size, key = exact[slot]
        require(
            type(row["complete_no_leaf_box_issue"]) is bool
            and (f"{size}:{row['artifact_sha256']}" if row["artifact_sha256"] else None)
            == key,
            "Native controls are attached to a different rendered artifact",
        )
    tasks, grid = join(
        read(batch, "analysis/roster.jsonl"),
        read(batch, TECH_LEDGER),
        native_rows,
        read(batch, ENDPOINT),
    )
    curve, points = limits(rows, tasks, grid)
    return {
        "scope": "Observed offline high-contrast browser text self-clipping and native control observations on sealed artifacts, not complete delivery. Executor time is measured before capture and pixel audit.",
        "assigned_per_arm_per_checkpoint": len(tasks),
        "unique_size_digest_pairs": len(artifacts),
        "unique_pixel_outcomes": dict(sorted(Counter(artifacts.values()).items())),
        "audit_inputs": [
            {"seat_index_sha256": i, "artifact_observations_sha256": a}
            for _, _, i, a in audit_files
        ],
        "checkpoints": stage_counts(rows, native, tasks),
        "terminal_by_inclusive_executor_deadline": curve,
        "native_and_browser_point_comparisons": points,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument(
        "--audit",
        action="append",
        nargs=4,
        required=True,
        metavar=("INDEX", "RESULT", "INDEX_SHA", "RESULT_SHA"),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report(args.batch, args.audit)
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    else:
        require(
            result == json.loads(TABLE.read_bytes()), "Published pixel summary differs"
        )
    print(json.dumps(result["terminal_by_inclusive_executor_deadline"][5:9]))


if __name__ == "__main__":
    main()
