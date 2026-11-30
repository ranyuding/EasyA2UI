"""Offline development coverage: consult the archived L6 tree only after the original common menu is empty."""

import argparse
import json
from collections import Counter
from pathlib import Path

from six_arms import dev10_packing_supplement as pilot
from six_arms import dev10_visible_text as glyphs
from six_arms.fixed_content_repeats import check
from six_arms.packing_projection import dev8_capacity_bounds as fonts
from six_arms.packing_projection import dev8_native_frames as frames

TABLES = Path(__file__).resolve().parents[5] / "paper/out/tables"
TABLE = TABLES / "dev_menu_empty_l6_coverage.json"
TEN_GATES = "b802d1e44779676ba1c710e0e9b3a002736a084a36fc20eda676449547592006"
EIGHT_SELECT = "8afa0d310badf7ab54f698355cd0682d53ca8e41d192478794bf5f449f4fa098"


def read(path, sha=None):
    return json.loads(glyphs.verified(path, sha) if sha else path.read_bytes())


def histogram(rows):
    counts = Counter(tuple(r) for r in rows)
    return [
        {
            "size": s,
            "original_candidates": c,
            "common_passes": p,
            "menu_readable": m,
            "original_l6_pass": l,
            "fallback_readable": f,
            "tasks": n,
        }
        for (s, c, p, m, l, f), n in sorted(counts.items())
    ]


def summarize(bins):
    out = Counter()
    for b in bins:
        n, c, p = (b[k] for k in ("tasks", "original_candidates", "common_passes"))
        readable, l6, extra = (
            b[k] for k in ("menu_readable", "original_l6_pass", "fallback_readable")
        )
        check(
            b["size"] in ("2x2", "2x4")
            and all(type(v) is int for v in (n, c, p))
            and n > 0
            and 0 <= p <= c
            and type(l6) is bool,
            "Invalid case bin",
        )
        check(
            (type(readable) is bool) if p else readable is None,
            "Missing or spurious original frame reading",
        )
        check(
            (type(extra) is bool) if not p and l6 else extra is None,
            "Missing or spurious fallback frame reading",
        )
        out["assigned"] += n
        out["original_admitted_trees"] += n * c
        out["original_menu_pass"] += n * bool(p)
        out["original_menu_readable"] += n * (readable is True)
        out["original_menu_empty"] += n * (p == 0)
        out["empty_no_admitted_tree"] += n * (c == 0)
        out["empty_all_admitted_failed"] += n * (c > 0 and p == 0)
        out["original_l6_pass_regardless_of_menu"] += n * l6
        out["additional_l6_after_empty"] += n * (not p and l6)
        out["additional_after_zero_admitted"] += n * (not c and l6)
        out["additional_l6_frames_readable"] += n * (extra is True)
        out["combined_technical_pass"] += n * bool(p or l6)
        out["combined_readable"] += n * (readable is True or extra is True)
    return dict(out)


def emitted_fonts(stage, tree, native, content):
    """Check each actual fallback leaf against the common renderer's original standard-font policy."""
    entries, actions = stage._index(content)
    stage._check_tree(tree, entries, actions)
    nodes = {
        x["id"]: x
        for x in json.loads(native.splitlines()[1])["updateComponents"]["components"]
    }
    fonts_used = []

    def visit(node, key):
        if "ref" not in node:
            for i, child in enumerate(node["children"]):
                visit(child, f"{key}_{i}")
            return
        size, weight = stage._font_style(node, entries, False)
        actual = nodes[key]
        check(
            actual["component"] == ("Button" if node["kind"] == "button" else "Text")
            and (actual["styles"]["fontSize"], actual["styles"]["fontWeight"])
            == (size, weight),
            "Fallback changed the typography of a required leaf",
        )
        fonts_used.append(size)

    visit(tree["root"], "root")
    return sorted(fonts_used)


def original_ten(vault, stage):
    root = vault / "layout_4arm_dev10_20261130"
    audit = glyphs.build(root)
    check(
        audit == read(TABLES / "dev10_visible_text.json"),
        "Original transcriptions no longer reproduce",
    )
    l6_frames = audit["by_renderer_and_arm"]["common/L6"]["all"]
    check(
        l6_frames["all_emitted_text_observed"] == l6_frames["with_verified_frame"],
        "Individual L6 readings required",
    )
    gates = read(
        vault
        / "dev10_original_independent_gates_20261130/replay_v3/candidate_gates.private.json",
        TEN_GATES,
    )
    qa = read(
        root / "qa/four_arm_verified.private.json",
        glyphs.PINS["qa/four_arm_verified.private.json"],
    )
    registered = {r["task_id"]: r for r in qa["verified"]}
    packet = root / "original_menu_common_first_frames_20261130"
    pins = audit["additional_original_menu_common_only"]["source_sha256"]
    captures = read(packet / "completed.private.json", pins["completed.private.json"])[
        "rows"
    ]
    readings = {
        r["screen_sha256"]: r
        for r in read(packet / "observed.private.json", pins["observed.private.json"])[
            "cards"
        ]
    }
    visible = {
        r["task"]: glyphs.complete_reading(
            r["audit"]["reported_controls"],
            readings[r["screen_sha256"]]["assistant_read_from_pixels"],
        )
        for r in captures
    }
    rows, strict_rows, rescued_sizes = [], [], []
    check(
        len(gates) == len(registered) == 10
        and {r["task"] for r in gates} == registered.keys(),
        "Original roster changed",
    )
    for g in gates:
        t = g["task"]
        verified = registered[t]
        arm = verified["arms"]["L6"]
        folder = root / "outputs" / t / "L6"
        result = read(folder / "result.json", arm["file_sha256"]["result.json"])
        strict = g["strict_upstream"]
        source = root / "planning/cases" / t
        if not strict:
            source /= "incomplete_owner_replay_only"
        check(
            result["task"] == t
            and result["arm"] == "L6"
            and strict == result["strict_upstream"] == verified["strict"]
            and all(result[k] == g[k] for k in ("content_sha256", "source_sha256")),
            "Shared plan differs",
        )
        content = read(source / "content.json", result["content_sha256"])
        glyphs.verified(source / "selected_source.json", result["source_sha256"])
        trees = g["candidate_checks"]
        eligible = {name for name, test in trees.items() if test["fit"]["pass"]}
        selector = g["common_only_selector"]
        check(
            eligible == set(selector["eligible_common"])
            and bool(eligible) == (t in visible)
            and (not eligible or selector["choice"] in eligible),
            "Original menu selection differs",
        )
        passed = arm["pass"]
        check(passed == (result["status"] == "pass"), "Original L6 outcome differs")
        if not eligible and passed:
            native = glyphs.verified(folder / "native.jsonl", result["native_sha256"])
            check(
                arm["file_sha256"]["native.jsonl"] == result["native_sha256"],
                "Fallback artifact differs",
            )
            tree = read(folder / "structure.json", arm["file_sha256"]["structure.json"])
            rescued_sizes.append(emitted_fonts(stage, tree, native, content))
        row = (
            content["size"],
            len(trees),
            len(eligible),
            visible.get(t),
            passed,
            True if not eligible and passed else None,
        )
        rows.append(row)
        if strict:
            strict_rows.append(row)
    check(
        sum(r[4] for r in rows) == l6_frames["with_verified_frame"],
        "L6 readings do not cover every passing original tree",
    )
    return {
        "all": histogram(rows),
        "complete_ownership": histogram(strict_rows),
    }, rescued_sizes


def transfer_eight(vault):
    root = vault / "dev8_common_geometry_20261130"
    original = read(root / "registration-v2.private.json", fonts.REGISTRATION)
    selectors = read(root / "selector_replay.private.json", EIGHT_SELECT)
    by_task = {r["task"]: r["arms"]["L5c"] for r in selectors}
    published = read(TABLES / "dev8_native_frames.json")
    photo = frames.selected_replay(vault)
    check(
        photo == published["common_selected_replay"]
        and frames.batch_summary(vault, "common") == published["common"]
        and photo["passing_seats_by_arm"]["L5c"]
        == photo["all_frozen_text_visible"]
        == 1,
        "Selected-menu first-frame evidence differs",
    )
    rows = []
    check(
        len(original["cases"]) == len(by_task) == 8
        and len({r["family_id"] for r in original["cases"]}) == 8,
        "Development groups changed",
    )
    for case in original["cases"]:
        t = case["task_id"]
        source = vault / "dev_generalization_7p0_20261130/cases" / t / "shared"
        glyphs.verified(source / "content.json", case["content_sha256"])
        glyphs.verified(source / "selected_source.json", case["selected_source_sha256"])
        folder = root / "cases" / t
        layout, l6 = (read(folder / arm / "result.json") for arm in ("DEFAULT14", "L6"))
        for stage in (layout, l6):
            check(
                all(
                    stage[k] == case[k]
                    for k in (
                        "task_id",
                        "size",
                        "content_sha256",
                        "selected_source_sha256",
                    )
                ),
                "Transferred inputs differ",
            )
        glyphs.verified(folder / "L6/structure.json", l6["structure_sha256"])
        if l6["passed"]:
            glyphs.verified(folder / "L6/native.jsonl", l6["native_sha256"])
        trials = layout["trials"]
        for trial in trials:
            d = folder / "DEFAULT14" / trial["id"]
            glyphs.verified(d / "structure.json", trial["structure_sha256"])
            if trial["passed"]:
                glyphs.verified(d / "native.jsonl", trial["native_sha256"])
        feasible = {r["id"]: r["native_sha256"] for r in trials if r["passed"]}
        selected = by_task[t]
        check(
            bool(feasible) == layout["passed"] == selected["passed"]
            and len(feasible) == selected["offered"]
            and (
                not feasible
                or feasible[selected["choice"]] == selected["native_sha256"]
            ),
            "Transferred menu or artifact differs",
        )
        check(
            feasible or not l6["passed"],
            "A new transferred fallback needs its own checked first-frame reading",
        )
        rows.append(
            (
                case["size"],
                len(trials),
                len(feasible),
                True if feasible else None,
                l6["passed"],
                None,
            )
        )
    observed = read(TABLES / "dev8_common_geometry_observations.json")["rows"]
    check(
        Counter((r[0], r[1], r[2], r[4]) for r in rows)
        == Counter(
            (
                r["size"],
                len(r["default_menu"]),
                r["default_menu"].count("passed"),
                r["L6"]["passed"],
            )
            for r in observed
        ),
        "Public and private per-case common-gate outcomes differ",
    )
    return {"all": histogram(rows)}


def build(vault, stage_path):
    reg = read(
        vault / "dev8_common_geometry_20261130/registration-v2.private.json",
        fonts.REGISTRATION,
    )
    glyphs.verified(stage_path, reg["source_pins"]["program_stages"])
    pilot.source_files(stage_path.parents[1], pilot.STAGED_FILES, pilot.STAGED_SHA)
    glyphs.verified(
        vault / "layout_4arm_dev10_20261130/runtime/pilot.py",
        reg["source_pins"]["pilot"],
    )
    qa = read(
        vault / "layout_4arm_dev10_20261130/qa/four_arm_verified.private.json",
        glyphs.PINS["qa/four_arm_verified.private.json"],
    )
    check(
        qa["runtime_source_sha"]["pilot.py"] == reg["source_pins"]["pilot"]
        and len(reg["menu"]) == 14,
        "The two cohorts do not use the same frozen common gate and catalog",
    )
    ten, rescued_sizes = original_ten(vault, fonts.load_stage(stage_path))
    bins = {"original_development_ten": ten, "transfer_eight": transfer_eight(vault)}
    return {
        "scope": "Post-hoc development coverage diagnostic. The original 14-shape catalog retains its size and semantic admission, its default tree and the common standard-font gate. A case uses its archived menu choice whenever any original tree passes. Only an empty feasible menu permits the separate frozen L6 tree. New services, renders and independent preference votes: zero.",
        "readability": "Original ten: every emitted device text control matched the existing assistant transcription, modulo approved normalizations, for a readable frame. Transfer eight: the existing selected frame was checked against frozen wording. Results are per cohort; neither rule certifies preference, actions or dynamic behavior. Null means the branch was not used or did not emit.",
        "typography": "Common standard-role font check for both branches. An empty menu has no passing artifact for a literal same-pixels font comparison. The added artifact's declared leaf fonts are checked against its frozen role list.",
        "rescued_original_ten_leaf_sizes_fp": rescued_sizes,
        "evidence_sha256": {
            "ten_candidate_checks": TEN_GATES,
            "ten_qa": glyphs.PINS["qa/four_arm_verified.private.json"],
            "eight_registration": fonts.REGISTRATION,
            "eight_selector": EIGHT_SELECT,
            "common_pilot": reg["source_pins"]["pilot"],
            "common_program": reg["source_pins"]["program_stages"],
        },
        "bins": bins,
        "summary": {
            group: {s: summarize(items) for s, items in strata.items()}
            for group, strata in bins.items()
        },
    }


def verify(table):
    bins = table["bins"]
    expected = {
        "original_development_ten": {"all": 10, "complete_ownership": 7},
        "transfer_eight": {"all": 8},
    }
    check(
        bins.keys() == expected.keys() and table["summary"].keys() == bins.keys(),
        "Missing cohort",
    )
    for group, strata in bins.items():
        check(
            strata.keys() == expected[group].keys() == table["summary"][group].keys(),
            "Missing stratum",
        )
        for s, items in strata.items():
            counts = summarize(items)
            check(
                counts["assigned"] == expected[group][s]
                and counts == table["summary"][group][s],
                "Anonymous bins do not reproduce",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path)
    parser.add_argument(
        "--stage", type=Path, help="Archived harness_v2/program_stages.py"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    check(
        bool(args.vault) == bool(args.stage) and (not args.output or args.vault),
        "Supply both private sources for a frozen rebuild",
    )
    table = build(args.vault, args.stage) if args.vault else read(TABLE)
    verify(table)
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as handle:
            handle.write(
                json.dumps(table, sort_keys=True, indent=2, allow_nan=False) + "\n"
            )
    elif args.vault:
        check(table == read(TABLE), "Published table differs from frozen artifacts")
    print(
        "Verified original-menu and off-menu L6 coverage on both development cohorts."
    )


if __name__ == "__main__":
    main()
