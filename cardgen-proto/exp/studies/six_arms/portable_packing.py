"""Generate the two development-study packing alternatives inside caller-approved skeletons.

Pass the original menu in its frozen order. Candidates contain actual Compact rows and
a field-to-component ledger. Check geometry with the registered compiler separately.
"""

import json
import re
from itertools import combinations

PRIMARY = {"primary", "headline", "metric", "focus", "value", "main"}


def _quote(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def value(u):
    """Match the frozen executor's first-frame label/value/unit display."""
    text = u["text"]
    prefix = u.get("label") or ""
    prefix = prefix + " " if prefix and not text.startswith(prefix) else ""
    unit = u.get("unit") or ""
    suffix = unit if unit and not text.endswith(unit) else ""
    if not u.get("path"):
        return prefix + text + suffix
    if not prefix and not suffix:
        return {"path": u["path"]}
    parts = (
        ([_quote(prefix)] if prefix else [])
        + ["${" + u["path"] + "}"]
        + ([_quote(suffix)] if suffix else [])
    )
    return "{{ " + " + ".join(parts) + " }}"


def _pointer(data, path):
    for token in path[1:].split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        data = data[int(key)] if isinstance(data, list) else data[key]
    return data


def joined(group):
    values = [value(u) for u in group]
    if len(values) == 1:
        return values[0]
    if all(isinstance(v, str) and not v.startswith("{{") for v in values):
        return " ".join(values)
    tokens = []
    for v in values:
        if isinstance(v, dict):
            tokens.append("${" + v["path"] + "}")
        elif v.startswith("{{"):
            tokens.append(v[2:-2].strip())
        else:
            tokens.append(_quote(v))
    return "{{ " + " + ' ' + ".join(tokens) + " }}"


def component(key, kind, properties, *children):
    row = [key, kind, properties]
    if children:
        row.append(list(children))
    return row


def detail_component(groups):
    return component(
        "details",
        "SecondaryBody",
        {
            "items": [{"value": joined(group)} for group in groups],
            "columns": 1,
        },
    )


def detail_groups(groups):
    return [
        {
            "facts": [fact["id"] for fact in group],
            "components": [f"details_item{index}"],
        }
        for index, group in enumerate(groups)
    ]


def assemble(
    layout, variant, description, rows, groups, title, actions, content, source
):
    # Resolve visible data and the unmodified handlers' auxiliary inputs against
    # precisely this snapshot. Missing parameters remain explicitly unresolved.
    paths = dict.fromkeys(fact["path"] for fact in content["items"] if fact.get("path"))
    handlers = [row[2]["onClick"] for row in rows if "onClick" in row[2]]
    parameters = sorted(set(re.findall(r"\$\{(/[^{}]+)\}", json.dumps(handlers))))
    snapshot = source.get("sample_data", {})
    data = [[path, _pointer(snapshot, path)] for path in paths]
    missing = []
    for path in parameters:
        if path in paths:
            continue
        try:
            value = _pointer(snapshot, path)
        except (KeyError, IndexError, TypeError, ValueError):
            missing.append(path)
        else:
            data.append([path, value])
    selectors = {
        fact: group["components"] for group in groups for fact in group["facts"]
    }
    return {
        "id": layout,
        "variant_id": variant,
        "description": description,
        "commercial_rows": rows + data,
        "title_component": title,
        "actions": actions,
        "facts": selectors,
        "atomic_groups": groups,
        "unresolved_action_paths": missing,
    }


def separate_label(fact):
    # The original formatter deduplicates prefixes already present in the value.
    # Reintroducing such a prefix as a caption would change frozen content.
    label = fact.get("label")
    return bool(label and fact.get("path") and not fact["text"].startswith(label))


def vertical_metric(content, source, main, support):
    layout = "S-title-dual-content"
    rows = [
        component("root", "Layout", {"layout": layout}, "title", "primary", "details"),
        component("title", "SingleLineTitle", {"title": content["title"]}),
        component(
            "primary", "Group", {"variant": "label-value"}, "metric_label", "hero"
        ),
        component(
            "metric_label", "EmphasisText", {"mainText": main["label"], "fontSize": 18}
        ),
        component(
            "hero",
            "EmphasisText",
            {
                "mainText": value({**main, "label": ""}),
                "fontSize": 18,
            },
        ),
    ]
    groups = [[item] for item in support]
    rows.append(detail_component(groups))
    primary = {"facts": [main["id"]], "components": ["metric_label", "hero"]}
    return assemble(
        layout,
        "stacked-label-value",
        "主字段的原标签与读数分两行，辅助字段逐项展示",
        rows,
        [primary, *detail_groups(groups)],
        "title",
        {},
        content,
        source,
    )


def record_key(fact):
    path = fact.get("path")
    if not fact.get("entity") or not path or "/" not in path.lstrip("/"):
        return None
    return fact["entity"], fact["role"], path.rsplit("/", 1)[0]


def support_assignments(support):
    # Keep the original order first. One same-record pairing can save one text
    # line. Only reorder properties within a contiguous explicit source record.
    separate = [[fact] for fact in support]
    yield "separate", separate
    for i, j in combinations(range(len(support)), 2):
        key = record_key(support[i])
        if key is None or any(record_key(fact) != key for fact in support[i : j + 1]):
            continue
        groups = [group for k, group in enumerate(separate) if k != j]
        groups[i] = [support[i], support[j]]
        yield f"pair-{i + 1}-{j + 1}", groups


def peer_metrics(content, source, primary, support, original):
    layout = "S-title-content-action"
    # Reuse the exact button role, handler object, label and commercial id.
    action_row = next(
        row
        for row in original["commercial_rows"]
        if len(row) > 2 and row[1] == "PillButton"
    )
    action = content["actions"][0]
    base = [
        component(
            "root",
            "Layout",
            {"layout": layout, "variant": "direct-flush"},
            "head",
            "body",
            action_row[0],
        ),
        component(
            "head", "SingleLineTitle", {"title": content["title"], "fontSize": 12}
        ),
        component("body", "Group", {"variant": "hero-support"}, "pair", "details"),
        component("pair", "Group", {"variant": "peer-pair"}, "p1", "p2"),
    ]
    primary_groups = []
    for pos, fact in enumerate(primary, 1):
        component_id = f"p{pos}"
        base.append(
            component(
                component_id,
                "EmphasisText",
                {
                    "mainText": value({**fact, "label": ""}),
                    "secondaryText": fact["label"],
                    "fontSize": 18,
                },
            )
        )
        primary_groups.append({"facts": [fact["id"]], "components": [component_id]})
    for name, groups in support_assignments(support):
        rows = [*base, detail_component(groups), action_row]
        yield assemble(
            layout,
            f"peer-values-{name}",
            "同级主值并排，辅助字段只在同一对象内合行",
            rows,
            primary_groups + detail_groups(groups),
            "head",
            {action["id"]: action_row[0]},
            content,
            source,
        )


def options(content, source, eligible_menu):
    """Use only menu entries already validated for the frozen semantic selection."""
    if content["size"] != "2x2" or not content.get("title"):
        return []
    primary = [fact for fact in content["items"] if fact["role"] in PRIMARY]
    support = [fact for fact in content["items"] if fact["role"] not in PRIMARY]
    if not support or not primary or not all(map(separate_label, primary)):
        return []
    eligible = {option["id"]: option for option in eligible_menu}
    if (
        len(primary) == 1
        and not content["actions"]
        and "S-title-dual-content" in eligible
    ):
        return [vertical_metric(content, source, primary[0], support)]
    if (
        len(primary) == 2
        and len(content["actions"]) == 1
        and primary[0].get("entity")
        and primary[0]["entity"] == primary[1].get("entity")
        and primary[0]["role"] == primary[1]["role"]
        and 1 <= len(support) <= 6
        and "S-title-content-action" in eligible
    ):
        return list(
            peer_metrics(
                content, source, primary, support, eligible["S-title-content-action"]
            )
        )
    return []
