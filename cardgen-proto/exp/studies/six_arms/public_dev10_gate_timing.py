"""Recompute the anonymous paired L5c timings, optionally rebuilding from sealed custody."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median

POLICIES = ("joint", "common_only")
RECEIPT_SHA = "c35a8e5fa7605fd08a25ab71ba87ac0276ab71cca958e46d777be94bb67c4db8"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_verified(path, expected):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, "Custody digest differs")
    return json.loads(raw)


def summarize(observations):
    require(len(observations) == 10, "Expected ten paired tasks")
    for row in observations:
        require(
            set(row) == {"complete_upstream", *POLICIES},
            "Unexpected observation fields",
        )
        require(type(row["complete_upstream"]) is bool, "Unknown upstream status")
        for policy in POLICIES:
            item = row[policy]
            require(
                set(item) == {"local_ns", "feasible", "historical_http_ms"},
                "Unexpected timing fields",
            )
            times, n, http = (
                item["local_ns"],
                item["feasible"],
                item["historical_http_ms"],
            )
            require(
                len(times) == 5 and all(type(t) is int and t > 0 for t in times),
                "Invalid local timings",
            )
            require(type(n) is int and 0 <= n <= 14, "Invalid feasible count")
            require(
                type(http) in (int, float)
                and math.isfinite(http)
                and http >= 0
                and (http > 0) == (n > 1),
                "Historical service inconsistent with routing",
            )
    require(
        sum(r["complete_upstream"] for r in observations) == 7, "Unexpected case mix"
    )
    groups = {
        "all_ten": observations,
        "complete_upstream": [r for r in observations if r["complete_upstream"]],
        "incomplete_upstream": [r for r in observations if not r["complete_upstream"]],
    }
    result = {}
    for policy in POLICIES:
        result[policy] = {}
        for name, group in groups.items():
            items = [r[policy] for r in group]
            local = [median(x["local_ns"]) / 1e6 for x in items]
            http = [x["historical_http_ms"] for x in items]
            estimated = [a + b for a, b in zip(local, http)]
            count = [x["feasible"] for x in items]
            result[policy][name] = {
                "n": len(count),
                "empty": count.count(0),
                "single": count.count(1),
                "multiple": sum(n > 1 for n in count),
                "success": sum(n > 0 for n in count),
                "local_ms_median": round(median(local), 6),
                "local_ms_mean": round(mean(local), 6),
                "local_ms_total_of_case_medians": round(sum(local), 6),
                "observed_historical_http_ms_sum": round(sum(http), 3),
                "estimated_local_plus_historical_http_ms_median": round(
                    median(estimated), 6
                ),
                "estimated_local_plus_historical_http_ms_mean": round(
                    mean(estimated), 6
                ),
                "estimated_local_plus_historical_http_ms_sum": round(sum(estimated), 6),
            }
    return result


def packet(observations):
    return {
        "schema": "dev10-original-gate-timing-v1",
        "scope": "Warm single-process, five interleaved rounds per task and policy. Start with identical in-memory frozen content and source and the original fourteen skeletons. End with no feasible option or the selected in-memory A2UI. Excludes planning, external evidence hashing and device rendering.",
        "policies": {
            "joint": "commercial and common renderer",
            "common_only": "common renderer",
        },
        "aggregation": "Take each task's median local nanoseconds, then summarize tasks equally including empty menus. Historical HTTP is reused only for byte-identical requests from the original selector; local plus historical HTTP is a compositional estimate. No new model calls or device runs.",
        "observations": observations,
        "summary": summarize(observations),
    }


def from_custody(folder):
    receipt = read_verified(folder / "receipt.json", RECEIPT_SHA)
    raw = read_verified(folder / "per_case.private.json", receipt["per_case_sha256"])
    require(len(raw) == 100, "Expected five rounds, ten tasks and two policies")
    observations = []
    for ordinal in sorted({r["ordinal"] for r in raw}):
        row = {}
        for policy in POLICIES:
            rows = sorted(
                (r for r in raw if r["ordinal"] == ordinal and r["policy"] == policy),
                key=lambda r: r["round"],
            )
            require(
                [r["round"] for r in rows] == list(range(1, 6)), "Incomplete rounds"
            )
            first = rows[0]
            if not row:
                row["complete_upstream"] = first["strict_upstream"]
            require(
                row["complete_upstream"] == first["strict_upstream"],
                "Strata differ across policies",
            )
            keys = (
                "feasible",
                "choice",
                "native_sha256",
                "strict_upstream",
                "service_ms",
            )
            require(
                all(r[k] == first[k] for r in rows for k in keys),
                "Outcome differs across rounds",
            )
            require(
                bool(first["feasible"]) == (first["native_sha256"] is not None),
                "Missing selected output",
            )
            row[policy] = {
                "local_ns": [r["local_ns"] for r in rows],
                "feasible": len(first["feasible"]),
                "historical_http_ms": first["service_ms"],
            }
        observations.append(row)
    # Break original task order. Preserve pairing and chronological order of each timing vector.
    observations.sort(
        key=lambda r: tuple(r["joint"]["local_ns"] + r["common_only"]["local_ns"])
    )
    data = packet(observations)
    require(
        data["summary"] == receipt["summary"],
        "Recomputed aggregates differ from sealed study",
    )
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--public", type=Path, required=True, help="Anonymous JSON table"
    )
    parser.add_argument(
        "--from-custody",
        type=Path,
        help="Folder with sealed receipt and per-case timing",
    )
    parser.add_argument(
        "--write", action="store_true", help="Create the public table from custody"
    )
    args = parser.parse_args()
    if args.write and not args.from_custody:
        parser.error("--write requires --from-custody")
    if args.from_custody:
        expected = from_custody(args.from_custody)
        if args.write:
            with args.public.open("x", encoding="utf8", newline="\n") as f:
                json.dump(expected, f, indent=2, ensure_ascii=False, allow_nan=False)
                f.write("\n")
        require(
            json.loads(args.public.read_bytes()) == expected,
            "Public table differs from custody",
        )
    public = json.loads(args.public.read_bytes())
    require(
        public == packet(public["observations"]), "Public aggregate or schema differs"
    )
    print("Verified ten anonymous pairs and five timing rounds per policy.")


if __name__ == "__main__":
    main()
