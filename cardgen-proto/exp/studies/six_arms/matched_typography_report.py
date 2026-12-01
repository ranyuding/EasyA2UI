"""Audit the recorded developer model and program geometry pilot, without a model."""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median

from six_arms.formal_pixel_deadline import checked, collect, require
from six_arms.paired_delivery_bounds import verified

STAGE = "after_common_repair"
ARMS = ("model", "program")
ALIGNMENT_SHA = "bed61381d9589143c2da9e00f5bcba772f7d2651240dd76d66105d74cf080a53"
TABLE = (
    Path(__file__).resolve().parents[4] / "paper/out/tables/dev_matched_typography.json"
)


def report(run, manifest_sha, seed_sha, browser, terminal_sha):
    manifest = checked(run / "manifest.private.json", manifest_sha)
    seed = checked(run / "seed.private.json", seed_sha)
    by_task = {x["task"]: x for x in seed["rows"]}
    require(
        manifest["registered"] == seed_sha
        and len(by_task) == len(manifest["rows"]) == manifest["assigned"]
        and by_task.keys() == {x["task"] for x in manifest["rows"]},
        "Missing or unmatched pilot records",
    )
    terminal = checked(browser / "terminal.private.json", terminal_sha)
    seals = terminal["seals"]
    audit = checked(
        browser / "registration.private.json", seals["registration.private.json"]
    )
    require(
        audit["seals"]["frozen_manifest_sha"] == manifest_sha
        and audit["seals"]["frozen_seed_sha"] == seed_sha,
        "Browser did not audit this pilot",
    )
    expected, receipt_ids, receipts, issues = {}, set(), [], Counter()
    for row in manifest["rows"]:
        t, size = row["task"], row["size"]
        original = by_task[t]
        require(original["size"] == size, "Size differs")
        native = row["arms"]["model"]
        call = run / "seats" / t / "model/calls/geometry"
        ledger = json.loads((call / "seal.json").read_bytes())
        require(
            ledger["state"] == "completed"
            and ledger["messages_sha256"] == original["model_message_sha256"],
            "The model geometry request differs from registration",
        )
        verified(call / "messages.json", ledger["messages_sha256"])
        verified(call / "response.txt", ledger["raw_sha256"])
        r = checked(call / "call.json", ledger["receipt_sha256"])
        require(
            r == native["receipt"]
            and r["http_status"] == 200
            and r["returned_model"] == "deepseek-flash"
            and r["physical_attempts"] == 1
            and r["finish_reason"] == "stop"
            and r["request_id"] not in receipt_ids,
            "Missing, duplicate or mismatched model receipt",
        )
        receipt_ids.add(r["request_id"])
        require(
            r["usage"]["total_tokens"]
            == r["usage"]["prompt_tokens"] + r["usage"]["completion_tokens"],
            "Token meter differs",
        )
        receipts.append(r)
        for arm in ARMS:
            slot = row["arms"][arm]
            sha, path = slot["native_sha256"], slot["native_path"]
            require(bool(sha) == bool(path), "Incomplete output evidence")
            if path:
                verified(run / path, sha)
            expected[t, arm, STAGE] = (size, f"{size}:{sha}" if sha else None)
        after = json.loads((run / "seats" / t / "model_exit.private.json").read_bytes())
        require(
            after["final_native"]["sha256"] == native["native_sha256"],
            "Model artifact changed",
        )
        issues.update({f["code"] for f in after["exit"].get("after", [])})
    rows, _ = collect(
        [
            (
                checked(browser / "index.private.json", seals["index.private.json"]),
                checked(
                    browser / "artifacts.private.json", seals["artifacts.private.json"]
                ),
            )
        ],
        expected,
    )
    alignment = checked(browser / "typography_alignment.private.json", ALIGNMENT_SHA)
    require(
        alignment["seed_sha256"] == seed_sha
        and alignment["manifest_sha256"] == manifest_sha
        and len(alignment["rows"]) == len(by_task)
        and {r["task"] for r in alignment["rows"]} == by_task.keys(),
        "Prescribed typography audit does not match the pilot",
    )
    leaf_types = Counter()
    for row in alignment["rows"]:
        for arm in ARMS:
            proof = row["arms"][arm]
            _, key = expected[row["task"], arm, STAGE]
            if key is not None:
                require(
                    key.split(":")[1] == proof["sha256"]
                    and row["leaves"]
                    == len(by_task[row["task"]]["fonts_by_leaf_ref"])
                    == sum(proof["matched_leaf_counts"].values()),
                    "Typography audit differs from the frozen fonts or artifact",
                )
                leaf_types.update(proof["matched_leaf_counts"])
    return {
        "scope": "Historical real development requests with an archived model geometry response. Both fresh branches share the same original content, component tree and archived model typography. No new formal requests.",
        "sources": {
            "seed": seed_sha,
            "manifest": manifest_sha,
            "browser_terminal": terminal_sha,
            "browser_index": seals["index.private.json"],
            "browser_artifacts": seals["artifacts.private.json"],
            "typography_alignment": ALIGNMENT_SHA,
        },
        "assigned": len(by_task),
        "excluded_upstream": len(seed["excluded"]),
        "verified_typography_controls_by_leaf_type": dict(leaf_types),
        "arms": {
            side: {
                "technical_terminal": dict(
                    sorted(
                        Counter(
                            r["arms"][side]["status"] for r in manifest["rows"]
                        ).items()
                    )
                ),
                "browser_terminal": dict(
                    sorted(Counter(rows[t, side, STAGE] for t in by_task).items())
                ),
                "layout_wall_ms_median": round(
                    median(r["arms"][side]["layout_wall_ms"] for r in manifest["rows"]),
                    4,
                ),
            }
            for side in ARMS
        },
        "paired_browser": dict(
            sorted(
                Counter(
                    rows[t, "model", STAGE] + "/" + rows[t, "program", STAGE]
                    for t in by_task
                ).items()
            )
        ),
        "model_terminal_geometry_issue_cases": dict(sorted(issues.items())),
        "model_provider_usage": {
            "physical_calls": len(receipts),
            "http_ms_median": round(median(r["http_ms"] for r in receipts), 4),
            **{
                k: sum(r["usage"][k] for r in receipts)
                for k in ("prompt_tokens", "completion_tokens", "total_tokens")
            },
        },
        "program_model_calls": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("manifest_sha")
    parser.add_argument("seed_sha")
    parser.add_argument("browser", type=Path)
    parser.add_argument("terminal_sha")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report(
        args.run, args.manifest_sha, args.seed_sha, args.browser, args.terminal_sha
    )
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    else:
        require(
            result == json.loads(TABLE.read_bytes()), "Published pilot result differs"
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
