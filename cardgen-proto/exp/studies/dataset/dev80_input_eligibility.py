"""Freeze development-only pre-planning inputs; never open selected layouts or held-out answers."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import registry_crosscheck as rc
from public_preflight import legacy_view

RELEASE = "layout_comparison_paper_candidate_v1"
REVISION = "11ae00df70920245500dff7a867e02d4de72c26a"
PINS = {
    "release": "b4d1130e94ab2cba3703b231881833ea5e805fb28cdbf08d3e9ae029dc4c1086",
    "family_locks": "b77d7ff10e15b63d894f46136d388bc8c76ff5fe2f7b16fa32b84d8afc0045dd",
    "sim_parents": "b809f08a835747343d4729935969f63bba4bb9d06db1109eec1ca95581b50671",
    "pilot": "286a158f61da159dc7752b7033b268bcb41e94eb3fe786d52fb35e071393af4b",
    "pilot_manifest": "b941abc60f1296638d3a8e3a7c924fb05163ecab03ee5b93ec8a8342d3696061",
    "identity_manifest": "932821b33cc7b976b214d797841c23516e985e9e116752f802cf516dd74b4dc6",
    "p0": "5ed67748b96e96c71b9d261005a6dc057a0e48ba47866f5cc67e5e5ebf2ca8b0",
    "registry": "49d52ec34f8bec5650da151aff3dff0e78f8274bf763659797bf49d3de07b8ce",
}
TABLE = (
    Path(__file__).resolve().parents[4]
    / "paper/out/tables/dev80_input_eligibility.json"
)
BUSINESS = (
    "title",
    "description",
    "size",
    "userQuery",
    "originalQuery",
    "candidateAssetIds",
    "candidateDataBindings",
    "candidateEventCandidates",
)
FRAME = (
    "dataModel",
    "initialDataModel",
    "initialData",
    "firstFrame",
    "firstFrameData",
    "sampleData",
    "sample_data",
)


def wire(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def hashed(raw):
    return hashlib.sha256(raw).hexdigest()


def verified(path, expected):
    data = path.read_bytes()
    rc.require(hashed(data) == expected, "Source changed: " + path.name)
    return data


def rows(raw):
    return [json.loads(line) for line in raw.splitlines()]


def eligible(develop, old, parents, families):
    dev = {x["task_id"] for x in old if x["source"] == "dev"}
    excluded = {families[t] for t in dev | parents}
    return sorted(t for t in develop if families[t] not in excluded)


def get_scope(card, ranges):
    # The commercial query has app metadata inside deviceInfo, often absent from the released projection.
    scope = {
        k: card["content"][k]
        for k in ("romVersion", "appVersion", "prdVer")
        if k in card["content"]
    }
    device = card.get("deviceInfo", {})
    if "prdVer" in device:
        rc.require(
            "prdVer" not in scope or scope["prdVer"] == device["prdVer"],
            "Conflicting app versions",
        )
        scope["prdVer"] = device["prdVer"]
    if "romVersion" in card:
        rc.require(
            "romVersion" not in scope or scope["romVersion"] == card["romVersion"],
            "Conflicting ROM",
        )
        scope["romVersion"] = card["romVersion"]
    return rc.possible_scopes(scope, ranges)


def sampled(schema, parts):
    """A schema element with sampleValue supplies a type fixture for index zero only."""
    element = False
    for i, part in enumerate(parts):
        if "sampleValue" in schema:
            state, value = rc.concrete(schema["sampleValue"], parts[i:])
            break
        if schema.get("type") == "array":
            if part != "0" or not isinstance(schema.get("items"), dict):
                return "index_without_concrete_sample", None
            element = True
            schema = schema["items"]
        elif part in schema.get("properties", {}):
            schema = schema["properties"][part]
        else:
            return "field_absent", None
    else:
        state, value = (
            ("available", schema["sampleValue"])
            if "sampleValue" in schema
            else ("sample_absent", None)
        )
    if state != "available":
        return state, None
    if not isinstance(value, (str, int, float, Decimal, bool)) or (
        isinstance(value, str) and not value.strip()
    ):
        return "empty_or_nonscalar", None
    if isinstance(value, Decimal):
        value = float(value)
    return ("registry_first_item_fixture" if element else "registry_sampleValue"), value


def clock_value(card, binding, parts):
    timestamp = card.get("deviceInfo", {}).get("time")
    if not isinstance(timestamp, str) or not re.fullmatch(r"\d{17}", timestamp):
        return None
    try:
        current = date(int(timestamp[:4]), int(timestamp[4:6]), int(timestamp[6:8]))
    except ValueError:
        return None
    cap = binding["capabilityId"]
    if cap == "GetCurrentTime":
        if parts == ("currentDate",):
            return current.isoformat()
        if parts == ("dayOfWeek",):
            return "星期" + "一二三四五六日"[current.weekday()]
    if cap == "GetCountdownDays" and parts == ("countdownDays",):
        target = binding.get("arguments", {}).get("targetDate")
        if isinstance(target, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", target):
            try:
                return (date.fromisoformat(target) - current).days
            except ValueError:
                pass
    return None


def action_refs(obj):
    if isinstance(obj, dict):
        if isinstance(obj.get("path"), str) and obj["path"].startswith("/"):
            yield obj["path"]
        for value in obj.values():
            yield from action_refs(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from action_refs(value)
    elif isinstance(obj, str):
        yield from re.findall(r"\$\{(/[^}]+)\}", obj)


def resolve(card, path, binding, versions, caps):
    business = card["content"]
    root = binding["writeResultTo"].rstrip("/")
    parts = rc.tokens(path[len(root) :])
    sources = [
        ("content", business),
        *((k, business[k]) for k in FRAME if isinstance(business.get(k), dict)),
    ]
    update = business.get("updateDataModel", {})
    if isinstance(update, dict) and update.get("path") == "/" and "value" in update:
        sources.append(("updateDataModel.value", update["value"]))
    direct = [
        (k, v)
        for k, frame in sources
        for st, v in [rc.concrete(frame, rc.tokens(path))]
        if st == "available"
    ]
    if direct:
        value = direct[0][1]
        if any(not rc.equal(v, value) for _, v in direct):
            return "source_value_conflict", None
        if not isinstance(value, (str, int, float, bool)) or (
            isinstance(value, str) and not value.strip()
        ):
            return "empty_or_nonscalar", None
        return "original_value:" + direct[0][0], value
    derived = clock_value(card, binding, parts)
    if derived is not None:
        return "caller_snapshot_derived", derived
    options = [
        sampled(caps[v][binding["capabilityId"]], parts)
        if binding["capabilityId"] in caps[v]
        else ("capability_absent", None)
        for v in versions
    ]
    if not options:
        return "unknown_registry", None
    if any(
        status != options[0][0] or not rc.equal(value, options[0][1])
        for status, value in options
    ):
        return "versions_disagree", None
    return options[0]


def case_fields(card, versions, caps):
    b = card["content"]
    owners = defaultdict(list)
    bindings = b.get("candidateDataBindings", [])
    for i, binding in enumerate(bindings):
        stem = binding["writeResultTo"].rstrip("/")
        for field in binding.get("candidateOutputFields", []):
            path = (
                field
                if field.startswith(stem + "/")
                else stem + "/" + field.lstrip("/")
            )
            if i not in owners[path]:
                owners[path].append(i)
    action_paths = {
        path
        for event in b.get("candidateEventCandidates", [])
        for path in action_refs(event.get("action"))
    }
    fields = []
    for path in [*owners, *sorted(action_paths - owners.keys())]:
        ids = owners.get(
            path,
            [
                i
                for i, binding in enumerate(bindings)
                if path.startswith(binding["writeResultTo"].rstrip("/") + "/")
            ],
        )
        src, value = (
            resolve(card, path, bindings[ids[0]], versions, caps)
            if len(ids) == 1
            else ("no_unique_owner", None)
        )
        row = {
            "path": path,
            "source": src,
            "status": "available" if value is not None else "missing",
            "binding_indices": ids,
            "display_candidate": path in owners,
            "action_reference": path in action_paths,
        }
        if value is not None:
            row["value"] = value
        fields.append(row)
    return fields


def audit(root):
    run = root / "AI/Fusion/runCard"
    vault = root / "GenUI_Evaluation_AnswerVault"
    pub = root / "GenUI_Datasets" / RELEASE
    dev = run / "genui71_six_arms_dev_20261124"
    manifest = json.loads(verified(pub / "manifest.json", PINS["release"]))

    def read_dev(name):
        return verified(pub / "dev" / name, manifest["outputs"]["dev/" + name])

    roster = {r["task_id"]: r["size"] for r in rows(read_dev("case_index.jsonl"))}
    queries = {
        r["task_id"]: r["original_request"]
        for r in rows(read_dev("requests_for_review.jsonl"))
    }
    rc.require(
        roster.keys() == queries.keys() and len(roster) == 92, "Wrong developing roster"
    )
    families = {
        t: r["family_id"]
        for r in rows(
            verified(vault / RELEASE / "split_locks.jsonl", PINS["family_locks"])
        )
        if r["retained_splits"] == ["dev"]
        for t in r["retained"]
    }
    old = json.loads(
        verified(run / "genui71_fixed_layout_pilot_20261124/pilot.json", PINS["pilot"])
    )["rows"]
    sim = {r["task_id"] for r in old if r["source"] == "sim"}
    parents = {
        t
        for line in verified(
            vault / "layout_simulated_wide6_v1/reference_index.jsonl",
            PINS["sim_parents"],
        ).splitlines()
        for r in [json.loads(line)]
        if r["task_id"] in sim
        for t in r["derivation"]["dev_task_ids"]
    }
    ids = eligible(roster, old, parents, families)
    rc.require(
        len(ids) == 80 and len({families[t] for t in ids}) == 76,
        "Unexpected family exclusions",
    )
    identity_dir = vault / "layout_comparison_pr798_96390f9"
    identity = json.loads(
        verified(identity_dir / "manifest.json", PINS["identity_manifest"])
    )
    raw_index = verified(
        identity_dir / "identity_and_provenance.jsonl",
        identity["outputs"]["identity_and_provenance.jsonl"],
    )
    # Select development identities before decoding any row; only their original file locators are used.
    wanted = {t.encode() for t in ids}
    locators = {}
    for line in raw_index.splitlines():
        match = re.search(rb'"task_id"\s*:\s*"([^"]+)"', line)
        if match and match[1] in wanted:
            row = json.loads(line)
            rc.require(
                row["collection"] == "dev"
                and row["source"] == "layout_comparison_20261124",
                "Unexpected source",
            )
            locators[row["task_id"]] = row["original_task_id"]
    orig = run / "genui71_gold_dataset_audit_20261120"
    files = json.loads(verified(orig / "p0/manifest.json", PINS["p0"]))
    rc.require(files["data_commit"] == REVISION, "Wrong original source revision")
    ranges, caps, _ = rc.registry_files(
        dev / "inputs/registry_samples.json",
        PINS["registry"],
        root / "AI/Fusion/CreateMyCard-main-pr796",
    )
    pilot_index = json.loads(
        verified(dev / "inputs/manifest.json", PINS["pilot_manifest"])
    )
    pilot_registry = json.loads(
        verified(dev / "inputs/registry_samples.json", PINS["registry"])
    )["cases"]
    compared = 0
    for old_case in pilot_index["cases"]:
        if old_case["type"] != "historical":
            continue
        old_card = json.loads(
            verified(
                orig
                / "source/debug_tools/Datasets/online_updated"
                / Path(old_case["source_locator"]).name,
                old_case["source_sha"],
            )
        )
        original = {f["path"]: f for f in pilot_registry[old_case["id"]]["paths"]}
        _, old_versions = get_scope(old_card, ranges)
        replayed = {f["path"]: f for f in case_fields(old_card, old_versions, caps)}
        rc.require(original.keys() == replayed.keys(), "Pilot fields differ")
        for path, field in replayed.items():
            prior = original[path]
            rc.require(
                (field["status"] == "available") == (prior["source_kind"] != "missing")
                and rc.equal(field.get("value"), prior.get("value")),
                "Pilot sample failed replay",
            )
            compared += 1
    rc.require(compared == 55, "Unexpected historical pilot field denominator")
    cases = []
    for t in ids:
        stem = locators[t]
        rc.require(re.fullmatch(r"Q[0-9]{3,}", stem), "Invalid source locator")
        name = stem + ".json"
        sha = files["files"][name]["sha256"]
        loc = "debug_tools/Datasets/online_updated/" + name
        card = json.loads(verified(orig / "source" / loc, sha))
        projection, _ = legacy_view(card)
        rc.require(projection == queries[t], "Development request projection mismatch")
        content = {k: card["content"][k] for k in BUSINESS if k in card["content"]}
        rc.require(content["size"] == roster[t], "Caller size differs")
        scope, versions = get_scope(card, ranges)
        fields = case_fields(card, versions, caps)
        cases.append(
            {
                "task_id": t,
                "family_id": families[t],
                "size": roster[t],
                "raw_input_locator": loc,
                "raw_sha256": sha,
                "raw_content": content,
                "candidate_fields": fields,
                "scope_evidence": scope,
                "possible_versions": versions,
            }
        )
    return cases


def summarize(cases, private_sha):
    counts = Counter()
    coverage = Counter()
    action = Counter()
    complete = []
    for row in cases:
        display = [f for f in row["candidate_fields"] if f["display_candidate"]]
        counts.update(f["source"] for f in display)
        valid = sum(f["status"] == "available" for f in display)
        if display and valid == len(display):
            complete.append(row)
        coverage[
            "all"
            if valid == len(display) and display
            else "partial"
            if valid
            else "none"
        ] += 1
        action.update(
            f["source"]
            for f in row["candidate_fields"]
            if f["action_reference"] and not f["display_candidate"]
        )
    return {
        "schema": "dev80.input_eligibility.v1",
        "development_tasks": len(cases),
        "development_families": len({x["family_id"] for x in cases}),
        "pilot_historical": 8,
        "pilot_simulated": 2,
        "pilot_calibration_display_and_action_paths_exact": 55,
        "removed_pilot_and_linked_real_development_rows": 12,
        "previous_development_exposure": "development split; not a new holdout",
        "sizes": dict(Counter(r["size"] for r in cases)),
        "candidate_value_coverage": dict(coverage),
        "complete_display_families": len({r["family_id"] for r in complete}),
        "complete_display_sizes": dict(Counter(r["size"] for r in complete)),
        "original_display_values_found": sum(
            n for k, n in counts.items() if k.startswith("original_value:")
        ),
        "registry_examples_are_runtime_observations": False,
        "cohort_rule": "Use the 92-task frozen development split. Exclude entire families of the 8 real pilot tasks and both simulated pilots' real development parents. Selected reference layouts and held-out answers are never planning inputs.",
        "planning_input": "Whitelisted business fields from the original CardSpec content and all declared display paths in their original order. The released review projection also contains an outer query override. Keep extra action argument paths out of the display candidate list.",
        "sample_rule": "Prefer an explicit first-frame value, then the three pilot clock-based derivations, then a consistent registered sample in all plausible version scopes. An array item schema may represent position zero as a type fixture only. Other positions need a concrete registered array. Preserve missing values.",
        "display_field_evidence": dict(counts),
        "action_only_field_evidence": dict(action),
        "scope_evidence": dict(Counter(r["scope_evidence"] for r in cases)),
        "native_or_model_calls": 0,
        "private_input_sha256": private_sha,
        "source_sha256": PINS,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("custodian_home", type=Path)
    parser.add_argument(
        "--freeze",
        action="store_true",
        help="Create the private, development-only immutable manifest",
    )
    parser.add_argument(
        "--output", type=Path, help="Otherwise verify the published aggregate"
    )
    args = parser.parse_args()
    cases = audit(args.custodian_home)
    raw = b"".join(wire(row) + b"\n" for row in cases)
    if args.freeze:
        folder = (
            args.custodian_home
            / "GenUI_Evaluation_AnswerVault/dev80_input_eligibility_20261130"
        )
        folder.mkdir(exist_ok=True)
        target = folder / "inputs.private.jsonl"
        if target.exists():
            rc.require(target.read_bytes() == raw, "Existing private manifest differs")
        else:
            with target.open("xb") as f:
                f.write(raw)
    result = summarize(cases, hashed(raw))
    if args.output:
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        rc.require(result == json.loads(TABLE.read_bytes()), "Published metrics differ")
    print("Verified development-only input eligibility.")


if __name__ == "__main__":
    main()
