"""Check single registered scalar changes in the frozen A2UI text expressions."""

from copy import deepcopy
from math import isfinite

from six_arms.emit_fidelity import tokens
from six_arms.harness_v2.program_stages import StageError, _sample
from six_arms.reference_content import surface_data
from six_arms.selected_bindings import TEXT_FIELDS, inspect_selected


def _variant(value):
    """Use the same typed fixture as the original L5/L6 study."""
    if isinstance(value, bool):
        return not value
    if type(value) in (int, float):
        return value + 1
    for index in range(len(value) - 1, -1, -1):
        if value[index] in "0123456789":
            digit = str((int(value[index]) + 1) % 10)
            return value[:index] + digit + value[index + 1 :]
    return ("乙" if not value.startswith("乙") else "甲") + value[1:]


def _location(data, path):
    """Locate an existing member, decoding each JSON pointer token exactly once."""
    parent = data
    for token in path[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        key = int(token) if isinstance(parent, list) else token
        container, parent = parent, parent[key]
    return container, key


def _texts(controls, data):
    return {
        control: "".join(
            value if kind == "text" else _sample(data, value) for kind, value in parts
        )
        for control, parts in controls.items()
    }


def evaluate(raw, samples, selected):
    """Return an offline result per selected path, including missing or opaque evidence.

    A positive requires that exactly the reachable Text.content and Button.label
    carriers referencing this path change. The original graph and data stay intact.
    """
    trace = inspect_selected(selected, raw)
    result = dict.fromkeys(sorted(trace["expected"]), "unresolved_graph")
    if trace["state"] != "complete":
        return result
    graph, data, prefix = surface_data(raw)
    if prefix:
        return result
    controls = {
        node["id"]: tokens(node[TEXT_FIELDS[node["component"]]])
        for node in graph["components"]
        if node["component"] in TEXT_FIELDS
    }
    try:
        before = _texts(controls, data)
    except StageError:
        before = None

    for path in result:
        if path in trace["absent"]:
            result[path] = "not_referenced"
            continue
        if path not in samples:
            result[path] = "seed_mismatch"
            continue
        seed = samples[path]
        if type(seed) not in (bool, int, float, str) or (
            type(seed) is float and not isfinite(seed)
        ):
            result[path] = "non_scalar"
            continue
        try:
            _sample(data, path)  # Enforce canonical list indices and scalar types.
            parent, key = _location(data, path)
        except StageError:
            result[path] = "seed_mismatch"
            continue
        if type(parent[key]) is not type(seed) or parent[key] != seed:
            result[path] = "seed_mismatch"
            continue
        new_value = _variant(seed)
        if before is None or new_value == seed:
            continue
        changed_data = deepcopy(data)
        parent, key = _location(changed_data, path)
        parent[key] = new_value
        after = _texts(controls, changed_data)
        observed = {
            control for control in controls if before[control] != after[control]
        }
        expected = {c for c, parts in controls.items() if ("path", path) in parts}
        result[path] = "exact_change" if observed == expected else "wrong_effect"
    return result
