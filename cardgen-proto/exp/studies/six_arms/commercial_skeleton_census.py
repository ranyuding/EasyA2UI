"""Independent, ordered default-then-fallback adjudication for each commercial skeleton.

The caller adds the frozen runtime and supplement_v2 directories to the import path.
The shortlist keeps the same public description for a skeleton in both policies.
"""

import json
from collections import Counter, defaultdict
from hashlib import sha256
from time import perf_counter_ns
from unittest.mock import Mock, patch


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def _default_scope(content, source, option, native):
    """Check evidence in each registered top-level slot, including its own action target."""
    import artifact_audit as audit
    import catalog14
    import fidelity
    import pilot

    _, nodes, order, parent, frame = audit._parse(
        pilot.wire(native[0])
        + "\n"
        + pilot.wire(native[1])
        + "\n"
        + pilot.wire(native[2])
    )
    ancestry = {n: {n, *audit._ancestors(n, parent)} for n in order}
    visible = [n for n in order if all(audit._visible(nodes[a]) for a in ancestry[n])]
    slots = option["slots"]
    roots = option["commercial_rows"][0][3]
    require(len(roots) == len(slots), "Registered slot count mismatch")
    lookup = {f["id"]: catalog14.value(f) for f in content["items"]}
    actions = {a["id"]: a for a in content["actions"]}
    lookup.update({k: a["label"] for k, a in actions.items()})
    if content.get("title"):
        lookup["title"] = content["title"]
    handlers = source.get("action_handlers", {}) | {
        a["id"]: a["handler"]
        for a in source.get("candidate_actions", [])
        if a.get("handler")
    }

    def signature(expr):
        return tuple(fidelity.expression_atoms(expr))

    def texts(scope):
        exprs = [
            nodes[n].get("content", nodes[n].get("label", ""))
            for n in scope
            if nodes[n]["component"] in {"Text", "Button"}
        ]
        return Counter(signature(e) for e in exprs if e not in ("", "\u200b"))

    problems, ledger = [], []
    for root, slot in zip(roots, slots, strict=True):
        ids = [l["ref"] for l in pilot.leaves(slot["tree"])]
        scope = [n for n in visible if root in ancestry[n]]
        expected = Counter(signature(lookup[i]) for i in ids)
        if root not in nodes or texts(scope) != expected:
            problems.append("visible_slot_content")
        expected_actions = Counter(
            (signature(actions[i]["label"]), audit.canonical(handlers[i]))
            for i in ids
            if i in actions
        )
        found = Counter()
        for n in scope:
            if nodes[n].get("onClick"):
                labels = texts([child for child in scope if n in ancestry[child]])
                if sum(labels.values()) == 1 and len(nodes[n]["onClick"]) == 1:
                    found[
                        (next(iter(labels)), audit.canonical(nodes[n]["onClick"][0]))
                    ] += 1
                else:
                    problems.append("ambiguous_action_text_or_handler")
        if found != expected_actions:
            problems.append("slot_action_ownership")
        ledger.append({"root": root, "refs": ids})
    if audit.canonical(frame) != audit.canonical(source["sample_data"]):
        problems.append("selected_frame_changed")
    arguments = {path for a in actions for path in fidelity._action_paths(handlers[a])}
    missing = sorted(
        p
        for p in arguments
        if audit.resolve(source["sample_data"], p) is audit.MISSING
        or audit.resolve(frame, p) is audit.MISSING
    )
    return {"errors": problems, "missing_arguments": missing, "slot_ledger": ledger}


def catalogue(menu, content, source, *, only=None):
    """Trial each name in the original order. Retain its first eligible original A2UI bytes.

    Separate input ownership/missing action parameters from layout eligibility. cost_ns
    is local adjudication time, including compiler and strict audit, excluding selector.
    """
    import catalog14
    import commercial_endpoint
    import fidelity
    import packing
    import pilot

    alternatives = defaultdict(list)
    names = [o["id"] for o in menu]
    require(len(names) == len(set(names)), "Duplicate skeleton name")
    require(only is None or only in names, "Unregistered selected skeleton")
    for item in packing.options(content, source):
        require(item["id"] in names, "Variant outside eligible menu")
        alternatives[item["id"]].append(item)
    cases = []
    for original in menu:
        name = original["id"]
        if only is not None and name != only:
            continue
        case = {
            "id": name,
            "description": pilot.choice_desc(original),
            "trials": [],
            "selected": None,
            "raw": None,
        }
        variants = [original, *alternatives[name]]
        fillings = [v.get("variant_id", "default") for v in variants]
        require(len(fillings) == len(set(fillings)), "Duplicate filling")
        case["registered_fillings"] = fillings
        for opt, filling in zip(variants, fillings, strict=True):
            start = perf_counter_ns()
            counted_compile = Mock(wraps=catalog14._compiler())
            with patch.object(catalog14, "_compiler", return_value=counted_compile):
                result, raw = commercial_endpoint.trial(content, source, opt)
            errors = list(result["errors"])
            scope, missing = None, []
            if raw is not None:
                native = [json.loads(line) for line in raw.splitlines() if line.strip()]
                if filling == "default":
                    scope = _default_scope(content, source, opt, native)
                    missing = scope["missing_arguments"]
                    errors.extend(scope["errors"])
                else:
                    scope = fidelity.check(content, source, opt, native)
                    missing = scope["argument_data_missing"]
                    legacy = (
                        "native text/binding multiplicity or emitted handler changed"
                    )
                    if (
                        legacy in errors
                        and result["fidelity"]["all_handlers_exact"]
                        and scope["pass"]
                    ):
                        errors.remove(legacy)
                    errors.extend(scope["errors"])
            elapsed = perf_counter_ns() - start
            passed = raw is not None and not errors
            trial = {
                "filling": filling,
                "passed": passed,
                "cost_ns": elapsed,
                "raw": raw,
                "compiler_invocations": counted_compile.call_count,
                "native_sha256": sha256(raw).hexdigest() if raw is not None else None,
                "rows_sha256": sha256(
                    pilot.wire(opt["commercial_rows"]).encode()
                ).hexdigest(),
                "missing_arguments": missing,
                "errors": errors,
                "scope": scope,
                "commercial_errors": result["errors"],
                "commercial_warnings": result["warnings"],
            }
            case["trials"].append(trial)
            if passed:
                case.update(selected=filling, raw=raw)
                break
        cases.append(case)
    return cases
