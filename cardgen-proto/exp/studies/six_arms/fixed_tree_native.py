"""Compare archived native control trees on the frozen L4 geometry substitution."""

import argparse
import itertools
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import native_repeated_facts as native
from six_arms import native_text_audit as text_audit
from six_arms.fixed_content_repeats import FORMAL_PLAN, check, digest
from six_arms.formal_fixed_geometry_replay import iter_pairs
from six_arms.paired_delivery_bounds import verified

HOST_PLAN = "b590ea99bc6c27578624c5ec96569435c45bf6d161f685cbbb6934d479d4fb05"
TABLE = Path(__file__).resolve().parents[4] / "paper/out/tables/fixed_tree_native.json"
METRICS = (
    "complete_controls",
    "reported_text_matches",
    "boxes_inside",
    "boxes_disjoint",
)
CHECKPOINTS = {"first": "raw_first", "final": "after_common_repair"}


def verified_or_unknown(violated, complete):
    if violated:
        return False
    return True if complete else None


def archive_tail(stored, length, prefix):
    """Recover only the registered relative subtree from a custody-machine path."""
    parts = PureWindowsPath(stored).parts
    tail = parts[-length:]
    check(
        len(tail) == length and tail[0] == prefix and ".." not in parts,
        "Unexpected archive receipt path",
    )
    return Path(*tail)


def control_metrics(batch, observation, historic, window):
    """Use the frozen all-control endpoint; inspect boundaries separately on the same nodes."""
    capture = observation["provenance"]["capture"]
    record = native.check_capture(batch, observation, historic)
    check(record["layout_sha256"], "Matched formal capture lacks a control tree")
    proof = batch / record["proof"]
    receipt = json.loads(verified(proof, capture["proof_sha256"]))
    check(
        receipt["foreground"]["window"].split()[0] == window
        and receipt["terminal"]["state"] in {"READY", "READY_WITH_WARNINGS"},
        "Matched capture has the wrong foreground or incomplete host state",
    )
    tree = json.loads(
        verified(proof.parent / "native-layout.json", record["layout_sha256"])
    )
    r = receipt["terminal"]["cropPx"]
    crop = (r["left"], r["top"], r["left"] + r["width"], r["top"] + r["height"])
    controls = text_audit.control_index(tree, crop)
    return observed_metrics(record, controls, crop)


def observed_metrics(record, controls, crop):
    """Use the same observable meaning of text, boxes and missing controls on each capture."""
    leaves = record["leaf_evidence"]
    boxes = []
    for node, expected in leaves.items():
        rows = controls.get(node, [])
        if (
            len(rows) == 1
            and rows[0].get("type") == expected["kind"]
            and rows[0].get("visible") == "true"
        ):
            box = text_audit.box(rows[0].get("bounds"))
            if box and box[0] < box[2] and box[1] < box[3]:
                boxes.append(box)
    found_all = bool(leaves) and len(boxes) == len(leaves)
    text_states = {v["native_state"] for v in leaves.values()}
    return {
        "complete_controls": record["complete"],
        "reported_text_matches": verified_or_unknown(
            "native_text_differs" in text_states, text_states == {"match"}
        ),
        "boxes_inside": verified_or_unknown(
            any(not native.inside(box, crop) for box in boxes), found_all
        ),
        "boxes_disjoint": verified_or_unknown(
            any(native.overlaps(a, b) for a, b in itertools.combinations(boxes, 2)),
            found_all,
        ),
    }


def catalog(batch):
    host = json.loads(verified(batch / "native_live/assignment.json", HOST_PLAN))
    catalog = json.loads(
        verified(
            batch / "native_live/capture_index.private.json",
            native.PINS["capture_index"],
        )
    )
    check(
        catalog["state"] == "complete"
        and catalog["queue_sha256"] == host["queue_sha256"],
        "Wrong native batch",
    )
    observations = native.checked_rows(
        batch / "pre_score_evidence/endpoint/observations.private.jsonl",
        native.PINS["observations"],
    )
    historic = native.checked_rows(
        batch
        / "pre_score_evidence/native_control_text_20261128/control_text.private.jsonl",
        native.PINS["control_text"],
    )
    audits = {r["proof"]: r for r in historic}
    check(
        {PureWindowsPath(key).as_posix() for key in audits}
        == {
            archive_tail(c["proof"], 7, "native_live").as_posix()
            for c in catalog["captures"]
        },
        "Native archive and control audits disagree",
    )
    cases = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))["assignment"][
        "cases"
    ]
    assignment = {c["id"]: c for c in cases}
    index = defaultdict(list)
    for o in observations:
        capture = o["provenance"]["capture"]
        if capture:
            task, prov = o["task_id"], o["provenance"]
            check(
                prov["packaged_request_sha256"] == assignment[task]["input_sha256"]
                and prov["registry_sha256"] == assignment[task]["registry_sha256"]
                and o["checkpoint"] in audits[capture["proof_ref"]]["phases"],
                "Source or registry mismatch",
            )
            index[task, o["artifact_sha256"]].append(o)
    return host["host"]["window_name"], audits, index


def summarize(pairs, phase, batch, window, audits, index, cache):
    count = Counter()
    metric_pairs = {name: Counter() for name in METRICS}
    by_technical, origins, disagreement, incomplete_states = (
        Counter(),
        Counter(),
        Counter(),
        Counter(),
    )
    for row in pairs:
        stats, source_arms = {}, set()
        unconfirmed_leaf_states = {}
        for side in ("model", "program"):
            data = row[side][phase]
            captures = {}
            if data is not None:
                count[side + "_artifacts"] += 1
                for o in index[row["task"], digest(data)]:
                    if side == "model" and (
                        o["arm"] != "L4" or o["checkpoint"] != CHECKPOINTS[phase]
                    ):
                        continue
                    proof = o["provenance"]["capture"]["proof_ref"]
                    if proof not in cache:
                        cache[proof] = control_metrics(batch, o, audits[proof], window)
                    captures[proof] = cache[proof]
                    if side == "program":
                        source_arms.add(o["arm"])
            if captures:
                count[side + "_with_image_and_tree"] += 1
                count[side + "_with_multiple_receipts"] += len(captures) > 1
                unconfirmed_leaf_states[side] = {
                    leaf["state"]
                    for proof in captures
                    for leaf in audits[proof]["leaves"]
                    if leaf["state"] != "match"
                }
                stats[side] = {}
                for name in METRICS:
                    values = {r[name] for r in captures.values()}
                    disagreement[side + "_" + name] += len(values) > 1
                    stats[side][name] = next(iter(values)) if len(values) == 1 else None
        if all(row[s][phase] is not None for s in ("model", "program")):
            count["both_artifacts"] += 1
            paired = len(stats) == 2
            by_technical[
                (
                    row["model"][phase + "_technical"],
                    row["program"][phase + "_technical"],
                    paired,
                )
            ] += 1
            if paired:
                count["both_image_and_tree"] += 1
                origins["+".join(sorted(source_arms))] += 1
                for side in ("model", "program"):
                    if stats[side]["complete_controls"] is False:
                        for state in unconfirmed_leaf_states[side]:
                            incomplete_states[side + "_" + state] += 1
                for name in METRICS:
                    left, right = stats["model"][name], stats["program"][name]
                    if left is None or right is None:
                        metric_pairs[name]["unresolved"] += 1
                    else:
                        key = {
                            (True, True): "both",
                            (False, True): "program_only",
                            (True, False): "model_only",
                            (False, False): "neither",
                        }[left, right]
                        metric_pairs[name][key] += 1
    keys = ("both", "program_only", "model_only", "neither", "unresolved")
    return {
        "coverage": dict(count),
        "program_capture_arms_for_paired_observations": dict(sorted(origins.items())),
        "receipt_disagreements": dict(sorted(disagreement.items())),
        "native_text_evidence_gaps_among_incomplete_paired_cards": dict(
            sorted(incomplete_states.items())
        ),
        "coverage_by_technical_result": [
            {"model": m, "program": p, "both_have_native_evidence": present, "count": n}
            for (m, p, present), n in sorted(by_technical.items())
        ],
        "paired_checks": {
            m: {k: vals[k] for k in keys} for m, vals in metric_pairs.items()
        },
    }


def audit(batch):
    window, audits, index = catalog(batch)
    pairs = [r for r in iter_pairs(batch) if r["reached"]]
    cache = {}
    return {
        "schema": "fixed-tree-native-paired-controls-v1",
        "opportunities": len(pairs),
        "registered_formal_device_assignment_sha256": HOST_PLAN,
        "scope": "Post-hoc evidence reuse on the registered formal device/host only. The model side uses the original L4 checkpoint. The program side uses any existing formal capture with the same task, request, sample registry and exact emitted bytes. No new generation or rendering. The two checkpoints are not independent replications.",
        "measurement": "Complete controls reproduces the historical binary test for positive evidence on every emitted leaf; absence of confirmation can prevent that test from passing. The other three endpoints distinguish witnessed violations from missing evidence. Reported text requires a unique visible Text/Button whose host string equals the registered emitted text for every leaf. Box tests use identifiable positive-area visible Text/Button bounds. A witnessed boundary/intersection violation is negative; missing boxes without a witnessed violation are unresolved. Missing captures do not enter the paired checks. Conflicting measurements on eligible repeated captures are unresolved.",
        "limitations": "Observed subset only; the reused program outputs coincide exactly with artifacts previously generated by a formal arm. Native control text and boxes are not independent visual grades, proof of full glyph visibility, or user-level semantic/action success.",
        "checkpoints": {
            name: summarize(pairs, phase, batch, window, audits, index, cache)
            for phase, name in CHECKPOINTS.items()
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("formal_batch", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    result = audit(args.formal_batch.resolve())
    if args.output:
        args.output.write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    else:
        check(result == json.loads(TABLE.read_bytes()), "Published native pairs differ")
