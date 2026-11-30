"""Replay the registered 133vp owner-preserving witness with explicit box widths.

Only the child-width assignment in the SHA-pinned reference geometry is
intercepted. The role styles, oracle, root shell, output stages and acceptance
gate remain the original implementation. This is a post-hoc new condition.
"""

import argparse
import hashlib
import importlib.util
import inspect
import json
import sys
from pathlib import Path

if __package__:
    from . import dev8_capacity_bounds as base
else:
    import dev8_capacity_bounds as base

OWNERS = "e99180faf1869e08cb855c84fab8fe87141f31a86463103bfa288b9f55bfa6fb"


def dimensions(witness, boxes):
    if witness[0] == "leaf":
        _, ref, w, h = witness
        out = (ref,), w, h
    else:
        a, w1, h1 = dimensions(witness[1], boxes)
        b, w2, h2 = dimensions(witness[2], boxes)
        if witness[0] == "row":
            out = a + b, w1 + base.GAP * base.Q + w2, max(h1, h2)
        elif witness[0] == "column":
            out = a + b, max(w1, w2), h1 + base.GAP + h2
        else:
            raise ValueError("Unknown witness node")
    refs, w, h = out
    if refs in boxes:
        raise ValueError("Duplicate witness subtree")
    boxes[refs] = (w / base.Q, h)
    return out


def leaves(node):
    return (
        (node["ref"],)
        if "ref" in node
        else tuple(ref for c in node["children"] for ref in leaves(c))
    )


def exact_geometry(stage, bare, content, witness):
    boxes = {}
    _, w, h = dimensions(witness, boxes)
    canvas_w, canvas_h = stage._canvas(content["size"])
    if (
        w / base.Q + 2 * base.PAD > canvas_w
        or h + 2 * base.PAD != 133
        or canvas_h != 150
    ):
        raise ValueError("Witness differs from registered 133vp case")
    source = inspect.getsource(stage.program_geometry)
    hook = '            kind = node["kind"]\n'
    if source.count(hook) != 1:
        raise ValueError("Width interception point differs from pinned implementation")
    source = source.replace(
        hook,
        "            if not root:\n                available = assigned_width(node)\n"
        + hook,
    )
    namespace = dict(vars(stage), assigned_width=lambda node: boxes[leaves(node)][0])
    # Only SHA-pinned local stage source is compiled. The case supplies width
    # numbers through a callback and cannot supply executable text.
    exec(  # noqa: S102
        compile(source, "<frozen-program_geometry-with-witness-widths>", "exec"),
        namespace,
    )
    geometry = namespace["program_geometry"](bare, content)
    entries, _ = stage._index(content)

    def check(node, root=False):
        style = node["style"]
        expect = (canvas_w, canvas_h) if root else boxes[leaves(node)]
        if (style["width"], style["height"]) != expect:
            raise ValueError("Geometry did not preserve the witness box")
        if "ref" in node:
            if (style["fontSize"], style["fontWeight"]) != stage._font_style(
                node, entries, False
            ):
                raise ValueError("Frozen roles or fonts changed")
        else:
            if style["itemMargin"] != base.GAP or (
                root and style["padding"] != base.PAD
            ):
                raise ValueError("Geometry changed spacing")
            for child in node["children"]:
                check(child)

    check(geometry["root"], True)
    return geometry


def run(vault, out):
    common = vault / "dev8_common_geometry_20261130"
    reg = json.loads(
        base.verified(common / "registration-v2.private.json", base.REGISTRATION)
    )
    records = json.loads(
        base.verified(
            vault / "dev8_capacity_bounds_20261130/owners.private.json", OWNERS
        )
    )
    rows = [
        r
        for r in records
        if "owner_blocks" in r["witnesses"]
        and "owner_blocks_title_alone" not in r["witnesses"]
    ]
    if len(rows) != 1:
        raise ValueError("Expected exactly the discrepant ownership/title case")
    task = rows[0]["task"]
    witness = rows[0]["witnesses"]["owner_blocks"]
    case = next(c for c in reg["cases"] if c["task_id"] == task)
    shared = vault / "dev_generalization_7p0_20261130/cases" / task / "shared"
    content = json.loads(base.verified(shared / "content.json", case["content_sha256"]))
    selection = json.loads(
        base.verified(shared / "selected_source.json", case["selected_source_sha256"])
    )
    pilot_file = vault / "layout_4arm_dev10_20261130/runtime/pilot.py"
    base.verified(pilot_file, reg["source_pins"]["pilot"])
    sys.path.insert(0, str(pilot_file.parent))
    spec = importlib.util.spec_from_file_location("dev8_capacity_pilot", pilot_file)
    pilot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pilot)
    stage = pilot.stage
    for name, module in (
        ("program_stages", stage),
        ("stage_execution", pilot.engine),
        ("emit_fidelity", pilot.emit_fidelity),
    ):
        base.verified(Path(module.__file__), reg["source_pins"][name])
    base.verified(stage.SNAPSHOT / "measure.py", base.MEASURE)
    base.verified(stage.REGULAR, base.REGULAR)
    base.verified(stage.BOLD, base.BOLD)
    tree = witness["bare_tree"]
    try:
        pilot.fit(tree, content, selection)
    except ValueError as exc:
        if str(exc) != witness["reference_exit"]:
            raise ValueError("Stale ordinary-allocator control") from exc
    else:
        raise ValueError("Original allocator control unexpectedly passes")
    geometric = exact_geometry(stage, tree, content, witness["optimistic_box_tree"])
    themed = stage.program_theme(geometric, content)
    raw = stage.program_emit(themed, content, pilot.engine.trial.context_for(selection))
    fidelity = pilot.emit_fidelity.audit(content, themed, raw, selection)
    checks = {"entry": {"status": "valid"}}
    pilot.engine._finish(raw, selection, checks)
    data = pilot.native_bytes(raw)
    digest = hashlib.sha256(data).hexdigest()
    passed = (
        fidelity["status"] == "matched"
        and checks["status"] == "accepted"
        and checks["first_native"]["sha256"] == checks["final_native"]["sha256"]
    )
    if passed:
        out.mkdir(parents=True, exist_ok=True)
        f = out / "native.jsonl"
        if f.exists():
            base.verified(f, digest)
        else:
            with f.open("xb") as stream:
                stream.write(data)
    base.save_once(
        out / "result.private.json",
        {
            "case": case,
            "owner_proof_sha256": OWNERS,
            "ordinary_allocator_exit": witness["reference_exit"],
            "witness_used_height_vp": 133,
            "geometry": geometric,
            "fidelity": fidelity,
            "endpoint": checks,
            "passed": passed,
            "native_jsonl_sha256": digest if passed else None,
        },
    )
    print(
        json.dumps(
            {
                "passed": passed,
                "fidelity": fidelity["status"],
                "endpoint": checks["status"],
                "first_errors": checks["first_native"]["checks"].get("errors", [])[:2],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.vault, args.out)
