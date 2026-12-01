"""Reconcile documented prior contact with the original six-arm roster."""

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from fixed_layout import formal_content_only_structure_bridge as prior

from . import formal_joint_delivery_tradeoff as tradeoff
from .cache_token_cost import verify_receipts
from .fixed_content_repeats import check
from .formal_input_gap_sensitivity import summarize
from .packing_projection.dev8_capacity_bounds import save_once, verified

HISTORY_SHA = "f5b0b9a17f404bd39e63502ff77beb04ddf2d045902b36fe7be05ee38b97e904"
POSTFLIGHT_SHA = "2d526f14cab7ba159d152685665b4dff917fa600b937fa74300abda1a24524b7"
STUDY = "fixed_layout_structure_geometry_report219_20261125"
TABLE = tradeoff.exact.TABLES / "formal_prior_exposure.json"


def registry_intersections(history, roster):
    wrapped = json.loads(verified(history, HISTORY_SHA))
    streams = {r["run_id"]: r["cases"] for r in wrapped["runs"]}
    check(len(streams) == len(wrapped["runs"]) == 5, "Unexpected historical registers")
    registered = streams["formal219"]
    check(
        len(registered) == len(roster)
        and {(r["family_id"], r["request_sha256"]) for r in registered}
        == {(r["family"], r["raw_request_sha256"]) for r in roster.values()},
        "The history projection uses a different formal roster",
    )
    axes = ("request_sha256", "query_fingerprint", "family_id")
    targets = {axis: {r[axis] for r in registered} for axis in axes}
    rows = {}
    for name in ("dev10", "dev92"):
        cases = streams[name]
        check(len(cases) == int(name[3:]), "Development register size changed")
        rows[name] = {
            "rows": len(cases),
            "known_target_overlap_by_identity_axis": {
                axis: sum(
                    r[axis] is not None and r[axis] in targets[axis] for r in cases
                )
                for axis in axes
            },
        }
    return rows


def load_dependency(freeze, filename):
    (entry,) = [
        (Path(name), sha)
        for name, sha in freeze["dependencies"].items()
        if Path(name).name == filename
    ]
    path, pin = entry
    return [
        json.loads(line) for line in verified(path, pin).splitlines() if line.strip()
    ], pin


def frozen_prior(root, roster, formal_start):
    freeze = json.loads(verified(root / "freeze.json", prior.FREEZE))
    seal = json.loads(verified(root / "seal.json", prior.SEAL))
    postflight = json.loads(
        verified(root / "generation_postflight.json", POSTFLIGHT_SHA)
    )
    check(
        seal["freeze_sha256"] == postflight["freeze_sha256"] == prior.FREEZE
        and postflight["seal_sha256"] == prior.SEAL
        and seal["receipts_count"]
        == len(seal["arm_receipt_sha256"])
        == 2 * len(roster),
        "Broken prior allocation or receipt seal",
    )
    prior_roster, prior_roster_sha = load_dependency(freeze, "roster.jsonl")
    tasks = {r["task_id"]: r["family_id"] for r in prior_roster}
    check(
        len(tasks) == len(prior_roster) == len(freeze["queue"]) == len(roster) == 219
        and tasks == {t: row["family"] for t, row in roster.items()}
        and tasks.keys() == {r["task_id"] for r in freeze["queue"]},
        "Prior assignments do not match the registered formal task/family pairs",
    )

    attempts, responses, rendered = set(), set(), set()
    prior_statuses = {a: Counter() for a in prior.ARMS}
    for assignment in freeze["queue"]:
        task = assignment["task_id"]
        for arm in prior.ARMS:
            rel = f"results/{task}/{arm}/receipt.json"
            receipt = json.loads(verified(root / rel, seal["arm_receipt_sha256"][rel]))
            check(
                receipt["task_id"] == task
                and receipt["cell"] == arm
                and receipt["source_row_sha256"] == assignment["input_line_sha256"]
                and receipt["first_pass"] is True
                and datetime.fromisoformat(receipt["ended_utc"]) <= formal_start,
                "Unverified earlier task or chronology",
            )
            prior_statuses[arm][receipt["status"]] += 1
            if receipt.get("artifact_sha256"):
                verified(
                    (root / rel).with_name("card.a2ui.jsonl"),
                    receipt["artifact_sha256"],
                )
                rendered.add(task)
            if arm != "model_model" or not receipt["structure"]:
                continue
            stage = receipt["structure"]
            path = (root / rel).parent / "calls/structure/call.json"
            call = json.loads(path.read_bytes())
            check(
                call["stage"] == "structure"
                and (call["prompt_sha256"], call["http_status"])
                == (stage["prompt_sha256"], stage["http_status"])
                and datetime.fromisoformat(call["started_utc"])
                <= datetime.fromisoformat(call["ended_utc"])
                <= formal_start,
                "The prior provider intent and sealed structure receipt differ",
            )
            attempts.add(task)
            if call["http_status"] == 200:
                envelope = json.loads(
                    verified(path.with_name("response.body"), call["envelope_sha256"])
                )
                response = verified(
                    path.with_name("response.txt"), call["response_sha256"]
                )
                check(
                    envelope["choices"][0]["message"]["content"].encode("utf-8")
                    == response,
                    "Earlier model response bytes differ",
                )
                responses.add(task)
    check(
        prior_statuses == postflight["arm_counts"],
        "Archived prior statuses disagree with postflight",
    )
    groups = {tasks[t] for t in attempts}
    expanded = {task for task, family in tasks.items() if family in groups}
    return {
        "registered_tasks": len(tasks),
        "registered_families": len(set(tasks.values())),
        "tasks_with_model_structure_intent": len(attempts),
        "tasks_with_model_structure_http_200": len(responses),
        "tasks_with_prior_a2ui_in_either_arm": len(rendered),
        "families_with_model_structure_intent": len(groups),
        "tasks_in_families_with_model_structure_intent": len(expanded),
        "prior_roster_sha256": prior_roster_sha,
    }, expanded


def build(batch, vault, history):
    exact = tradeoff.exact
    published = json.loads(
        verified(exact.TABLES / "formal_content_button_exact.json", tradeoff.EXACT_SHA)
    )
    published_cost = json.loads(
        verified(exact.TABLES / "six_arm_cost_frontier.json", tradeoff.COST_SHA)
    )
    roster, artifacts, joint, _ = exact.joined_decisions(batch, vault)
    check(
        exact.decision_digest(artifacts, joint)
        == published["private_seat_decisions_sha256"],
        "Earlier joint scoring changed",
    )
    times = tradeoff.signed_times(batch, artifacts)
    tradeoff.cost_panel(roster, joint, times, published_cost)
    starts = []

    def capture_start(_arm, _call, receipt, _digest):
        starts.append(datetime.fromisoformat(receipt["started_utc"]))

    verify_receipts(
        batch,
        {c["local"]: (row["arm"], c) for row in times.values() for c in row["calls"]},
        observe=capture_start,
    )
    first_formal = min(starts)
    old, reached = frozen_prior(vault / STUDY, roster, first_formal)
    outcomes = {
        "technical": {
            key: tradeoff.cost.DECISION[row["status"]] for key, row in times.items()
        },
        "three_item": {
            key[:2]: row["content"]
            for key, row in joint.items()
            if key[2] == tradeoff.FINAL
        },
        "four_item": {
            key[:2]: row["joint"]
            for key, row in joint.items()
            if key[2] == tradeoff.FINAL
        },
    }
    return {
        "scope": "Chronological identity audit and post-hoc sensitivity of the original six-arm run. An earlier fixed-content experiment assigned the same original requirement IDs and families, with different arm inputs and artifacts. A prior structure intent groups cases irrespective of HTTP return, artifact success or later formal result. The development registers enumerate documented membership only.",
        "limits": "The no-prior-intent subset still belonged to the earlier registered roster and entered its common adapter, which rejected its inputs. Its composition differs. The analysis cannot establish absence of other exposure, that an earlier artifact informed tuning, or independent held-out performance. The original 219 remain the formal denominator.",
        "registered_development_overlap": registry_intersections(history, roster),
        "prior_fixed_content": old,
        "formal_first_provider_utc_day": first_formal.date().isoformat(),
        "cohorts": {
            "prior_intent_family": summarize(sorted(reached), roster, times, outcomes),
            "outside_prior_intent_families": summarize(
                sorted(roster.keys() - reached), roster, times, outcomes
            ),
        },
        "source_sha256": {
            "history_projection": HISTORY_SHA,
            "prior_freeze": prior.FREEZE,
            "prior_seal": prior.SEAL,
            "prior_postflight": POSTFLIGHT_SHA,
            "formal_joint": tradeoff.EXACT_SHA,
            "formal_cost": tradeoff.COST_SHA,
            **tradeoff.native.SOURCE,
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("batch", "vault", "history"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    batch, vault, history = (
        path.resolve() for path in (args.batch, args.vault, args.history)
    )
    out = args.out.resolve() if args.out else None
    if out is not None and (out.parent.parent != vault or out.is_relative_to(batch)):
        parser.error("Use a separate output subdirectory in custody")
    report = build(batch, vault, history)
    if out:
        save_once(out, report)
    else:
        check(
            report == json.loads(TABLE.read_bytes()),
            "The published prior-exposure audit differs",
        )
    print(json.dumps({k: v["tasks"] for k, v in report["cohorts"].items()}))
