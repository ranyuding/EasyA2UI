"""Run archived geometry replies with the same L4 content, tree and remaining stages."""

import argparse
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from . import matched_structure_repeats as history
from .fixed_content_repeats import FORMAL_PLAN, canonical, check, digest
from .formal_arm_content_yield import technical
from .formal_fixed_geometry_replay import (
    ARCHIVE,
    PAIRS_SHA,
    branch,
    frozen_engine,
    observed_stages,
    replay_tail,
)
from .formal_repair_receipts import read_exit
from .formal_stage_timing import INDEX
from .native_repeated_facts import PINS
from .paired_delivery_bounds import ROSTER, verified
from .technical_yield import read_lines

TABLE = (
    Path(__file__).resolve().parents[4]
    / "paper/out/tables/matched_geometry_repeats.json"
)
DONORS = ("L2", "L3")
PHASES = ("raw_first", "after_common_repair")


@dataclass(frozen=True)
class Draw:
    scores: dict
    wire_sha: str
    first_sha: str | None
    final_sha: str | None
    http_ms: float
    stage_ms: float


@dataclass(frozen=True)
class Pair:
    family: str
    anchor: Draw
    donor: Draw
    program: dict
    program_stage_ms: float


def med(values):
    return round(median(values), 3)


def compare(pairs):
    """A task appears only once in a particular donor-vs-anchor panel."""
    result = {
        "tasks": len(pairs),
        "families": len({p.family for p in pairs}),
        "identical_geometry_response_bytes": sum(
            p.anchor.wire_sha == p.donor.wire_sha for p in pairs
        ),
        "timing_ms": {
            "L4_geometry_http_median": med(p.anchor.http_ms for p in pairs),
            "donor_geometry_http_median": med(p.donor.http_ms for p in pairs),
            "paired_donor_minus_L4_http_median": med(
                p.donor.http_ms - p.anchor.http_ms for p in pairs
            ),
            "L4_geometry_stage_wall_median": med(p.anchor.stage_ms for p in pairs),
            "donor_geometry_stage_wall_median": med(p.donor.stage_ms for p in pairs),
            "fixed_program_geometry_stage_wall_median": med(
                p.program_stage_ms for p in pairs
            ),
        },
    }
    for phase, artifact in zip(PHASES, ("first_sha", "final_sha"), strict=True):
        matrix = Counter((p.anchor.scores[phase], p.donor.scores[phase]) for p in pairs)
        present = [
            (getattr(p.anchor, artifact), getattr(p.donor, artifact)) for p in pairs
        ]
        result[phase] = {
            "L4_and_donor_decisions": {
                "/".join(k): v for k, v in sorted(matrix.items())
            },
            "L4_fail_to_donor_pass": matrix["fail", "pass"],
            "L4_pass_to_donor_fail": matrix["pass", "fail"],
            "comparable_artifact_pairs": sum(bool(x and y) for x, y in present),
            "identical_artifact_pairs": sum(bool(x and x == y) for x, y in present),
            "fixed_program_geometry_outcomes": dict(
                sorted(Counter(p.program[phase] for p in pairs).items())
            ),
        }
    return result


def replay(engine, source, content, tree, entry, reply):
    check(
        json.loads(reply.prompt)
        == engine.model.build_messages("geometry", source, content, tree),
        "Different reconstructed geometry prompt",
    )
    run = {
        "failed_stage": None,
        "entry": entry,
        "first_native": None,
        "final_native": None,
        "exit": {"status": "not_reached", "rounds": []},
    }
    for stage in ("geometry", "theme", "emit"):
        try:
            wire = (
                reply.wire.decode("utf-8")
                if stage == "geometry"
                else engine._program_wire(stage, content, tree, source)
            )
            tree = engine.model.parse_output(stage, wire, source, content, tree)
        except engine.STAGE_ERRORS:
            if stage == "geometry":
                check(
                    reply.product is None, "A previously accepted geometry was rejected"
                )
            run.update(status="stage_rejected", failed_stage=stage)
            return run
        if stage == "geometry":
            check(
                reply.product == tree, "Model geometry differs from its frozen product"
            )
    engine._finish(tree, source, run)
    return run


def observation(engine, run, reply, stage):
    receipt = read_exit(run, engine.evidence)
    elapsed = stage["receipt"]["http_ms"]
    wall = stage["wall_ms"]
    check(
        all(
            type(x) in (int, float) and math.isfinite(x) and x >= 0
            for x in (elapsed, wall)
        ),
        "Missing original geometry timing",
    )
    return Draw(
        technical(receipt),
        digest(reply.wire),
        receipt["first_sha256"],
        receipt["final_sha256"],
        elapsed,
        wall,
    )


def build(batch):
    plan = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))
    plan_sha, cases = FORMAL_PLAN, plan["assignment"]["cases"]
    engine = frozen_engine(plan["dependencies"])
    registry = {
        row["case"]: row
        for row in read_lines(batch / ARCHIVE / "pairs.private.jsonl", PAIRS_SHA)
    }
    roster = {
        r["task_id"]: r["family"]
        for r in read_lines(batch / "analysis/roster.jsonl", ROSTER)
    }
    proofs = {
        (row["task_id"], row["arm"]): row["provenance"]
        for row in read_lines(batch / INDEX, PINS["observations"])
        if row["checkpoint"] == "raw_first"
    }
    check(
        registry.keys() == roster.keys() == {c["id"] for c in cases}, "Cohorts differ"
    )
    panels = {arm: [] for arm in DONORS}
    omissions = {arm: Counter() for arm in DONORS}
    absent_anchors = {arm: Counter() for arm in DONORS}
    seen, anchors, repeats, both_donors = set(), Counter(), {}, 0

    def read_stage(task, arm):
        proof = proofs[task, arm]
        path = batch / proof["outcome_ref"]
        record = json.loads(verified(path, proof["outcome_sha256"]))
        run = record["execution"]
        check(
            record["task"] == task
            and record["arm"] == run["arm"] == arm
            and record["plan_sha256"] == plan_sha
            and record["execution_sha256"]
            == digest(canonical(run))
            == proof["execution_sha256"],
            "Wrong frozen execution",
        )
        steps = {s["stage"]: s for s in run["stages"]}
        stage = steps.get("geometry")
        if stage is None:
            return path.parent, run, steps, None, None
        slot = path.parent / "calls/geometry"
        if stage["status"] == "callback_failed":
            return path.parent, run, steps, history.missing_prompt(slot, stage), None
        reply = history.received_reply(slot, stage)
        check(reply.request_id not in seen, "Duplicate physical geometry reply")
        seen.add(reply.request_id)
        return path.parent, run, steps, reply.prompt, reply

    for case in cases:
        task = case["id"]
        folder, original, steps, prompt, target = read_stage(task, "L4")
        paired = registry[task]
        check(
            paired["original_outcome_sha256"] == proofs[task, "L4"]["outcome_sha256"],
            "Wrong geometry anchor",
        )
        if prompt is None:
            anchors["upstream_stop"] += 1
            continue
        if target is None:
            anchors["transport_missing"] += 1
            for arm in DONORS:
                _, _, _, other, reply = read_stage(task, arm)
                if other == prompt:
                    reason = (
                        "matching_reply"
                        if reply is not None
                        else "matching_missing_reply"
                    )
                else:
                    reason = "upstream_stop" if other is None else "different_prompt"
                absent_anchors[arm][reason] += 1
            continue
        pkg = batch / "queue/package"
        name = case["file_id"] + ".json"
        request = json.loads(verified(pkg / "requests" / name, case["input_sha256"]))
        reg = json.loads(verified(pkg / "registry" / name, case["registry_sha256"]))
        check(
            reg["id"] == task and reg["input_sha"] == case["input_sha256"],
            "Wrong registered input",
        )
        source = engine.trial.source_for(request, reg["data_model"])
        check(
            digest(canonical(source)) == original["source_canonical_sha256"],
            "Wrong L4 source",
        )
        upper = observed_stages(folder, original, source, engine)
        check(
            {k: digest(canonical(upper[k])) for k in ("content", "structure")}
            == paired["upstream_sha256"],
            "Content or tree differs from the fixed-geometry benchmark",
        )
        args = (engine, source, upper["content"], upper["structure"], original["entry"])
        original_run = replay(*args, target)
        branch(
            original_run,
            paired["l4"],
            {m: folder / f"{m}_native.a2ui.jsonl" for m in ("first", "final")},
            engine.evidence,
        )
        anchor = observation(engine, original_run, target, steps["geometry"])
        anchors["reproduced_physical_reply"] += 1
        alternatives = {}
        for arm in DONORS:
            _, _, ds, donor_prompt, donor = read_stage(task, arm)
            if donor_prompt != prompt:
                omissions[arm][
                    "upstream_stop" if donor_prompt is None else "different_prompt"
                ] += 1
            elif donor is None:
                omissions[arm]["matched_prompt_without_reply"] += 1
            else:
                check(
                    all(ds[k]["product"] == upper[k] for k in ("content", "structure")),
                    "Matched messages hide a different upstream product",
                )
                result = replay(*args, donor)
                alternatives[arm] = observation(engine, result, donor, ds["geometry"])
        if not alternatives:
            continue
        program = replay_tail(*args)
        registered = branch(
            program,
            paired["program_geometry"],
            {
                m: batch / ARCHIVE / f"{task}_{m}_native.jsonl"
                for m in ("first", "final")
            },
            engine.evidence,
        )
        scores = dict(
            zip(
                PHASES,
                [registered["first_technical"], registered["final_technical"]],
                strict=True,
            )
        )
        program_ms = paired["program_geometry_ms"]
        check(
            type(program_ms) in (int, float)
            and math.isfinite(program_ms)
            and program_ms >= 0,
            "Missing original program geometry-stage time",
        )
        for arm, obs in alternatives.items():
            panels[arm].append(Pair(roster[task], anchor, obs, scores, program_ms))
        both_donors += len(alternatives) == 2
        repeats[task] = (roster[task], [anchor, *alternatives.values()], scores)
    union = {
        "tasks": len(repeats),
        "families": len({r[0] for r in repeats.values()}),
        "with_both_donors": both_donors,
    }
    for phase in PHASES:
        groups = Counter()
        for family, draws, program in repeats.values():
            statuses = {draw.scores[phase] for draw in draws}
            state = (
                "both_pass_and_fail"
                if {"pass", "fail"} <= statuses
                else "/".join(sorted(statuses))
            )
            groups[state, program[phase]] += 1
        union[phase] = {f"{k[0]} | {k[1]}": v for k, v in sorted(groups.items())}
    return {
        "scope": "Exploratory natural repeats of L4 geometry on the original assigned cohort. One sealed reply per independent provider request. Only exact within-task geometry message matches enter donor panels. Both model branches use L4's original content, tree, program theme, emitter and exit; the program comparison reproduces the previously archived same-tree substitution.",
        "limits": "The donor panels overlap. The union counts distinct tasks and their registered families. Missing replies have no observed decision. The returned model alias is verified; the deployed service revision is unknown. No new visual or complete-delivery judgment.",
        "timing_scope": "Historical geometry-stage wall clocks include generation and stage output validation, ending before theme, emit and common exit. HTTP durations measure the model request separately. Program stage clocks come from the sealed same-tree run. Neither clock measures end-to-end delivery.",
        "registered_parameters": plan["parameters"],
        "source_sha256": {
            "plan": plan_sha,
            "roster": ROSTER,
            "observations": PINS["observations"],
            "fixed_tree_pairs": PAIRS_SHA,
        },
        "L4_anchors": dict(sorted(anchors.items())),
        "donors_given_missing_L4_reply": {
            arm: dict(sorted(counts.items())) for arm, counts in absent_anchors.items()
        },
        "donors_given_physical_L4_reply": {
            a: {
                "not_paired": dict(sorted(omissions[a].items())),
                "paired": compare(panels[a]),
            }
            for a in DONORS
        },
        "unique_matched_tasks_by_observed_model_outcomes_and_program_outcome": union,
        "new_model_calls": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    report = build(args.batch.resolve())
    if args.emit_aggregate:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        check(
            report == json.loads(TABLE.read_bytes()),
            "Independent replay differs from published counts",
        )
        print("Verified matched geometry repeats.")
