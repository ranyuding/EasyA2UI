"""Evaluate the two old gates independently; verify the anonymous table without access to the trials."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

GATES = ("neither", "commercial_only", "common_only", "both")
RESOLUTION = (
    "empty",
    "unique_old_frame",
    "unique_new_frame",
    "reused_pick_old_frame",
    "reused_pick_new_frame",
    "unresolved_changed_request",
)
STRATA = ("complete_upstream", "incomplete_upstream")
BASELINE_PIN = "633308fc7aefd6589c8d8937d239edde601790ff9380ecc599e1df6fc9bc808b"
BIN_FIELDS = [
    *GATES,
    "distinct_commercial_frames",
    "distinct_common_frames",
    "distinct_common_frames_passing_both",
    "cases",
]
SCHEMA = "development-ten-original-candidate-independent-gates-v1"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def gates(commercial, common):
    return GATES[int(commercial) + 2 * int(common)]


def summarize(strata):
    counts = Counter()
    choices = Counter()
    menus = {
        name: Counter(zero=0, single=0, multiple=0)
        for name in ("original_eligible", "commercial", "common", "both")
    }
    fixed = {name: Counter() for name in ("commercial", "common", "both")}
    additional_cases = Counter()
    resolution = Counter()
    for stratum in strata:
        ncases = 0
        for row in stratum["menu_bins"]:
            require(
                len(row) == len(BIN_FIELDS)
                and all(type(v) is int and v >= 0 for v in row),
                "Invalid menu bin",
            )
            _, commercial, common, both, dc, df, db, n = row
            require(
                n > 0
                and 0 <= db <= df <= common + both
                and db <= both
                and dc <= commercial + both,
                "Inconsistent native frame multiplicity",
            )
            require(
                bool(dc) == bool(commercial + both)
                and bool(df) == bool(common + both)
                and bool(db) == bool(both),
                "Missing native frame for a feasible candidate",
            )
            ncases += n
            for key, v in zip(GATES, row[:4], strict=True):
                counts[key] += n * v
            ns = {
                "original_eligible": sum(row[:4]),
                "commercial": commercial + both,
                "common": common + both,
                "both": both,
            }
            for name, v in ns.items():
                menu = menus[name]
                menu["zero" if not v else "single" if v == 1 else "multiple"] += n
                menu["feasible_cases"] += n * bool(v)
                menu["candidate_total"] += n * v
            for name, v in (("commercial", dc), ("common", df), ("both", db)):
                menus[name]["distinct_frame_total_across_cases"] += n * v
                menus[name]["only_one_distinct_frame"] += n * (v == 1)
                menus[name]["multiple_distinct_frames"] += n * (v > 1)
            additional_cases["newly_feasible_removing_commercial_gate"] += n * (
                common > 0 and both == 0
            )
            additional_cases["already_feasible_now_with_more_common_candidates"] += (
                n * (common > 0 and both > 0)
            )
        picks = stratum["frozen_first_choice"]
        require(
            set(picks) == {*GATES, "no_choice"}
            and all(type(v) is int and v >= 0 for v in picks.values())
            and sum(picks.values()) == ncases,
            "Invalid frozen first-choice bins",
        )
        choices.update(picks)
        resolved = stratum["common_only_selector"]
        require(
            set(resolved) == set(RESOLUTION)
            and all(type(v) is int and v >= 0 for v in resolved.values())
            and sum(resolved.values()) == ncases,
            "Invalid selector bins",
        )
        resolution.update(resolved)
    require(
        choices["no_choice"] == menus["original_eligible"]["zero"],
        "Frozen choice differs from eligible allocation",
    )
    for name, passed in (
        ("commercial", choices["commercial_only"] + choices["both"]),
        ("common", choices["common_only"] + choices["both"]),
        ("both", choices["both"]),
    ):
        fixed[name] = {
            "obtained": passed,
            "selected_and_not_obtained": sum(choices.values())
            - choices["no_choice"]
            - passed,
            "no_selection": choices["no_choice"],
        }
    frozen_picks = (
        resolution["reused_pick_old_frame"] + resolution["reused_pick_new_frame"]
    )
    singles = resolution["unique_old_frame"] + resolution["unique_new_frame"]
    require(
        (
            resolution["empty"],
            singles,
            frozen_picks + resolution["unresolved_changed_request"],
        )
        == tuple(menus["common"][k] for k in ("zero", "single", "multiple")),
        "Selector and candidate count differ",
    )
    return {
        "cases": sum(choices.values()),
        "candidate_gate_table": dict(counts),
        "L5b_observed_first_choice": fixed,
        "L5c_common_only_selection_replay": {
            "logical_model_picks": menus["common"]["multiple"],
            "reused_exact_sealed_picks": frozen_picks,
            "single_without_model": singles,
            "known_selected_common_frames": singles + frozen_picks,
            "frames_matching_an_original_same_task_arm": resolution["unique_old_frame"]
            + resolution["reused_pick_old_frame"],
            "changed_requests_without_observed_pick": resolution[
                "unresolved_changed_request"
            ],
            "new_model_calls": 0,
        },
        "L5c_feasible_menus": {n: dict(sorted(v.items())) for n, v in menus.items()},
        "effect_of_removing_commercial_gate": dict(additional_cases),
    }


def published(observations):
    require(set(observations) == set(STRATA), "Missing planning cohort")
    summary = {s: summarize([observations[s]]) for s in STRATA}
    summary["all_ten"] = summarize(list(observations.values()))
    require([summary[s]["cases"] for s in STRATA] == [7, 3], "Allocation differs")
    return {
        "schema": SCHEMA,
        "input_receipt_sha256": BASELINE_PIN,
        "scope": "All original eligible skeletons, with original bindings and trees. The commercial gate runs the historical commercial compile/acceptance checks. The common fit runs the frozen geometry, standard-font, fidelity and reference-exit checks independently.",
        "interpretation": "L5b retains its archived first choices. The common-only L5c policy keeps original order and reuses an observed pick only when the frozen selector constructs messages that match the archived L5b bytes and their sealed digest. A changed message has no observed choice. No new model call, device render, or timing inference.",
        "bin_fields": BIN_FIELDS,
        "observations": observations,
        "summary": summary,
    }


class DifferentRequest(Exception):
    """The archived response was generated for a different selector input."""


def frozen_transport(pilot, folder, trace):
    """Offer only the sealed result of the exact selector request, with no network path."""

    def replay(_folder, system, payload, decision, _record):
        require(decision == "pick", "Selector stage changed")
        request = pilot.wire(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": pilot.wire(payload)},
            ]
        ).encode("utf-8")
        trace["replay_messages_sha256"] = pilot.sha(request)
        seal = pilot.read(folder / "seal.json")
        require(
            seal["state"] == "completed"
            and pilot.read(folder / "intent.json")["messages_sha256"]
            == seal["messages_sha256"]
            and pilot.read(folder / "call.json")["http_status"] == 200,
            "Incomplete archived selection",
        )
        if (
            request != (folder / "messages.json").read_bytes()
            or pilot.sha(request) != seal["messages_sha256"]
        ):
            raise DifferentRequest
        return pilot.model._load(
            (folder / "response.txt").read_text(encoding="utf-8").strip()
        )

    return replay


def audit(batch):
    from six_arms import dev10_packing_supplement as sealed
    from six_arms.packing_projection.audit import common_fit

    plan = sealed.read(
        batch / "planning/index.json", sealed.PINS["planning/index.json"]
    )
    qa = sealed.read(batch / "qa/four_arm_verified.private.json", BASELINE_PIN)
    sys.path[:0] = [str(batch / "runtime"), str(batch / "supplement_v2")]
    import catalog14
    import commercial_endpoint
    import pilot

    sealed.source_evidence(batch, plan, pilot.DEV, catalog14.CLOUD.parents[1])
    hist = {s: Counter() for s in STRATA}
    selected = {s: Counter() for s in STRATA}
    resolution = {s: Counter() for s in STRATA}
    private = []
    blobs = {}
    for row, cert in zip(plan["rows"], qa["verified"], strict=True):
        task = row["task_id"]
        require(cert["task_id"] == task, "Frozen assignment differs")
        c, s, strict, ch, sh = pilot.load_case(row)
        stratum = STRATA[0 if strict else 1]
        menu = catalog14.build_menu(c, s)
        descriptions = [pilot.choice_desc(op) for op in menu]
        menu_hash = pilot.sha(pilot.wire(descriptions).encode())
        old = {}
        for arm in ("L5b", "L5c"):
            folder = batch / "outputs" / task / arm
            receipt = sealed.read(
                folder / "result.json", cert["arms"][arm]["file_sha256"]["result.json"]
            )
            require(
                (
                    receipt["content_sha256"],
                    receipt["source_sha256"],
                    receipt["menu_sha256"],
                    receipt["strict_upstream"],
                )
                == (ch, sh, menu_hash, strict),
                "Original run input or menu differs",
            )
            require(
                receipt["eligible"] == [op["id"] for op in menu],
                "Original option order differs",
            )
            old[arm] = receipt
        pick = old["L5b"].get("choice")
        if menu:
            folder = batch / "outputs" / task / "L5b/calls/pick"
            seal = sealed.read(folder / "seal.json")
            for file, key in (
                ("messages.json", "messages_sha256"),
                ("response.txt", "raw_sha256"),
                ("call.json", "receipt_sha256"),
            ):
                require(
                    sealed.sha(folder / file) == seal[key],
                    "Frozen selector payload digest differs",
                )
            messages = [
                {"role": "system", "content": pilot.PICK},
                {
                    "role": "user",
                    "content": pilot.wire({"content": c, "choices": descriptions}),
                },
            ]
            require(
                sealed.read(folder / "messages.json") == messages
                and sealed.read(folder / "call.json") == old["L5b"]["model_receipt"],
                "Frozen selection request differs",
            )
            require(
                pilot.model._load(
                    (folder / "response.txt").read_text(encoding="utf8").strip()
                )
                == {"id": pick}
                and pick in old["L5b"]["eligible"],
                "Frozen model selection differs",
            )
        else:
            require(
                pick is None and not old["L5b"]["model_requested"],
                "Empty menu cannot yield a choice",
            )
        trials = {}
        cc, fc, bc = set(), set(), set()
        for op in menu:
            name = op["id"]
            commercial, _ = commercial_endpoint.trial(c, s, op)
            fit = common_fit(pilot, op["tree"], c, s)
            key = gates(commercial["pass"], fit["pass"])
            joint = old["L5c"]["trials"][name]
            require(
                joint["pass"] == (key == "both"), "Original compound decision differs"
            )
            if fit["pass"]:
                fc.add(fit["native_sha256"])
            if commercial["pass"]:
                require(
                    bool(commercial["native_sha256"]),
                    "Commercial pass without native bytes",
                )
                cc.add(commercial["native_sha256"])
            if key == "both":
                require(
                    fit["native_sha256"] == joint["artifact_sha256"],
                    "Original accepted frame differs",
                )
                bc.add(fit["native_sha256"])
            trials[name] = {
                "gate": key,
                "commercial_sha": commercial["native_sha256"],
                "commercial_errors": commercial["errors"],
                "fit": fit,
            }
        require(
            old["L5c"]["feasible"]
            == [name for name, r in trials.items() if r["gate"] == "both"],
            "Original screened menu differs",
        )
        category = trials[pick]["gate"] if pick else "no_choice"
        require(
            (old["L5b"]["status"] == "pass") == (category == "both"),
            "First-choice baseline differs",
        )
        if category == "both":
            require(
                trials[pick]["fit"]["native_sha256"]
                == cert["arms"]["L5b"]["file_sha256"]["native.jsonl"],
                "Frozen L5b result bytes differ",
            )
        selected[stratum][category] += 1
        kept = [o for o in menu if trials[o["id"]]["fit"]["pass"]]
        trace = {
            "eligible_common": [o["id"] for o in kept],
            "logical_model_needed": len(kept) > 1,
        }
        selection = None
        if not kept:
            disposition = "empty"
        else:
            # Invoke the archived selection function. Replace only the network transport
            # with an exact-request replay; a different request has no observed choice.

            with patch.object(
                pilot, "get_model", side_effect=frozen_transport(pilot, folder, trace)
            ) as transport:
                try:
                    option = pilot.choose(None, kept, c, "L5c", {})
                    selection = option["id"]
                except DifferentRequest:
                    disposition = "unresolved_changed_request"
                require(
                    transport.call_count == int(len(kept) > 1),
                    "Unexpected selector request count",
                )
            if selection is not None:
                frame_sha = trials[selection]["fit"]["native_sha256"]
                matching = [
                    a
                    for a, arm in cert["arms"].items()
                    if arm["file_sha256"].get("native.jsonl") == frame_sha
                ]
                prefix = "unique" if len(kept) == 1 else "reused_pick"
                disposition = prefix + ("_old_frame" if matching else "_new_frame")
                trace.update(
                    choice=selection,
                    native_sha256=frame_sha,
                    matching_original_arms=matching,
                )
                if not matching:
                    frame = pilot.native_bytes(pilot.fit(option["tree"], c, s))
                    require(
                        pilot.sha(frame) == frame_sha, "Selected common frame differs"
                    )
                    filename = f"frames/{task}/{frame_sha}.native.jsonl"
                    blobs[filename] = frame
                    trace["new_private_frame_file"] = filename
        trace["resolution"] = disposition
        resolution[stratum][disposition] += 1
        cnt = Counter(r["gate"] for r in trials.values())
        hist[stratum][(*(cnt[k] for k in GATES), len(cc), len(fc), len(bc))] += 1
        private.append(
            {
                "task": task,
                "ordinal": row["index"],
                "strict_upstream": strict,
                "content_sha256": ch,
                "source_sha256": sh,
                "eligible_menu_sha256": menu_hash,
                "frozen_choice": pick,
                "common_only_selector": trace,
                "candidate_checks": trials,
            }
        )
    observations = {
        s: {
            "menu_bins": [[*key, n] for key, n in sorted(hist[s].items())],
            "frozen_first_choice": {v: selected[s][v] for v in (*GATES, "no_choice")},
            "common_only_selector": {v: resolution[s][v] for v in RESOLUTION},
        }
        for s in STRATA
    }
    return published(observations), private, blobs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--public", type=Path)
    mode.add_argument("--batch", type=Path)
    parser.add_argument("--new-private-output", type=Path)
    args = parser.parse_args()
    if args.public:
        require(args.new_private_output is None, "Public replay is read-only")
        packet = json.loads(args.public.read_bytes())
        require(
            published(packet["observations"]) == packet, "Published aggregate differs"
        )
        print(
            "Verified both gates and the frozen first-choice summaries on ten assigned cases."
        )
    else:
        require(
            args.new_private_output is not None, "Provide a new custody output folder"
        )
        out = args.new_private_output.resolve()
        require(
            not out.is_relative_to(args.batch.resolve()),
            "Use a new folder outside the frozen batch",
        )
        packet, private, blobs = audit(args.batch.resolve())
        out.mkdir(parents=True, exist_ok=False)
        for filename, raw in blobs.items():
            target = out / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        for filename, data in (
            ("aggregate.json", packet),
            ("candidate_gates.private.json", private),
        ):
            (out / filename).write_bytes(
                (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            )
        print(json.dumps(packet["summary"]["all_ten"], indent=2))
