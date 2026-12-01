"""Diagnose original same-content L5/L6 geometry failures without a model or device."""

import argparse
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath

from PIL import __version__ as pillow_version
from PIL import features

from . import fixed_tree_density as density
from . import formal_l56_content_match as pairing
from . import portable_enhanced_layout as enhanced
from . import portable_layout_menus as menus
from . import web_geometry_inputs as frozen
from .enhanced_repeat_bridge import no_network
from .packing_projection import dev8_capacity_bounds as capacity
from .packing_projection import dev8_capacity_ownership as ownership
from .portable_layout_engine import LayoutEngine

ARCHIVES = (
    "trial.py",
    "program_stages.py",
    "model_stages.py",
    "native_repair.py",
    "emit_fidelity.py",
    "conditions.py",
    "validate.py",
    "P6_theme.py",
    "themes.json",
    "measure.py",
    "HarmonyOS_Sans_SC_Regular.ttf",
    "HarmonyOS_Sans_SC_Bold.ttf",
)
TABLE = pairing.TABLE.with_name("formal_l56_double_failure.json")
check, verified = pairing.check, pairing.verified


def load_module(name, path):
    spec = importlib.util.spec_from_file_location("formal_l56_replay_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def archived_engine(plan):
    pins = {
        PureWindowsPath(p).name: (Path(p), sha)
        for p, sha in plan["dependencies"].items()
    }
    paths = {name: pins[name][0].resolve() for name in ARCHIVES}
    for name, path in paths.items():
        verified(path, pins[name][1])
    trial = load_module("trial", paths["trial.py"])
    native = load_module("native", paths["native_repair.py"])
    model = load_module("model", paths["model_stages.py"])
    engine = LayoutEngine(trial, model, native.program, native, None)
    for module, name in (
        (engine.program, "program_stages.py"),
        (engine.native.fidelity, "emit_fidelity.py"),
    ):
        check(Path(module.__file__).resolve() == paths[name], "Wrong archived module")
    check(
        all(
            Path(path).resolve() == paths[name]
            for path, name in (
                (engine.program.REGULAR, "HarmonyOS_Sans_SC_Regular.ttf"),
                (engine.program.BOLD, "HarmonyOS_Sans_SC_Bold.ttf"),
                (engine.program.SNAPSHOT / "measure.py", "measure.py"),
            )
        ),
        "Wrong archived measurement inputs",
    )
    return engine, {name: pins[name][1] for name in ARCHIVES}


def failure_pair(batch, case, engine):
    # The caller has already verified these exact outcomes, requests and registry bytes.
    fid = case["file_id"]
    runs = {
        arm: json.loads((batch / "live" / fid / arm / "outcome.json").read_bytes())[
            "execution"
        ]
        for arm in pairing.ARMS
    }
    if not all(
        r["status"] == "stage_rejected" and r["failed_stage"] == "geometry"
        for r in runs.values()
    ):
        return None
    steps = {arm: {s["stage"]: s for s in r["stages"]} for arm, r in runs.items()}
    left, right = (steps[a]["content"] for a in pairing.ARMS)
    if pairing.product(left) is None or pairing.product(left) != pairing.product(right):
        return None
    content = left["product"]
    check(content["size"] == case["size"], "Different replay size")
    package = batch / "queue/package"
    filename = fid + ".json"
    request = json.loads(
        verified(package / "requests" / filename, case["input_sha256"])
    )
    registry = json.loads(
        verified(package / "registry" / filename, case["registry_sha256"])
    )
    source = engine.trial.source_for(request, registry["data_model"])
    source_sha = pairing.digest(pairing.canonical(source))
    for arm, run in runs.items():
        check(source_sha == run["source_canonical_sha256"], "Different replay source")
        check(run["entry"]["status"] in pairing.VALID, "Content was not accepted")
        step = steps[arm]
        try:
            engine.program.program_geometry(step["structure"]["product"], content)
        except engine.program.StageError as exc:
            check(
                exc.code == "reference_capacity"
                and str(exc) == step["geometry"]["error"]["message"],
                "Archived rejection changed",
            )
        else:
            raise ValueError("Archived geometry unexpectedly fits")
    base = engine.program.program_route(content)
    check(base == steps["L6"]["structure"]["product"], "Archived L6 route changed")
    reason = " vs ".join(
        "/".join(pairing.terminal_reason(runs[arm])) for arm in pairing.ARMS
    )
    return source, content, base, reason


def try_candidates(candidates, engine, fit, source, content, *, order=None):
    entries, actions = engine.program._index(content)
    seen, fits, passed = set(), 0, 0
    for tree in candidates:
        sequence = menus.leaf_sequence(tree["root"])
        check(order is None or sequence == order, "Candidate reordered the leaves")
        engine.program._check_tree(tree, entries, actions)
        check(
            {ref for _, ref in sequence} == set(entries),
            "Candidate lost an input reference",
        )
        tree = enhanced.parse(engine, "structure", content, tree, source)
        key = menus.canonical(tree)
        if key in seen:
            continue
        seen.add(key)
        geometry = fit(tree, content)
        if geometry is None:
            continue
        fits += 1
        leaves = [n for n in menus.nodes(geometry["root"]) if "ref" in n]
        check(
            all(
                n["style"]["fontSize"]
                == engine.program._font_style(n, entries, False)[0]
                for n in leaves
            ),
            "Unexpected font size",
        )
        check(
            all(
                n["style"]["itemMargin"] == 4
                for n in menus.nodes(geometry["root"])
                if "children" in n
            ),
            "Unexpected item gap",
        )
        if enhanced.frame_issue(geometry["root"]):
            continue
        geometry = enhanced.parse(engine, "geometry", content, geometry, source, tree)
        theme = enhanced.advance(engine, "theme", content, geometry, source)
        messages = enhanced.advance(engine, "emit", content, theme, source)
        fidelity = engine.native.fidelity.audit(content, theme, messages, source)
        if fidelity["status"] != "matched" or fidelity["findings"]:
            continue
        raw = engine._native_wire(messages, "\r\n")
        if engine._artifact(raw, source)["checks"]["errors"]:
            continue
        final, receipt = engine.native.repair(raw)
        passed += final == raw and receipt["status"] == "no_change"
    return len(seen), fits, passed


def bounds_and_grouped_candidates(engine, content, base, size):
    width, height = frozen.VIEWPORTS[size]
    inner_width, inner_height = (
        (width - 2 * capacity.PAD) * capacity.Q,
        height - 2 * capacity.PAD,
    )
    entries, _ = engine.program._index(content)
    sequence = menus.leaf_sequence(base["root"])
    refs = {ref: {"kind": kind, "ref": ref} for kind, ref in sequence}
    boxes = {
        ref: capacity.leaf_boxes(
            engine.program, leaf, entries, width - 2 * capacity.PAD, height
        )
        for ref, leaf in refs.items()
    }
    check(sequence[0][1] == "title", "Expected a distinct title leaf")
    bounds = capacity.capacity(tuple(boxes.values()), width, height)
    grouped = defaultdict(list)
    for ref, options in boxes.items():
        if ref != "title":
            owner = entries[ref].get("entity")
            grouped[("owner", owner) if owner else ("leaf", ref)].append(
                tuple((w, h, ("leaf", ref, w, h)) for w, h in options)
            )
    title = [(w, h, ("leaf", "title", w, h)) for w, h in boxes["title"]]
    owner_blocks = [
        ownership.any_order(group, inner_width, inner_height)
        for group in grouped.values()
    ]
    body = ownership.any_order(owner_blocks, inner_width, inner_height)
    front = ownership.frontier(
        (box for box in ownership.join(title, body) if box[2][0] == "column"),
        inner_width,
        inner_height,
    )
    return bounds, ({"root": ownership.bare_tree(tree, refs)} for _, _, tree in front)


def build(batch):
    frozen.load_inputs(batch)
    plan = json.loads(verified(batch / "live/plan.json", pairing.FORMAL_PLAN))
    engine, archives = archived_engine(plan)
    fit = density.one_recipe(engine.program, "SS")
    by_size = {size: Counter() for size in frozen.VIEWPORTS}
    reasons = Counter()
    for case in plan["assignment"]["cases"]:
        pair = failure_pair(batch, case, engine)
        if pair is None:
            continue
        source, content, base, reason = pair
        reasons[reason] += 1
        menu = (
            menus.small_menu(content, base, case["id"])
            if case["size"] == "2x2"
            else menus.wide_menu(content, base)
        )
        order = menus.leaf_sequence(base["root"])
        trees, fits, passed = try_candidates(
            menu, engine, fit, source, content, order=order
        )
        bounds, grouped = bounds_and_grouped_candidates(
            engine, content, base, case["size"]
        )
        grouped_trees, _, grouped_passed = try_candidates(
            grouped, engine, fit, source, content
        )
        check(
            not passed or not bounds["input_order_excluded"],
            "Witness disagrees with ordered bound",
        )
        check(
            not grouped_passed or not bounds["title_own_row_excluded"],
            "Grouped witness disagrees with title bound",
        )
        stats = by_size[case["size"]]
        stats.update(
            {
                "cases": 1,
                "menu_trees": trees,
                "geometry_fit_trees": fits,
                "witness_trees": passed,
                "cases_with_witness": int(bool(passed)),
                "grouped_title_candidates": grouped_trees,
                "grouped_title_cases_with_witness": int(bool(grouped_passed)),
                "either_search_cases_with_witness": int(bool(passed or grouped_passed)),
                "relaxation_excludes_arbitrary_order": int(bounds["free_excluded"]),
                "relaxation_excludes_input_order": int(bounds["input_order_excluded"]),
                "relaxation_excludes_full_title_row": int(
                    bounds["title_own_row_excluded"]
                ),
                "no_witness_admitted_by_ordered_relaxation": int(
                    not passed and not bounds["input_order_excluded"]
                ),
            }
        )
    check(sum(reasons.values()) == 14, "Different original double failure cohort")
    return {
        "scope": "Retrospective diagnostic of original same-content L5/L6 double geometry failures. Both searches keep all accepted content, standard role fonts, 10vp padding and 4vp gap. The finite menu retains original order; grouped title candidates keep explicit owners together and may reorder leaves. No original scores change.",
        "limits": "Bounds allow arbitrary widths and depth, fixed leaves and the measured text rules within the stated Row/Column class. Admission by the relaxation does not establish a valid layout. A witness is technical with unchanged common exit; visual quality and device behavior were not evaluated.",
        "formal_plan_sha256": pairing.FORMAL_PLAN,
        "endpoint_observations_sha256": frozen.PINS["observations"],
        "archived_dependencies_sha256": archives,
        "measurement_runtime": {
            "pillow": pillow_version,
            "freetype": features.version_module("freetype2"),
        },
        "original_terminal_reasons_L5_then_L6": dict(reasons),
        "original_geometry_rejections_replayed": 2 * sum(reasons.values()),
        "by_size": by_size,
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--emit-aggregate", action="store_true")
    args = parser.parse_args()
    sys.addaudithook(no_network)
    result = build(args.batch.resolve())
    if not args.emit_aggregate:
        check(
            result == json.loads(TABLE.read_bytes()),
            "Published capacity diagnostic differs",
        )
    print(
        json.dumps(
            result if args.emit_aggregate else result["by_size"],
            indent=2,
            sort_keys=True,
        )
    )
