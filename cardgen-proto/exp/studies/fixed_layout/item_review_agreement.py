"""Verify paired item agreement and preference sensitivity on the fixed-content study."""

import argparse
import json
from collections import Counter
from itertools import product, repeat
from pathlib import Path

if __package__:
    from . import preference_calibration as preference
    from . import ratings
else:
    import preference_calibration as preference
    import ratings

TABLES = Path(__file__).resolve().parents[4] / "paper/out/tables"
STUDY = "fixed_layout_structure_geometry_report219_20261125"
PINS = {
    "book": "ae49cb6c941716455852e69f4baef45b7176940df43c4fb57415a81cdb6a6ef4",
    "r1": "396316e0338cfed53ad8ad12ff15e5af5384786054cf0b49ca4a89822c4b463c",
    "r2": "1e9fa8e97f010b28e6a515b6e1b2d50a0c53a7a642038721ce69ed6ff16d4bed",
    "independence": "138c774e100919e518721896f4a65974c2a55a3f64d7c4d2dbfa370877ea813c",
    "native_index": "c407fe16ced1cfccfc4dd7f6695b0889179af1ce2a7ebc745a8c708659a71db7",
    "preference": "8d46caba0aefe3cef204fbb446d21953953383e2f6148286bb1275f9834a5a71",
}
BINARY = ("pass", "fail")


def pinned_json(path, key):
    obj, digest = ratings.read(path)
    ratings.require(digest == PINS[key], f"Changed evidence: {key}")
    return obj


def preference_bounds():
    prior = pinned_json(TABLES / "layout_preference_calibration.json", "preference")
    observed = preference.verify(prior)["fixed_content/r1/geometry_advantage"]
    sheet = prior["cohorts"]["fixed_content"]["readers"]["r1"]
    bins = sheet["metrics"]["geometry_advantage"]["bins"]
    # The three eligible blanks were documented on geometry ties in the original report.
    blanks = sheet["eligible_without_rank"]["blank"]
    zero, *other = bins
    ratings.require(
        zero[0] == 0 and blanks == 3, "Unexpected missing preference pattern"
    )
    values = [
        preference.coefficient(
            [(0, *(n + a for n, a in zip(zero[1:], additions))), *other]
        )["spearman"]
        for additions in product(range(blanks + 1), repeat=3)
        if sum(additions) == blanks
    ]
    return {
        "eligible": sheet["eligible"],
        "observed": observed,
        "blank_geometry_ties": blanks,
        "eligible_blank_assignments_range": [min(values), max(values)],
    }


def image_inventory(vault):
    index = pinned_json(
        vault / f"{STUDY}_native/index_with_additional.json", "native_index"
    )
    pictured = {}
    for row in index["rows"]:
        if row["capture_status"] != "captured_first_frame":
            continue
        key = row["task_id"], row["arm"]
        image = ratings.digest(Path(row["card_png"]).read_bytes())
        card = ratings.digest(Path(row["artifact_path"]).read_bytes())
        ratings.require(
            key not in pictured
            and (image, card) == (row["screenshot_sha256"], row["artifact_sha256"]),
            "Native screenshot or artifact differs from the registered seat",
        )
        pictured[key] = image, card
    ratings.require(len(pictured) == 238, "Changed fixed-content screenshot cohort")
    return pictured


def pictured_votes(root, book, export, pictured):
    packet, decoded = ratings.decode(export, book["packets"], schema=book["schema"])
    record = book["packets"][packet]
    ratings.require(
        ratings.digest((root / "评审" / record["file"]).read_bytes())
        == record["sha256"],
        "Review packet differs from the blind book",
    )
    found = {}
    for task, row in decoded.items():
        item = record["items"][row["code"]]
        for arm, result in row["arms"].items():
            label = result["shown_as"]
            image, artifact = item["images"][label], item["artifacts"][label]
            key = task, arm
            if key in pictured:
                ratings.require(
                    pictured[key] == (image, artifact),
                    "Review seat does not show the original artifact",
                )
                found[key] = result["scores"]
            else:
                ratings.require(
                    image is None, "Unexpected additional image in review packet"
                )
    ratings.require(found.keys() == pictured.keys(), "Incomplete paired image review")
    return found


def from_custody(vault):
    root = vault / f"{STUDY}_blind"
    book = pinned_json(root / "管理/book.json", "book")
    coordination = root / "回收核对_20261126/协调人"
    r1 = pinned_json(root / "正式双人回收_20261127/甲卷独立原始导出.json", "r1")
    r2 = pinned_json(coordination / "乙卷原始导出.json", "r2")
    declaration = pinned_json(coordination / "乙卷本人独立声明.json", "independence")
    ratings.require(
        r1["packet_id"] != r2["packet_id"]
        and declaration["independent_completion_self_attested"] is True
        and declaration["original_export_sha256"] == PINS["r2"],
        "Missing paired review provenance",
    )
    pictured = image_inventory(vault)
    a, b = [pictured_votes(root, book, source, pictured) for source in (r1, r2)]
    result = {
        "pictured_seats": len(pictured),
        "criteria": {},
        "preference": preference_bounds(),
        "source_sha256": PINS,
    }
    for item in ratings.DIMENSIONS:
        pairs = [(a[key][item], b[key][item]) for key in pictured]
        result["criteria"][item] = {
            **ratings.agreement(pairs, "r1", "r2"),
            "response_counts": {
                "r1": dict(Counter(x or "blank" for x, _ in pairs)),
                "r2": dict(Counter(y or "blank" for _, y in pairs)),
            },
        }
    return result


def verify(report):
    require = ratings.require
    require(
        report["pictured_seats"] == 238 and report["source_sha256"] == PINS,
        "Unexpected archive or cohort",
    )
    require(set(report["criteria"]) == set(ratings.DIMENSIONS), "Missing review items")
    for row in report["criteria"].values():
        matrix = row["binary_confusion"]
        votes = row["response_counts"]
        require(
            set(matrix) == set(BINARY)
            and all(set(v) == set(BINARY) for v in matrix.values()),
            "Invalid binary matrix",
        )
        require(
            all(type(n) is int and n >= 0 for v in matrix.values() for n in v.values()),
            "Invalid binary count",
        )
        require(
            set(votes) == {"r1", "r2"}
            and all(
                set(v) <= {"pass", "fail", "blank", "not_applicable", "unknown"}
                and all(type(n) is int and n >= 0 for n in v.values())
                and sum(v.values()) == report["pictured_seats"]
                for v in votes.values()
            ),
            "Invalid item vote coverage",
        )
        for label in BINARY:
            require(
                sum(matrix[label].values()) <= votes["r1"].get(label, 0),
                "Invalid row margin",
            )
            require(
                sum(v[label] for v in matrix.values()) <= votes["r2"].get(label, 0),
                "Invalid column margin",
            )
        pairs = [
            pair
            for a, b in product(BINARY, repeat=2)
            for pair in repeat((a, b), matrix[a][b])
        ]
        pictured = report["pictured_seats"]
        binary_total = sum(v.get(state, 0) for v in votes.values() for state in BINARY)
        require(
            binary_total - pictured <= len(pairs) <= pictured,
            "Impossible joint vote count",
        )
        pairs.extend(repeat((None, None), report["pictured_seats"] - len(pairs)))
        computed = ratings.agreement(pairs, "r1", "r2")
        require(
            {k: row[k] for k in computed} == computed,
            "Agreement differs from count matrix",
        )
    require(
        report["preference"] == preference_bounds(), "Preference sensitivity differs"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--table", type=Path, default=TABLES / "item_review_agreement.json"
    )
    parser.add_argument("--custody", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write:
        repo = TABLES.parents[2]
        if (
            not args.custody
            or args.custody.resolve().is_relative_to(repo)
            or args.table.resolve().parent.parent != args.custody.resolve()
        ):
            parser.error("Write only to a separate subdirectory of the custody root")
        report = from_custody(args.custody)
        verify(report)
        with args.table.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    else:
        report = json.loads(args.table.read_bytes())
        verify(report)
        if args.custody:
            ratings.require(
                report == from_custody(args.custody), "Custody replay differs"
            )
    print("Verified six paired item matrices and the observed preference sensitivity.")
