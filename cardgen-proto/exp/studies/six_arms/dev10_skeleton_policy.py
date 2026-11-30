"""Paired offline policy replay with the same per-skeleton commercial adjudicator."""

import argparse
import json
import socket
import sys
from collections import Counter
from pathlib import Path
from statistics import mean, median
from time import perf_counter_ns
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms import commercial_skeleton_census as census
from six_arms import dev10_packing_supplement as sealed
from six_arms.fixed_content_repeats import check, digest

ARMS = ("L5b", "L5c")


def requested(arm, count):
    return count > 0 if arm == "L5b" else count > 1


def select(arm, offered, payload, historical):
    check(arm in ARMS, "Unknown selection policy")
    check(len(offered) == len(set(offered)), "Duplicate selector option")
    if not offered:
        return None, "empty", None
    if not requested(arm, len(offered)):
        return offered[0], "sole", None
    matches = [row for row in historical if row["messages"] == payload]
    if not matches or len({r["id"] for r in matches}) != 1:
        return None, "unobserved", None
    matched = next((r for r in matches if r["arm"] == arm), matches[0])
    check(matched["id"] in offered, "Historical choice outside exact menu")
    return matched["id"], "exact_replay", matched


def save(path, value):
    raw = (
        value
        if isinstance(value, bytes)
        else (
            json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode()
    )
    if path.exists():
        check(path.read_bytes() == raw, "Existing immutable private evidence differs")
    else:
        with path.open("xb") as f:
            f.write(raw)


def historical_responses(batch, task):
    result = []
    for arm, base in (("L5b", "outputs"), ("L5c", "commercial_only/outputs")):
        seat = batch / base / task / arm
        folder = seat / "calls/pick"
        if not folder.is_dir():
            continue
        stamp = sealed.read(folder / "seal.json")
        message = (folder / "messages.json").read_bytes()
        response = (folder / "response.txt").read_bytes()
        call = sealed.read(folder / "call.json", stamp["receipt_sha256"])
        check(
            stamp["state"] == "completed"
            and digest(message) == stamp["messages_sha256"]
            and digest(response) == stamp["raw_sha256"]
            and call == sealed.read(seat / "result.json")["model_receipt"]
            and call["physical_attempts"] == 1
            and call["http_status"] == 200
            and call["returned_model"] == "deepseek-flash",
            "Unverified historical choice",
        )
        import pilot

        obj = pilot.model._load(response.decode().strip())
        check(set(obj) == {"id"}, "Unusable recorded response")
        result.append(
            {
                "messages": message,
                "id": obj["id"],
                "arm": arm,
                "http_ms": call["http_ms"],
                "call_sha256": stamp["receipt_sha256"],
            }
        )
    return result


def adjudicate(arm, content, source, historical):
    import catalog14
    import pilot

    start = perf_counter_ns()
    menu = catalog14.build_menu(content, source)
    options = menu
    judgements = []
    if arm == "L5c":
        judgements = census.catalogue(menu, content, source)
        passed = {row["id"] for row in judgements if row["selected"]}
        options = [op for op in menu if op["id"] in passed]
    payload = pilot.wire(
        [
            {"role": "system", "content": pilot.PICK},
            {
                "role": "user",
                "content": pilot.wire(
                    {
                        "content": content,
                        "choices": [pilot.choice_desc(o) for o in options],
                    }
                ),
            },
        ]
    ).encode()
    offered = [op["id"] for op in options]
    chosen, reason, call = select(arm, offered, payload, historical)
    if arm == "L5b" and chosen:
        judgements = census.catalogue(menu, content, source, only=chosen)
    selected = next((v for v in judgements if v["id"] == chosen), None)
    local_ns = perf_counter_ns() - start
    passed = selected is not None and selected["raw"] is not None
    missing = selected["trials"][-1]["missing_arguments"] if passed else None
    return {
        "offered": offered,
        "choice": chosen,
        "reason": reason,
        "passed": passed,
        "missing_arguments": missing,
        "possible": passed
        or (reason == "unobserved" and (arm == "L5b" or bool(offered))),
        "message_sha256": digest(payload) if requested(arm, len(offered)) else None,
        "native_sha256": digest(selected["raw"]) if passed else None,
        "local_ns": local_ns,
        "http_ms": call["http_ms"] if call else None,
        "reused_call_sha256": call["call_sha256"] if call else None,
        "calls_needed": requested(arm, len(offered)),
        "trials": sum(len(v["trials"]) for v in judgements),
        "compiler_calls": sum(
            t["compiler_invocations"] for v in judgements for t in v["trials"]
        ),
    }, judgements


def serialize(catalog, blob_dir):
    result = []
    for item in catalog:
        packed = {
            "id": item["id"],
            "description": item["description"],
            "registered_fillings": item["registered_fillings"],
            "selected": item["selected"],
            "trials": [],
        }
        for trial in item["trials"]:
            record = {k: v for k, v in trial.items() if k != "raw"}
            if trial["raw"] is not None:
                save(blob_dir / (trial["native_sha256"] + ".jsonl"), trial["raw"])
            packed["trials"].append(record)
        result.append(packed)
    return result


def decisions(catalog):
    return {
        row["id"]: [
            (
                t["filling"],
                t["passed"],
                t["rows_sha256"],
                t["native_sha256"],
                tuple(t["missing_arguments"]),
                t["compiler_invocations"],
            )
            for t in row["trials"]
        ]
        for row in catalog
    }


def previous_differs(previous, seat):
    return (
        previous["status"] == "pass",
        previous.get("choice"),
        previous.get("native_sha256"),
    ) != (seat["passed"], seat["choice"], seat["native_sha256"])


def summary(rows):
    report = {}
    for group, records in (
        ("all_ten", rows),
        ("complete_upstream", [r for r in rows if r["strict"]]),
        ("incomplete_upstream", [r for r in rows if not r["strict"]]),
    ):
        arms = {}
        for arm in ARMS:
            seats = [r[arm] for r in records]
            full = [s for s in seats if s["reason"] != "unobserved"]
            local = [median(s["local_ns"]) / 1e6 for s in full]
            composed = [local[i] + (s["http_ms"] or 0) for i, s in enumerate(full)]
            arms[arm] = {
                "assigned": len(seats),
                "observed_pass": sum(s["passed"] for s in seats),
                "conditional_pass_upper": sum(s["possible"] for s in seats),
                "passes_with_arguments": sum(
                    s["missing_arguments"] == [] for s in seats
                ),
                "calls_required": sum(s["calls_needed"] for s in seats),
                "selection_unobserved": sum(s["reason"] == "unobserved" for s in seats),
                "historical_http_replays": sum(
                    s["reason"] == "exact_replay" for s in seats
                ),
                "zero": sum(not s["offered"] for s in seats),
                "one": sum(len(s["offered"]) == 1 for s in seats),
                "multiple": sum(len(s["offered"]) > 1 for s in seats),
                "trial_evaluations_per_round": sum(s["trials"] for s in seats),
                "compiler_invocations_per_round": sum(
                    s["compiler_calls"] for s in seats
                ),
                "prior_enhanced_native_status_or_choice_changed": sum(
                    s["old_changed"] for s in full
                ),
                "prior_default_only_native_status_or_choice_changed": sum(
                    s["old_default_changed"] for s in full
                ),
                "timing_observed_n": len(full),
                "local_ms_median": round(median(local), 3) if full else None,
                "estimated_local_plus_historical_http_ms_median": round(
                    median(composed), 3
                )
                if full
                else None,
                "estimated_local_plus_historical_http_ms_mean": round(mean(composed), 3)
                if full
                else None,
            }
        pairs = Counter(
            (
                "unobserved"
                if any(r[a]["reason"] == "unobserved" for a in ARMS)
                else "both"
                if all(r[a]["passed"] for a in ARMS)
                else "b_only"
                if r["L5b"]["passed"]
                else "c_only"
                if r["L5c"]["passed"]
                else "neither"
            )
            for r in records
        )
        report[group] = {
            "arms": arms,
            "paired": {
                k: pairs[k]
                for k in ("both", "b_only", "c_only", "neither", "unobserved")
            },
            "planning_http_ms_median": round(
                median(r["planning_ms"] for r in records), 3
            ),
        }
    return report


def run(batch, out):
    import importlib

    sys.path[:0] = [str(batch / "runtime"), str(batch / "supplement_v2")]
    pilot = importlib.import_module("pilot")
    catalog14 = importlib.import_module("catalog14")
    plan = sealed.read(
        batch / "planning/index.json", sealed.PINS["planning/index.json"]
    )
    sealed.source_evidence(batch, plan, pilot.DEV, catalog14.CLOUD.parents[1])
    tasks = {r["task_id"]: r["index"] for r in plan["rows"]}
    index = sealed.read(
        batch / "supplement_v2/paired_index.json",
        sealed.PINS["supplement_v2/paired_index.json"],
    )
    previous = sealed.load_index(
        batch / "supplement_v2", index, ("paired_baseline", "paired_enhanced"), tasks
    )
    out.mkdir(parents=True, exist_ok=False)
    blobs = out / "native"
    blobs.mkdir()
    rows = []
    for r in plan["rows"]:
        task = r["task_id"]
        c, s, strict, ch, sh = pilot.load_case(r)
        prior = previous[True, "L5b", task]
        check(
            (ch, sh, strict) == tuple(prior[k] for k in sealed.METADATA),
            "Frozen source differs",
        )
        menu = catalog14.build_menu(c, s)
        rows.append(
            {
                "task": task,
                "content": c,
                "source": s,
                "content_sha256": ch,
                "source_sha256": sh,
                "strict": strict,
                "menu_sha256": digest(pilot.wire(menu).encode()),
                "planning_ms": sealed.read(Path(r["case_dir"]) / "receipt.json")[
                    "wall_ms"
                ],
            }
        )
    save(
        out / "registration.private.json",
        {
            "source_sha256": {
                p.name: sealed.sha(p) for p in (Path(__file__), Path(census.__file__))
            },
            "policy": "Same serialized eligible descriptions and order; trial default then each registered alternate within each skeleton. L5b picks from eligible, L5c from passing. Reuse only identical sealed selector text.",
            "paired_source_pin": sealed.PINS["supplement_v2/paired_index.json"],
            "commercial_source": sealed.VENDOR_COMMIT,
            "rounds": 5,
            "rows": [
                {
                    k: r[k]
                    for k in (
                        "task",
                        "content_sha256",
                        "source_sha256",
                        "strict",
                        "menu_sha256",
                    )
                }
                for r in rows
            ],
        },
    )
    records = {
        r["task"]: {k: r[k] for k in ("task", "strict", "planning_ms")} for r in rows
    }

    def denied(*args, **kwargs):
        raise RuntimeError("Network access forbidden in offline replay")

    with (
        patch.object(socket, "socket", side_effect=denied),
        patch.object(socket, "getaddrinfo", side_effect=denied),
    ):
        for r in rows:
            menu = catalog14.build_menu(r["content"], r["source"])
            record = records[r["task"]]
            record["catalogue"] = serialize(
                census.catalogue(menu, r["content"], r["source"]), blobs
            )
        census_file = out / "candidate_verdicts.private.json"
        save(
            census_file,
            [
                {"task": r["task"], "catalogue": r["catalogue"]}
                for r in records.values()
            ],
        )
        sealed.check_inputs_and_cards(batch, previous, tasks)
        for r in rows:
            r["calls"] = historical_responses(batch, r["task"])
        for turn in range(6):
            first = turn * 3 % len(rows)
            for j, r in enumerate(rows[first:] + rows[:first]):
                task = r["task"]
                record = records[task]
                for arm in ARMS if (j + turn) % 2 == 0 else ARMS[::-1]:
                    seat, judgements = adjudicate(
                        arm, r["content"], r["source"], r["calls"]
                    )
                    locked = decisions(record["catalogue"])
                    fresh = decisions(judgements)
                    check(
                        all(locked[name] == v for name, v in fresh.items())
                        and (arm != "L5c" or locked == fresh),
                        "Timed adjudication changed a sealed candidate",
                    )
                    if seat["reason"] == "unobserved" and arm == "L5b":
                        seat["possible"] = any(
                            x["selected"] for x in record["catalogue"]
                        )
                    observed = seat.pop("local_ns")
                    if turn == 0:
                        old = previous[True, arm, task]
                        original = previous[False, arm, task]

                        record[arm] = dict(
                            **seat,
                            local_ns=[],
                            old_changed=previous_differs(old, seat),
                            old_default_changed=previous_differs(original, seat),
                        )
                    else:
                        check(
                            all(value == record[arm][k] for k, value in seat.items()),
                            "Outcome drift between repeats",
                        )
                        record[arm]["local_ns"].append(observed)
                if turn == 0:
                    for arm in ARMS:
                        s = record[arm]
                        if s["choice"]:
                            slot = next(
                                x for x in record["catalogue"] if x["id"] == s["choice"]
                            )
                            x = slot["trials"][-1]
                            check(
                                (x["native_sha256"] if x["passed"] else None)
                                == s["native_sha256"],
                                "Chosen artifact differs between independent and full adjudication",
                            )
    private = list(records.values())
    save(out / "rows.private.json", private)
    save(
        out / "integrity.private.json",
        {
            path.name: sealed.sha(path)
            for path in (
                out / "registration.private.json",
                census_file,
                out / "rows.private.json",
            )
        },
    )
    return {
        "schema": "dev10-per-skeleton-commercial-selection-v1",
        "scope": "Post-hoc paired development replay. The same sealed default-then-alternate assignment is available for each original skeleton. Descriptions shown to the model describe the original skeleton and default slots, including when an alternative filling eventually renders. L5b asks on every nonempty eligible menu. L5c trials all eligible names, asks only for multiple feasible names, and reuses the selected trial output. This contrasts the full routing policies, including conditional model invocation. All source values remain frozen.",
        "measurement": "Independent per-policy runs use the same renderer, source and adjudicator. Compile counts exclude the offline verdict registry, warm-up, repeated timing rounds and verification. One warm-up and five interleaved measured rotations per task include refusals; evidence checks and device capture are outside the clock. Shared planning HTTP is separate. Local time plus exact-request historical HTTP is a composite estimate. No new service calls, screenshots or human scores.",
        "cohorts": summary(private),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--batch", type=Path, required=True)
    cli.add_argument("--new-vault", type=Path, required=True)
    cli.add_argument("--public", type=Path, required=True)
    cli.add_argument(
        "--check",
        action="store_true",
        help="Compare new anonymous counts with the existing public table. Timings vary.",
    )
    a = cli.parse_args()
    packet = run(a.batch, a.new_vault)
    save(a.new_vault / "summary.json", packet)
    if a.check:
        old = sealed.read(a.public)
        for group in packet["cohorts"].values():
            for stats in group["arms"].values():
                for k in list(stats):
                    if "_ms_" in k:
                        stats.pop(k)
        for group in old["cohorts"].values():
            for stats in group["arms"].values():
                for k in list(stats):
                    if "_ms_" in k:
                        stats.pop(k)
        check(packet == old, "Non-timing comparison differs")
    else:
        save(a.public, packet)
    print("Checked both policies on ten frozen plans.")


if __name__ == "__main__":
    main()
