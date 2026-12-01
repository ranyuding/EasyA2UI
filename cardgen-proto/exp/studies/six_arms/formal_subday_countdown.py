"""Post-hoc first-frame check for requests explicitly asking for an hours/minutes/seconds countdown."""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms import formal_additional_entry_evidence as previous
from six_arms import native_text_audit as native
from six_arms import required_entry_bounds as entries
from six_arms import selected_binding_frames as frames
from six_arms.fixed_content_repeats import check
from six_arms.formal_same_card_bounds import ENTRY_SHA
from six_arms.native_repeated_facts import PINS
from six_arms.reference_content import surface_data

TABLE = previous.TABLE.with_name("formal_subday_countdown.json")
TERMS = ("时分秒", "每秒", "实时倒数")
REQUIREMENT = re.compile(r"(?:同时|需要|应当)(?:展示|显示)时分秒(?:的)?实时倒数")
NEGATION = re.compile(r"不|勿|别|无需|无须|禁止|避免")
DAY_PATH = "/data/countdown/countdownDays"
ALLOWED_STYLES = {
    "alignItems",
    "clip",
    "justifyContent",
    "padding",
    "fontWeight",
    "lineHeight",
    "maxLines",
    "fontColor",
    "textAlign",
    "height",
    "width",
    "borderRadius",
    "linearGradient",
    "fontSize",
}


def request_status(query):
    if not any(term in query for term in TERMS):
        return "outside"
    if REQUIREMENT.search(query) and not NEGATION.search(query):
        return "explicit"
    return "screened_only"


def verified_requests(batch):
    manifest = json.loads(
        entries.verified(
            batch / "queue/package/manifest.private.json", entries.MANIFEST
        )
    )
    originals = {
        r["task_id"]: r
        for r in entries.lines(
            batch.parent
            / "paper_source219_verification_20261126/requests.private.jsonl",
            entries.REQUEST_INDEX_SHA,
        )
    }
    cases = manifest["cases"]
    check(
        len(cases) == len(originals) == 219
        and {c["id"] for c in cases} == set(originals),
        "Incomplete request roster",
    )
    for c in cases:
        indexed = originals[c["id"]]
        original = json.loads(
            entries.verified(Path(indexed["source_local_path"]), c["original_sha256"])
        )
        packaged = json.loads(
            entries.verified(
                batch / "queue/package/requests" / (c["file_id"] + ".json"),
                c["request_sha256"],
            )
        )
        check(
            c["original_sha256"]
            == indexed["source_file_sha256"]
            == packaged["_custody_original_envelope_sha256"]
            and original["utterance"]["original"] == packaged["originalQuery"]
            and original["content"]["userQuery"] == packaged["userQuery"]
            and (
                "userQuery" not in original
                or original["userQuery"] == packaged["userQuery"]
            ),
            "Original and packaged request disagree",
        )
        yield c, original, packaged


def screen(batch):
    matched, counts = {}, Counter()
    for c, original, packaged in verified_requests(batch):
        state = request_status(packaged["originalQuery"] or packaged["userQuery"])
        counts[state] += 1
        if state == "explicit":
            bindings = packaged["candidateDataBindings"]
            registry = json.loads(
                entries.verified(
                    batch / "queue/package/registry" / (c["file_id"] + ".json"),
                    c["registry_sha256"],
                )
            )
            check(
                original["content"]["candidateDataBindings"] == bindings
                and (
                    "candidateDataBindings" not in original
                    or original["candidateDataBindings"] == bindings
                )
                and registry["id"] == c["id"],
                "Different binding registration",
            )
            paths = {
                b["writeResultTo"] + p
                for b in bindings
                for p in b["candidateOutputFields"]
            }
            matched[c["id"]] = {
                "case": c,
                "only_days": paths == set(registry["binding_samples"]) == {DAY_PATH},
            }
    return matched, dict(counts)


def inspect_text(components, native_texts):
    """Conservative absence witness over a closed Row/Column/Text card and its observed control strings."""
    leaves = {}
    for n in components:
        kind = n["component"]
        expected = {
            "id",
            "component",
            "styles",
            "itemMargin",
            "content" if kind == "Text" else "children",
        }
        if (
            kind not in {"Row", "Column", "Text"}
            or set(n) - expected
            or set(n.get("styles", {})) - ALLOWED_STYLES
        ):
            return "unconfirmed"
        if kind == "Text":
            leaves[n["id"]] = n
    if not leaves or set(leaves) != set(native_texts):
        return "unconfirmed"
    has_day = False
    for text in native_texts.values():
        # A numeric value with another unit, a digital time or an unparsed numeral
        # might encode the countdown. Only unambiguous day numbers can be set aside.
        rest = re.sub(r"[0-9]+\s*天", "", text)
        if any(char.isnumeric() for char in rest):
            return "unconfirmed"
        has_day |= rest != text
    if not has_day:
        return "unconfirmed"
    return (
        "time_label_only"
        if any("时分秒" in s for s in native_texts.values())
        else "no_time_value"
    )


def observe(batch, obs, frame_index):
    prov = obs["provenance"]
    cap = prov["capture"]
    if not cap:
        return "unconfirmed", None
    raw = entries.verified(batch / prov["artifact_ref"], obs["artifact_sha256"])
    paths = frames.verified_paths(batch, obs, raw, frame_index)
    proof = batch / cap["proof_ref"]
    receipt = json.loads(entries.verified(proof, cap["proof_sha256"]))
    phase = {"raw_first": "first_native", "after_common_repair": "final_native"}[
        obs["checkpoint"]
    ]
    check(phase in receipt["phases"], "Capture not assigned to this checkpoint")
    audit = frame_index[cap["proof_ref"]].audit
    identity = (obs["artifact_sha256"], cap["screenshot_sha256"], cap["proof_sha256"])
    if paths != {DAY_PATH} or audit["state"] != "all_control_text_matches":
        return "unconfirmed", identity
    tree = json.loads(
        entries.verified(
            proof.with_name("native-layout.json"), audit["layout_sha256_at_audit"]
        )
    )
    controls = [
        n
        for n in native.nodes(tree)
        if n.get("attributes", {}).get("id") == "a2ui_capture_root"
    ]
    check(len(controls) == 1, "Ambiguous capture root")
    attributes = [n["attributes"] for n in native.nodes(controls[0])]
    if any(
        n.get("type") not in {"Text", "Row", "Column", "Stack", "__Common__"}
        for n in attributes
    ):
        return "unconfirmed", identity
    entries_with_text = [n for n in attributes if n.get("text")]
    if any(
        n["type"] != "Text" or n.get("visible") != "true" for n in entries_with_text
    ):
        return "unconfirmed", identity
    texts = {n["id"]: n["text"] for n in entries_with_text}
    check(len(texts) == len(entries_with_text), "Duplicate native text control")
    graph, _, _ = surface_data(raw)
    return inspect_text(graph["components"], texts), identity


def build(batch):
    matched, screen_counts = screen(batch)
    frame_index = frames.load_frame_index(batch)
    published = json.loads(entries.verified(previous.TABLE, ENTRY_SHA))["cohorts"]
    computed, units, checkpoints = {}, set(), Counter()
    cohorts = {}
    for key, tasks, phase, grid, prior, scenarios in previous.checked_cohorts(batch):
        check(prior == published[key], "Earlier union changed")
        states = dict(scenarios["direct"])
        added = Counter()
        overlap = 0
        for task in sorted(set(matched) & tasks):
            record = matched[task]
            for arm in entries.ARMS:
                seat = (task, arm, phase)
                if seat not in computed:
                    o = grid[seat]
                    check(
                        (
                            o["provenance"]["packaged_request_sha256"],
                            o["provenance"]["raw_request_sha256"],
                            o["provenance"]["registry_sha256"],
                        )
                        == tuple(
                            record["case"][v]
                            for v in (
                                "request_sha256",
                                "original_sha256",
                                "registry_sha256",
                            )
                        ),
                        "Observation linked to another input",
                    )
                    verdict, identity = (
                        observe(batch, o, frame_index)
                        if record["only_days"]
                        else ("unconfirmed", None)
                    )
                    computed[seat] = verdict
                    checkpoints[verdict] += 1
                    if identity is not None:
                        units.add((task, arm, *identity, verdict))
                if computed[seat] == "unconfirmed":
                    continue
                if states[seat] == "fail":
                    overlap += 1
                else:
                    check(
                        states[seat] == "unknown",
                        "A newly identified omission contradicts a passed seat",
                    )
                    states[seat] = "fail"
                    added[arm] += 1
        cohorts[key] = {
            "additional_by_arm": {a: added[a] for a in entries.ARMS},
            "already_failed": overlap,
            "explicit_requests": len(set(matched) & tasks),
            "direct_with_first_frame_omission": previous.summarize(
                states, tasks, phase
            ),
        }
    return {
        "schema": "formal-subday-countdown-v1",
        "scope": "Post-hoc omission of requested numeric sub-day countdown on the captured first frame. Labels naming a countdown do not display its value. Day-value accuracy, later refresh and action behavior are outside this check.",
        "screen": "All 219 frozen original requests, with the registered original-query/fallback precedence. Exact Chinese substrings "
        + ", ".join(TERMS)
        + " trigger review. Only an explicit affirmative instruction to display the hours/minutes/seconds countdown qualifies. Other phrasings are outside the search.",
        "prior_direct_table_sha256": ENTRY_SHA,
        "frozen_inputs_sha256": entries.MANIFEST,
        "original_request_index_sha256": entries.REQUEST_INDEX_SHA,
        "native_text_audit_sha256": PINS["control_text"],
        "request_screen": screen_counts,
        "day_only_candidate_registries": sum(r["only_days"] for r in matched.values()),
        "capture_units_by_verdict": dict(Counter(u[-1] for u in units)),
        "seat_checkpoints_by_verdict": dict(checkpoints),
        "cohorts": cohorts,
    }


def verify_public(table):
    """Recompute the consequences of one previously unresolved paired task."""
    earlier = json.loads(entries.verified(previous.TABLE, ENTRY_SHA))["cohorts"]
    check(
        table["prior_direct_table_sha256"] == ENTRY_SHA
        and table["cohorts"].keys() == earlier.keys()
        and table["request_screen"] == {"explicit": 1, "outside": 218}
        and table["day_only_candidate_registries"] == 1,
        "Unexpected frozen input scope",
    )
    capture = table["capture_units_by_verdict"]
    stage = table["seat_checkpoints_by_verdict"]
    check(
        capture == {"no_time_value": 8, "time_label_only": 1}
        and stage == {"no_time_value": 10, "time_label_only": 2},
        "Distinct captures and projected checkpoints differ",
    )
    for key, row in table["cohorts"].items():
        prev = earlier[key]["direct"]
        check(
            row["explicit_requests"] == 1
            and row["already_failed"] == 0
            and row["additional_by_arm"] == dict.fromkeys(entries.ARMS, 1),
            "Missing six-way same-task observation",
        )
        updated = row["direct_with_first_frame_omission"]
        for arm, old in prev["arms"].items():
            check(
                updated["arms"][arm]
                == {**old, "unknown": old["unknown"] - 1, "fail": old["fail"] + 1},
                "Arm margins do not reconcile",
            )
        check(
            updated["total"]
            == {
                s: sum(r[s] for r in updated["arms"].values())
                for s in previous.prior.STATES
            },
            "Total differs from margins",
        )
        check(
            updated["paired_bounds"]
            == {
                pair: [lo + 1, hi - 1]
                for pair, (lo, hi) in prev["paired_bounds"].items()
            },
            "Joint unknown/unknown to fail/fail does not reconcile",
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--formal-root",
        type=Path,
        help="Verify the original inputs and device artifacts",
    )
    cli.add_argument("--output", type=Path, help="Create a new anonymized table")
    args = cli.parse_args()
    if args.output and args.formal_root is None:
        cli.error("A new table requires the frozen formal inputs.")
    table = (
        build(args.formal_root) if args.formal_root else json.loads(TABLE.read_bytes())
    )
    verify_public(table)
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(
                json.dumps(table, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
            )
    else:
        check(
            table == json.loads(TABLE.read_bytes()), "Published countdown tally differs"
        )
    print(json.dumps(table["seat_checkpoints_by_verdict"], sort_keys=True))


if __name__ == "__main__":
    main()
