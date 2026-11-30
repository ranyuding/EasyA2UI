"""Verify the dev-only single-example height experiment and export anonymous paired outcomes."""

import argparse
import hashlib
import json
import math
from collections import Counter
from itertools import product
from pathlib import Path
from statistics import mean, median

DESIGN = "33c5eb09d11982fd1a2fcceea7cb96bea6a4af2d4573914821451a9ee762fd16"
METHODS = ("historical", "original", "corrected")


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(path, sha=None):
    raw = path.read_bytes()
    if sha:
        require(hashlib.sha256(raw).hexdigest() == sha, "Custody digest differs")
    return json.loads(raw)


def decision(value):
    return {True: "pass", False: "fail", None: "unknown"}[value]


def item(note):
    result, receipt = note["outcome"], note["receipt"]
    require(
        receipt["stage"] == "geometry"
        and receipt["requested_model"] == receipt["returned_model"] == "deepseek-flash"
        and receipt["http_status"] == 200
        and receipt["physical_attempts"] == 1
        and receipt["request_id"],
        "Unexpected or unmetered model call",
    )
    before = result.get("exit", {}).get("before") or []
    return {
        "first": decision(result["first"]),
        "final": decision(result["final"]),
        "status": result["status"],
        "failed_stage": result.get("failed_stage"),
        "initial_violation_codes": sorted(v["code"] for v in before),
        "http_ms": receipt["http_ms"],
        "total_tokens": receipt["usage"]["total_tokens"],
    }


def collect(folder):
    plan = read(folder / "design.json", DESIGN)
    require(
        read(folder / "freeze.json")["design_sha256"] == DESIGN,
        "Design receipt differs",
    )
    reserved = {c["task"]: c for c in plan["assigned"]}
    require(
        len(reserved) == 10 and sum(c["eligible"] for c in reserved.values()) == 9,
        "Invalid assignment",
    )
    reqs = set()
    observations = []
    for task, pair in plan["schedule"]:
        r = {"first_variant": pair[0]}
        for method in METHODS:
            branch = folder / "runs" / task / method
            note = read(branch / "evaluation.json")
            if method in pair:
                calls = branch / "calls/geometry"
                seal = read(calls / "seal.json")
                require(
                    seal["state"] == "completed"
                    and seal["messages_sha256"]
                    == reserved[task]["messages_sha256"][method]
                    and seal["raw_sha256"] == note["raw_sha256"],
                    "Invalid stage seal",
                )
                require(
                    read(calls / "call.json", seal["receipt_sha256"])
                    == note["receipt"],
                    "Receipt differs",
                )
                require(
                    hashlib.sha256((calls / "response.txt").read_bytes()).hexdigest()
                    == seal["raw_sha256"],
                    "Response differs",
                )
            else:
                require(
                    note["raw_sha256"] == reserved[task]["historical_raw_sha256"],
                    "Historical response differs",
                )
            request_id = note["receipt"]["request_id"]
            require(request_id not in reqs, "Request counted twice")
            reqs.add(request_id)
            r[method] = item(note)
        observations.append(r)
    # Suppress original identifiers and dispatch order, keep each within-task pair intact.
    observations.sort(key=lambda r: tuple(r[a]["http_ms"] for a in METHODS))
    return packet(observations)


def sign_test(n1, n2):
    n = n1 + n2
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(n1, n2) + 1)) / 2**n)


def packet(rows):
    labels = ("pass", "fail", "unknown")
    require(
        len(rows) == 9
        and Counter(x["first_variant"] for x in rows)
        == {"original": 5, "corrected": 4},
        "Missing assigned pair",
    )
    summary = {}
    for method in METHODS:
        obs = [r[method] for r in rows]
        for o in obs:
            require(
                o["first"] in labels
                and o["final"] in labels
                and math.isfinite(o["http_ms"])
                and o["http_ms"] > 0
                and type(o["total_tokens"]) is int
                and o["total_tokens"] > 0,
                "Invalid outcome",
            )
        first = Counter(o["first"] for o in obs)
        end = Counter(o["final"] for o in obs)
        summary[method] = {
            "evaluated_pairs": len(obs),
            "first": {v: first[v] for v in labels},
            "final": {v: end[v] for v in labels},
            "statuses": dict(sorted(Counter(o["status"] for o in obs).items())),
            "first_geometry_cases_by_code": dict(
                sorted(
                    Counter(
                        code for o in obs for code in set(o["initial_violation_codes"])
                    ).items()
                )
            ),
            "first_geometry_occurrences_by_code": dict(
                sorted(
                    Counter(
                        code for o in obs for code in o["initial_violation_codes"]
                    ).items()
                )
            ),
            "http_ms_median": median(o["http_ms"] for o in obs),
            "http_ms_mean": round(mean(o["http_ms"] for o in obs), 3),
            "total_tokens": sum(o["total_tokens"] for o in obs),
        }
    compared = {}
    for moment in ("first", "final"):
        counts = Counter((r["original"][moment], r["corrected"][moment]) for r in rows)
        improved, lost = counts["fail", "pass"], counts["pass", "fail"]
        compared[moment] = {
            "cells_original_to_corrected": {
                f"{a}_to_{b}": counts[a, b] for a, b in product(labels, repeat=2)
            },
            "two_sided_exact_sign_test_on_observed_discordances": sign_test(
                improved, lost
            ),
        }
    return {
        "schema": "dev10-paired-example-height-v1",
        "design_sha256": DESIGN,
        "assigned": 10,
        "eligible_original_geometry_stage": 9,
        "upstream_stopped_before_geometry": 1,
        "new_successful_http_calls": 18,
        "unknown_transport": 0,
        "separate_historical_http_calls": 9,
        "example": {
            "number_of_native_geometry_violations_by_variant": {
                "original": 2,
                "caption_only": 1,
                "value_only": 1,
                "corrected": 0,
            },
            "original_excess_vp_each": 1,
            "caption_height_vp": [23, 24],
            "value_height_vp": [34, 35],
            "changed_digits_per_system_prompt": 4,
        },
        "scope": "Post-hoc paired development sensitivity. Nine reached the original L4 geometry stage. The tenth had stopped in original content planning and contributes no invented geometry outcome. Original and corrected prompts were issued once per eligible task in the same period. Historical results are separate. Technical checks include protocol, source and frozen reference geometry. No device or visual score.",
        "parameters": {
            "model": "deepseek-flash",
            "temperature": 0,
            "thinking": False,
            "max_tokens": 8192,
            "seed": 2026113017,
            "initial_requests_per_variant_per_reached_case": 1,
            "retries": 0,
        },
        "observations": rows,
        "summary": summary,
        "concurrent_pairs": compared,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--public", type=Path, required=True)
    p.add_argument("--from-custody", type=Path)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.write and not args.from_custody:
        p.error("--write needs --from-custody")
    if args.from_custody:
        data = collect(args.from_custody)
        if args.write:
            with args.public.open("x", encoding="utf8", newline="\n") as f:
                json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
                f.write("\n")
        require(read(args.public) == data, "Published observations differ from custody")
    data = read(args.public)
    require(data == packet(data["observations"]), "Published results do not reproduce")
    print("Verified nine paired development comparisons and one upstream exclusion.")


if __name__ == "__main__":
    main()
