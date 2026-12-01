"""One-sided offline reflow on the fixed-tree, maximum-Text-font cohort."""

import argparse
import json
from pathlib import Path
from types import FunctionType

from six_arms.fixed_content_repeats import FORMAL_PLAN, canonical, digest
from six_arms.fixed_tree_browser import content_and_tree
from six_arms.fixed_tree_browser_equal_sizes import equalize
from six_arms.formal_fixed_geometry_replay import ARCHIVE, PAIRS_SHA, frozen_engine
from six_arms.formal_same_tree_pixels import artifact_path, theme
from six_arms.formal_web_geometry import ROOT, write_once
from six_arms.paired_delivery_bounds import ROSTER, verified
from six_arms.technical_yield import read_lines

EQUALIZED_INDEX_SHA = "20ab01c108a954cbe7d5559909b621d8c8746ac916baa4af4819eba7157ca4d7"
FINAL = "after_common_repair"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def native_components(raw):
    components = json.loads(raw.splitlines()[1])["updateComponents"]["components"]
    index = {c["id"]: c for c in components}
    require(len(components) == len(index), "Duplicated native ID")
    return index


def fonts_by_ref(tree, raw):
    """Map the frozen emitter's position-based IDs to original unique leaf refs."""
    parts = native_components(raw)
    entered, fonts = set(), {}

    def visit(node, ident):
        require(ident not in entered, "Repeated tree position")
        entered.add(ident)
        part = parts[ident]
        require(
            part["component"].lower() == node["kind"], "Native component kind changed"
        )
        if "children" in node:
            ids = [f"{ident}_{i}" for i in range(len(node["children"]))]
            require(
                part["children"] == ids, "Native children differ from the original tree"
            )
            for child, child_id in zip(node["children"], ids, strict=True):
                visit(child, child_id)
        else:
            ref = node["ref"]
            require(ref not in fonts, "Repeated original leaf reference")
            s = part["styles"]
            fonts[ref] = (s["fontSize"], s["fontWeight"], s["lineHeight"])

    visit(tree["root"], "root")
    require(entered == parts.keys(), "Unassigned native nodes")
    return fonts


def solve_with_fixed_sizes(engine, structure, content, fonts):
    """Supply the fixed fonts to both the original normal and compact geometry recipes."""
    solve = engine.program.program_geometry
    local = dict(solve.__globals__)

    def assigned_font(node, entries, compact):
        size, weight, _ = fonts[node["ref"]]
        return size, weight

    local["_font_style"] = assigned_font
    return FunctionType(solve.__code__, local)(structure, content)


def cases(batch, equalized_index):
    plan = json.loads(verified(batch / "live/plan.json", FORMAL_PLAN))
    pairs = {
        r["case"]: r
        for r in read_lines(batch / ARCHIVE / "pairs.private.jsonl", PAIRS_SHA)
    }
    roster = {
        r["task_id"]: r for r in read_lines(batch / "analysis/roster.jsonl", ROSTER)
    }
    eq = json.loads(verified(equalized_index, EQUALIZED_INDEX_SHA))
    equalized = {(r["task"], r["arm"]): r for r in eq}
    require(
        len(roster) == len(pairs) == len(plan["assignment"]["cases"]) == 219
        and len(equalized) == len(eq) == 304
        and all(r["stage"] == FINAL for r in eq),
        "Invalid original or normalized roster",
    )
    selected = []
    for entry in plan["assignment"]["cases"]:
        task, fid, size = (entry[k] for k in ("id", "file_id", "size"))
        record = pairs[task]
        if record["state"] != "paired" or not all(
            record[branch]["final_sha"] for branch in ("l4", "program_geometry")
        ):
            continue
        require(digest(task.encode()) == fid, "Frozen path differs")
        out = batch / "live" / fid / "L4" / "outcome.json"
        outcome = json.loads(verified(out, record["original_outcome_sha256"]))
        execution = outcome["execution"]
        require(
            outcome["task"] == task
            and outcome["arm"] == "L4"
            and outcome["plan_sha256"] == FORMAL_PLAN
            and outcome["execution_sha256"] == digest(canonical(execution)),
            "The original model run differs",
        )
        upstream = {
            p["stage"]: p["product"]
            for p in execution["stages"]
            if p["stage"] in {"structure", "content"} and p["status"] == "completed"
        }
        require(
            {stage: digest(canonical(obj)) for stage, obj in upstream.items()}
            == record["upstream_sha256"],
            "The original content or tree differs",
        )
        original = [
            verified(
                artifact_path(batch, task, side, "final"), record[key]["final_sha"]
            )
            for side, key in (("model", "l4"), ("program", "program_geometry"))
        ]
        rendered, _, _ = equalize(original)
        require(
            all(
                equalized[task, side]["key"] == f"{size}:{digest(raw)}"
                for side, raw in zip(("model", "program"), rendered, strict=True)
            ),
            "The previous equal-size input differs",
        )
        tree = upstream["structure"]
        fonts = fonts_by_ref(tree, rendered[1])
        original_fonts = fonts_by_ref(tree, original[1])
        require(
            all(
                fonts[ref][1:] == font[1:] and font[2] == 1.3
                for ref, font in original_fonts.items()
            ),
            "The program line-height or weight recipe differs",
        )
        selected.append(
            {
                "entry": entry,
                "upstream": upstream,
                "fonts": fonts,
                "reference": rendered[1],
                "model": rendered[0],
                "family": roster[task]["family"],
                "source_sha256": execution["source_canonical_sha256"],
                "original_program_sha256": digest(original[1]),
            }
        )
    require(
        {(x["entry"]["id"], side) for x in selected for side in ("model", "program")}
        == equalized.keys(),
        "Wrong fixed-font cohort",
    )
    return plan, selected


def registration(engine, selected):
    files = {
        "experiment": Path(__file__),
        "stage_program": Path(engine.program.__file__),
        "stage_contract": Path(engine.model.__file__),
        "common_exit": Path(engine.native.__file__),
        "engine": Path(__file__).with_name("portable_layout_engine.py"),
        **engine.native.dependency_files(),
    }
    return {
        "design": "One-sided deterministic program reflow; use the exact Text font sizes of the frozen equal-size test, retain original program leaf weights, button fonts and line-height. Use original model equal-size output as a fixed-box reference.",
        "formal_plan": FORMAL_PLAN,
        "paired_artifacts": PAIRS_SHA,
        "equalized_index": EQUALIZED_INDEX_SHA,
        "dependencies": {key: digest(p.read_bytes()) for key, p in files.items()},
        "rows": [
            {
                "task": x["entry"]["id"],
                "size": x["entry"]["size"],
                "source_sha256": x["source_sha256"],
                "font_contract_sha256": digest(canonical(x["fonts"])),
                "original_program_sha256": x["original_program_sha256"],
                "fixed_equalized_program_sha256": digest(x["reference"]),
                "fixed_equalized_model_sha256": digest(x["model"]),
            }
            for x in selected
        ],
    }


def reflow(engine, batch, case):
    entry = case["entry"]
    pkg = batch / "queue" / "package"
    request = json.loads(
        verified(pkg / "requests" / (entry["file_id"] + ".json"), entry["input_sha256"])
    )
    registered = json.loads(
        verified(
            pkg / "registry" / (entry["file_id"] + ".json"), entry["registry_sha256"]
        )
    )
    source = engine.trial.source_for(request, registered["data_model"])
    require(
        digest(canonical(source)) == case["source_sha256"], "Upstream source differs"
    )
    content, structure = (case["upstream"][k] for k in ("content", "structure"))
    fonts = case["fonts"]
    try:
        geometry = solve_with_fixed_sizes(engine, structure, content, fonts)
    except engine.program.StageError as err:
        if err.code != "reference_capacity":
            raise
        return "reference_capacity", None
    tree = engine.model.parse_output(
        "geometry", engine.trial.signature(geometry), source, content, structure
    )
    for phase in ("theme", "emit"):
        tree = engine.model.parse_output(
            phase,
            engine._program_wire(phase, content, tree, source),
            source,
            content,
            tree,
        )
    result = {
        "entry": {"status": "original"},
        "exit": {"status": "not_reached", "rounds": []},
    }
    engine._finish(tree, source, result)
    for marker in ("first_native", "final_native"):
        raw = result[marker]["text"].encode("utf8")
        require(
            content_and_tree(raw) == content_and_tree(case["reference"])
            and theme(raw) == theme(case["reference"])
            and fonts_by_ref(structure, raw) == fonts,
            "The reflow changed tree, content, theme or typography",
        )
    return result["status"], result["final_native"]["text"].encode("utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("seal", "run"))
    parser.add_argument("batch", type=Path)
    parser.add_argument("equalized_index", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed-sha")
    args = parser.parse_args()
    out = args.out.resolve()
    require(
        not out.is_relative_to(ROOT) and not out.is_relative_to(args.batch.resolve()),
        "Use a separate private output directory",
    )
    plan, selected = cases(args.batch, args.equalized_index)
    engine = frozen_engine(plan["dependencies"])
    seed_data = canonical(registration(engine, selected))
    seed = out / "seed.private.json"
    if args.mode == "seal":
        out.mkdir(parents=True, exist_ok=True)
        write_once(seed, seed_data)
        print(digest(seed_data))
        return
    require(verified(seed, args.seed_sha) == seed_data, "The experiment seed differs")
    (out / "program").mkdir(exist_ok=True)
    rows = []
    for item in selected:
        task = item["entry"]["id"]
        status, raw = reflow(engine, args.batch, item)
        path = f"program/{task}.a2ui.jsonl" if raw is not None else None
        if raw is not None:
            write_once(out / path, raw)
        rows.append(
            {
                "task": task,
                "size": item["entry"]["size"],
                "family": item["family"],
                "status": status,
                "native_path": path,
                "native_sha256": digest(raw) if raw is not None else None,
            }
        )
    manifest = canonical(
        {"seed_sha256": args.seed_sha, "rows": rows, "new_model_calls": 0}
    )
    write_once(out / "manifest.private.json", manifest)
    print(
        json.dumps(
            {
                "manifest_sha256": digest(manifest),
                "cases": len(rows),
                "emitted": sum(r["native_path"] is not None for r in rows),
            }
        )
    )


if __name__ == "__main__":
    main()
