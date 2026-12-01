"""Ownership-neutral acceptance checks for the confirmation study."""

from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Requirements:
    """Explicit, machine-verifiable requirements recorded before execution.

    Each group names exactly the leaves of a common container. Order pairs
    express constraints on the depth-first leaf order. Bindings are source
    paths and actions are registered source IDs.
    """

    groups: tuple[tuple[str, ...], ...] = ()
    order: tuple[tuple[str, str], ...] = ()
    required_bindings: tuple[str, ...] = ()
    required_actions: tuple[str, ...] = ()


def _tree_inventory(tree):
    refs = []
    groups = set()

    def visit(node):
        if "ref" in node:
            refs.append(node["ref"])
            return {node["ref"]}
        members = set().union(*(visit(child) for child in node["children"]))
        groups.add(frozenset(members))
        return members

    visit(tree["root"])
    return refs, groups


def inspect_grouping(content, tree):
    """Describe selected entities and actions without inferring a UX verdict."""
    refs, groups = _tree_inventory(tree)
    by_owner = {}
    for entry in (*content["items"], *content["actions"]):
        if entry.get("entity"):
            by_owner.setdefault(entry["entity"], []).append(entry["id"])
    return [
        {
            "refs": [ref for ref in refs if ref in members],
            "exact_container": frozenset(members) in groups
            if len(members) > 1
            else None,
        }
        for members in by_owner.values()
    ]


def _required_items(requirements, paths, actions):
    missing = []
    if set(requirements.required_bindings) - set(paths):
        missing.append("required_binding_missing")
    if Counter(requirements.required_actions) - Counter(actions):
        missing.append("required_action_missing")
    return missing


def _check_native(engine, stage, product, source, content, prior, requirements):
    registered = {row["id"]: row.get("handler") for row in source["candidate_actions"]}
    required_ids = Counter(requirements.required_actions)
    if required_ids.keys() - registered.keys() or any(
        not registered[ref] for ref in required_ids
    ):
        raise ValueError("Required action lacks a registered handler")
    if set(requirements.required_bindings) - set(source["candidate_paths"]):
        raise ValueError("Required binding is not registered")
    try:
        native = engine.trial.inspect_card(product, source)
    except (KeyError, IndexError, TypeError, AttributeError, RecursionError) as exc:
        return {
            "status": "fail",
            "issues": ["invalid_native_shape"],
            "error_type": type(exc).__name__,
        }
    issue_codes = [error.split()[0] for error in native["errors"]]
    missing_sample = "MISSING_TRUSTED_INITIAL_SAMPLE" in issue_codes
    failures = [
        code for code in issue_codes if code != "MISSING_TRUSTED_INITIAL_SAMPLE"
    ]
    native_alignment = getattr(engine, "native_alignment", False)
    if native_alignment:
        for node in product[1]["updateComponents"]["components"]:
            kind = node.get("component")
            style = node.get("styles")
            if not isinstance(kind, str) or not isinstance(style, dict):
                failures.append("invalid_native_shape")
                continue
            if kind in {"Row", "Column"}:
                try:
                    engine.native.cross_alignment(kind, style, native_alignment=True)
                except engine.native.Unsupported:
                    failures.append("invalid_native_cross_alignment")
    observed = Counter(native["action_handlers"])
    present = []
    for ref, count in required_ids.items():
        handler = engine.trial.signature(registered[ref])
        matches = min(count, observed[handler])
        present.extend([ref] * matches)
        observed[handler] -= matches
    failures.extend(_required_items(requirements, native["bound_paths"], present))
    dimensions = None
    if stage == "emit" and "invalid_native_shape" not in failures:
        fidelity = engine.native.fidelity.audit(
            content, prior, product, source, native_alignment=native_alignment
        )
        dimensions = fidelity["dimensions"]
        failures.extend(
            f"emit_{name}_changed"
            for name, status in dimensions.items()
            if status == "different"
        )
    unresolved = missing_sample or (dimensions and "unknown" in dimensions.values())
    status = "unknown" if unresolved else "pass"
    return {
        "status": "fail" if failures else status,
        "issues": sorted(set(failures)),
        "emit_fidelity": dimensions,
        "missing_trusted_sample": missing_sample,
    }


def check_stage(
    engine,
    stage,
    product,
    source,
    *,
    content=None,
    prior=None,
    requirements=None,
    parse_output=None,
):
    """Check a parsed output with the same acceptance boundary for both owners.

    Pass concerns this stage only. Physical fit, appearance and independent
    user-intent coverage need their own evaluations. Use on first emissions
    with the original theme tree, before applying a geometry repair.
    """
    requirements = Requirements() if requirements is None else requirements
    native = stage in ("one_shot", "emit")
    signature = engine.trial.signature
    wire = "\n".join(map(signature, product)) if native else signature(product)
    parser = engine.model.parse_output if parse_output is None else parse_output
    try:
        parser(stage, wire, source, content=content, tree=prior)
    except ValueError as exc:
        return {
            "status": "fail",
            "issues": ["invalid_stage_output"],
            "error_type": type(exc).__name__,
        }
    if native:
        return _check_native(
            engine, stage, product, source, content, prior, requirements
        )
    if stage == "content":
        issues = _required_items(
            requirements,
            [item.get("path") for item in product["items"]],
            [action["id"] for action in product["actions"]],
        )
        return {"status": "fail" if issues else "pass", "issues": issues}
    refs, groups = _tree_inventory(product)
    positions = {ref: index for index, ref in enumerate(refs)}
    issues = []
    if any(frozenset(group) not in groups for group in requirements.groups):
        issues.append("required_group_missing")
    if any(
        before not in positions
        or after not in positions
        or positions[before] >= positions[after]
        for before, after in requirements.order
    ):
        issues.append("required_order_changed")
    return {
        "status": "fail" if issues else "pass",
        "issues": issues,
        "entity_grouping": inspect_grouping(content, product),
    }
