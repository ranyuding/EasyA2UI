"""Validate the emitted A2UI and first-frame snapshot against a frozen packing ledger.

Requires the calling experiment to enforce the commercial geometry gate independently.
The checker covers supported expressions and native node types in the frozen study.
"""

import ast
import json
import re
from collections import Counter

from .portable_packing import PRIMARY
from .portable_packing import value as fact_value

MISSING = object()
CONTAINERS = {"Column", "Row", "Stack", "Flex", "Grid", "RelativeContainer"}
DECORATION = {"Divider", "Blank", "Image", "SymbolGlyph", "LoadingProgress"}
TERM = re.compile(
    r"""\s*(?:\$\{(/[^{}]*)\}|('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"))\s*"""
)


def unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("重复 JSON 属性：" + k)
        obj[k] = v
    return obj


def canonical(x):
    return json.dumps(
        x, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def tokenize(expr):
    if (
        isinstance(expr, dict)
        and set(expr) == {"path"}
        and isinstance(expr["path"], str)
        and expr["path"].startswith("/")
    ):
        return [("path", expr["path"])]
    if not isinstance(expr, str):
        return None
    if not expr.strip().startswith("{{"):
        return [("text", expr)]
    expr = expr.strip()
    if not expr.endswith("}}"):
        return None
    rest = expr[2:-2].strip()
    result = []
    while rest:
        m = TERM.match(rest)
        if not m:
            return None
        if m.group(1) is not None:
            result.append(("path", m.group(1)))
        else:
            try:
                result.append(("text", ast.literal_eval(m.group(2))))
            except (SyntaxError, ValueError):
                return None
        rest = rest[m.end() :].strip()
        if not rest:
            return result
        if not rest.startswith("+") or not rest[1:].strip():
            return None
        rest = rest[1:]
    return None


def resolve(obj, pointer):
    for key in pointer.split("/")[1:]:
        key = key.replace("~1", "/").replace("~0", "~")
        if isinstance(obj, list) and key.isdecimal() and int(key) < len(obj):
            obj = obj[int(key)]
        elif isinstance(obj, dict) and key in obj:
            obj = obj[key]
        else:
            return MISSING
    return obj


def _parse(source):
    ops = ("createSurface", "updateComponents", "updateDataModel")
    lines = [
        json.loads(s, object_pairs_hook=unique)
        for s in source.splitlines()
        if s.strip()
    ]
    if len(lines) != 3 or any(
        set(x) != {"version", op} or x["version"] != "v0.9" for x, op in zip(lines, ops)
    ):
        raise ValueError("需要顺序正确的三条 v0.9 消息")
    create, tree, update = (m[k] for m, k in zip(lines, ops))
    if not all(isinstance(m, dict) for m in (create, tree, update)):
        raise TypeError("消息负载必须为对象")
    if create.get("catalogId") != "ohos.a2ui.extended.catalog.form":
        raise ValueError("原生 catalogId 未匹配商用宿主")
    if not create.get("surfaceId") or any(
        m.get("surfaceId") != create["surfaceId"] for m in (tree, update)
    ):
        raise ValueError("surfaceId 不一致")
    if update.get("path") != "/" or not isinstance(update.get("value"), dict):
        raise ValueError("缺根路径的首帧数据")
    nodes = {}
    for node in tree["components"]:
        nid = node["id"]
        if not isinstance(nid, str) or not nid or nid in nodes:
            raise ValueError("节点 ID 无效或重复")
        nodes[nid] = node
    root = tree["root"]
    parent = {root: None}
    ordered = []
    stack = [root]
    while stack:
        nid = stack.pop()
        if nid not in nodes:
            raise ValueError("树引用不存在的节点")
        ordered.append(nid)
        children = nodes[nid].get("children", [])
        if not isinstance(children, list):
            raise TypeError("树的 children 不是有序列表")
        for ch in children:
            if not isinstance(ch, str) or ch in parent:
                raise ValueError("节点有环、重复或多父归属")
            parent[ch] = nid
        stack.extend(reversed(children))
    if set(ordered) != set(nodes):
        raise ValueError("有不可从根访问的节点")
    return root, nodes, ordered, parent, update["value"]


def _ancestors(node, parent):
    result = []
    while node is not None:
        result.append(node)
        node = parent[node]
    return result


def _visible(node):
    style = node.get("styles", {})
    return not (
        str(style.get("visibility", "")).lower() in {"hidden", "none", "invisible"}
        or style.get("opacity") == 0
        or style.get("width") == 0
        or style.get("height") == 0
        or (node.get("component") == "Text" and style.get("fontSize") == 0)
    )


def atoms(tokens):
    """Keep references typed and ordered, and ignore spaces at component boundaries."""
    result = []
    for kind, value in tokens:
        if kind == "path":
            result.append((kind, value))
        else:
            result.extend(("glyph", char) for char in value.strip())
    return result


def expression_atoms(expression):
    tokens = tokenize(expression)
    if tokens is None:
        raise ValueError("unrecognized native text expression")
    return atoms(tokens)


def _roots(value):
    return (value,) if isinstance(value, str) else tuple(value)


def _action_paths(handler):
    if isinstance(handler, dict):
        if set(handler) == {"path"} and isinstance(handler["path"], str):
            yield handler["path"]
        for value in handler.values():
            yield from _action_paths(value)
    elif isinstance(handler, list):
        for value in handler:
            yield from _action_paths(value)
    elif isinstance(handler, str):
        yield from re.findall(r"\$\{(/[^{}]+)\}", handler)


def _audit(content, source, option, native):
    payload = "\n".join(canonical(message) for message in native)
    root, nodes, order, parent, frame = _parse(payload)
    ancestors = {nid: set(_ancestors(nid, parent)) for nid in order}
    hidden = set()
    text = {}
    clicks = {}
    for nid in order:
        node = nodes[nid]
        if parent[nid] in hidden or not _visible(node):
            hidden.add(nid)
        if node.get("onClick"):
            if nid in hidden or not isinstance(node["onClick"], list):
                raise ValueError(f"hidden or malformed handler at {nid}")
            clicks[nid] = node["onClick"]
        if nid in hidden:
            continue
        if node["component"] in {"Button", "Text"}:
            expr = node.get("content", node.get("label", ""))
            if expr not in ("", "\u200b"):
                text[nid] = expression_atoms(expr)
        elif node["component"] not in CONTAINERS | DECORATION:
            raise ValueError(
                f"unverified visual component {node['component']} at {nid}"
            )

    facts = {item["id"]: item for item in content["items"]}
    actions = {item["id"]: item for item in content["actions"]}
    if len(facts) != len(content["items"]) or len(actions) != len(content["actions"]):
        raise ValueError("nonunique frozen semantic id")
    if set(option["facts"]) != set(facts) or set(option["actions"]) != set(actions):
        raise ValueError("slot ledger omits or introduces facts/actions")

    errors = []
    claimed = Counter()
    claimed_handlers = Counter()

    def local_nodes(components, universe):
        if not components or len(set(components)) != len(components):
            raise ValueError("empty or repeated slot id")
        if any(n not in nodes or n in hidden for n in components):
            raise ValueError("assigned slot absent or hidden: " + ", ".join(components))
        if len(components) > 1 and len({parent[n] for n in components}) != 1:
            raise ValueError("field pieces originate from separate components")
        if len(components) > 1:
            siblings = nodes[parent[components[0]]]["children"]
            positions = sorted(siblings.index(n) for n in components)
            if positions[-1] - positions[0] + 1 != len(positions):
                raise ValueError("nonadjacent pieces of one fact")
        return [n for n in universe if any(host in ancestors[n] for host in components)]

    def read_slot(components):
        leaves = local_nodes(components, text)
        claimed.update(leaves)
        return [text[n] for n in leaves]

    if content.get("title"):
        if read_slot(_roots(option["title_component"])) != [
            expression_atoms(content["title"])
        ]:
            errors.append("title content changed")
    elif option.get("title_component"):
        errors.append("extra title")

    by_slot = {}
    for ident in facts:
        by_slot.setdefault(_roots(option["facts"][ident]), []).append(ident)
    if "atomic_groups" in option:
        ordered = {}
        for group in option["atomic_groups"]:
            ids = group["facts"]
            hosts = tuple(group["components"])
            if (
                hosts in ordered
                or hosts not in by_slot
                or Counter(ids) != Counter(by_slot[hosts])
            ):
                raise ValueError("atomic group differs from field assignment")
            ordered[hosts] = ids
        if set(ordered) != set(by_slot):
            raise ValueError("incomplete atomic groups")
        by_slot = ordered

    # These two registered contracts explicitly identify primary/support. Verify
    # placement on the final graph, even if someone changes a candidate's ledger.
    rows = {r[0]: r for r in option.get("commercial_rows", []) if len(r) >= 3}
    layout = rows.get("root")
    role_scopes = None
    if layout and len(layout) == 4 and layout[1] == "Layout":
        name = layout[2].get("layout")
        if name == "S-title-dual-content" and len(layout[3]) == 3:
            role_scopes = layout[3][1:]
        elif name == "S-title-content-action" and len(layout[3]) == 3:
            body = rows.get(layout[3][1], [])
            if (
                len(body) == 4
                and body[1] == "Group"
                and body[2].get("variant") == "hero-support"
            ):
                role_scopes = body[3]
    if role_scopes and len(role_scopes) != 2:
        raise ValueError("ambiguous primary/support geometry")
    group_trace = []
    for hosts, ids in by_slot.items():
        items = [facts[ident] for ident in ids]
        leaves = read_slot(hosts)
        expected = [expression_atoms(fact_value(item)) for item in items]
        if role_scopes:
            for item in items:
                slot = role_scopes[0 if item["role"] in PRIMARY else 1]
                if any(slot not in ancestors[host] for host in hosts):
                    errors.append(
                        f"{item['id']}: outside its assigned primary/support region"
                    )
        if len(items) > 1:
            owners = {item.get("entity") for item in items}
            roles = {item.get("role") for item in items}
            if len(owners) != 1 or not all(owners) or len(roles) != 1 or not all(roles):
                errors.append(
                    f"{ids}: distinct or unknown owner/role shares a text row"
                )
            matches = len(leaves) == 1 and leaves[0] == [
                token for field in expected for token in field
            ]
        else:
            item = items[0]
            matches = [token for leaf in leaves for token in leaf] == expected[0]
            # For a caption below a reading, the exact original caption is the
            # second text leaf and the exact value (with its unit) is the first.
            if not matches and len(leaves) == 2 and item.get("label"):
                label = expression_atoms(item["label"])
                reading = expression_atoms(fact_value({**item, "label": ""}))
                matches = expected[0] == label + reading and leaves == [reading, label]
        if not matches:
            errors.append(
                f"{ids}: text, binding, unit, or local grouping changed at {hosts}"
            )
        group_trace.append({"facts": ids, "nodes": list(hosts), "matches": matches})

    allowed = source.get("action_handlers", {}) | {
        a["id"]: a["handler"]
        for a in source.get("candidate_actions", [])
        if a.get("handler")
    }
    required_args = set()
    handler_errors = []
    for ident, action in actions.items():
        scope = _roots(option["actions"][ident])
        if read_slot(scope) != [expression_atoms(action["label"])]:
            errors.append(f"{ident}: visible action label differs")
        bound = local_nodes(scope, clicks)
        claimed_handlers.update(bound)
        if (
            len(bound) != 1
            or ident not in allowed
            or clicks[bound[0]] != [allowed[ident]]
        ):
            handler_errors.append(f"{ident}: local handler differs")
        if ident in allowed:
            required_args.update(_action_paths(allowed[ident]))
    if (
        set(claimed_handlers) != set(clicks)
        or any(n != 1 for n in claimed_handlers.values())
        or root in clicks
    ):
        handler_errors.append("extra, missing, repeated or surface-wide handler")
    if set(claimed) != set(text) or any(n != 1 for n in claimed.values()):
        errors.append("unassigned or multiply claimed visible text")
    text_pass = not errors
    errors.extend(handler_errors)

    missing_args = []
    sample_errors = []
    fact_paths = {f["path"] for f in facts.values() if f.get("path")}
    for ptr in sorted(fact_paths | required_args):
        before = resolve(source["sample_data"], ptr)
        after = resolve(frame, ptr)
        if ptr in required_args and (before is MISSING or after is MISSING):
            missing_args.append(ptr)
        if (
            before is MISSING
            and after is MISSING
            and ptr in required_args
            and ptr not in fact_paths
        ):
            continue
        if (
            before is MISSING
            or after is MISSING
            or canonical(before) != canonical(after)
        ):
            sample_errors.append(f"missing or changed frozen sample: {ptr}")
    exact_frame = canonical(source["sample_data"]) == canonical(frame)
    if not exact_frame:
        sample_errors.append("first frame differs from selected source snapshot")
    errors.extend(sample_errors)
    return {
        "pass": not errors,
        "errors": errors,
        "all_text_bindings_once": text_pass,
        "all_handlers_exact": not handler_errors,
        "argument_data_missing": missing_args,
        "action_arguments_ready": not missing_args
        and not handler_errors
        and not sample_errors,
        "same_selected_snapshot": exact_frame,
        "primary_support_scopes_verified": bool(role_scopes),
        "groups": group_trace,
        "geometry": "external commercial compiler gate",
    }


def check(content, source, option, native):
    try:
        return _audit(content, source, option, native)
    except (ValueError, TypeError, IndexError, KeyError) as exc:
        return {
            "pass": False,
            "errors": [str(exc)],
            "all_text_bindings_once": False,
            "all_handlers_exact": False,
            "argument_data_missing": [],
            "action_arguments_ready": False,
            "same_selected_snapshot": False,
            "geometry": "external commercial compiler gate",
        }
