"""Record original binding scope for plan items whose semantic owner is missing."""

from collections import defaultdict

from .portable_packing_fidelity import resolve


def _record_path(path, snapshot):
    parts = path.split("/")
    for end in reversed(range(2, len(parts) + 1)):
        parent = resolve(snapshot, "/".join(parts[: end - 1]))
        if isinstance(parent, list):
            return "/".join(parts[:end])
    return None


def audit_missing_owners(content, planner_input, snapshot):
    """Return provenance evidence without changing the selection or inferring an owner."""
    producers = defaultdict(set)
    for index, binding in enumerate(planner_input["data_capabilities"]):
        base = binding["writeResultTo"].rstrip("/")
        for suffix in binding["candidateOutputFields"]:
            producers[base + "/" + suffix.lstrip("/")].add(index)

    samples = defaultdict(list)
    for field in planner_input["fields"]:
        samples[field["path"]].append(field)

    evidence = []
    for section in ("items", "actions"):
        for entry in content[section]:
            if (entry.get("entity") or "").strip():
                continue
            row = {"section": section, "ref": entry["id"]}
            path = entry.get("path") if section == "items" else None
            matches = producers.get(path, ())
            candidates = samples.get(path, ())
            if path is None:
                row["status"] = "no_selected_binding"
            elif len(matches) != 1:
                row["status"] = "producer_not_unique"
            elif len(candidates) != 1 or not candidates[0]["has_sample"]:
                row["status"] = "sample_not_verified"
            else:
                actual = resolve(snapshot, path)
                saved = candidates[0]["value"]
                if type(actual) is type(saved) and actual == saved:
                    row.update(
                        status="source_scope_verified",
                        binding_index=next(iter(matches)),
                        record_path=_record_path(path, snapshot),
                    )
                else:
                    row["status"] = "sample_not_verified"
            evidence.append(row)
    return evidence
