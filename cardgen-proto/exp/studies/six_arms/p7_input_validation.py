"""Check sealed P7 original ballots and adjudications before issuing business forms.

Run as a custodian with the frozen business.py, the signed lock and its SHA-256.
Optional --prepare NEW_PRIVATE_DIRECTORY issues forms after successful checks.
Before signing a lock, use compare --help to compare both received originals.
Only aggregate counts are printed. The coordinator retains the private comparison.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import runpy
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

# The original dataset tool is also directly executable from its own directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dataset"))
from human_review import checked_p7_answer, checked_submission

COLLECTOR_SHA = "d700908c8239cc8e860121f92b1d8cc6b3e6af51e3246c2aafa1a425186277e6"
FORM_SHA = "31d630ef090349c4ebf19ec7e0d9219b3db0a9c1ba5e83dc1e949ce74f2efda0"
FORMAL_COUNTS = {"P7-all-A": 219, "P7-double-B": 20}


def _preflight(collector, lock_path, lock_sha):
    # The frozen collector verifies roles, times, questionnaire versions, source
    # hashes and the exact set of disagreements. Retain its independent checks.
    cases, _ = collector["load_lock"](lock_path, lock_sha)
    read_verified = collector["verified"]
    parse = collector["parse"]
    lock = parse(read_verified(lock_path, lock_sha))
    original_count = 0
    for role in collector["ROLES"]:
        ref = lock["returns"][role]
        ballot = parse(read_verified(lock_path.parent / ref["file"], ref["sha256"]))
        _, validated = checked_submission(collector["P7"], role, ballot)
        original_count += len(validated)
    for task, resolution in lock["disagreements"].items():
        checked_p7_answer(resolution["decision"], cases[task])
    return {
        "tasks": len(cases),
        "original_selections": original_count,
        "adjudications": len(lock["disagreements"]),
    }


def _load_collector(collector_path):
    if hashlib.sha256(collector_path.read_bytes()).hexdigest() != COLLECTOR_SHA:
        raise ValueError("Frozen business collector digest mismatch")
    return runpy.run_path(str(collector_path))


def validate(collector_path, lock_path, lock_sha, *, prepare=None):
    collector = _load_collector(collector_path)
    result = _preflight(collector, lock_path, lock_sha)
    if prepare is not None:
        collector["verified"](collector_path.with_name("form.html"), FORM_SHA)
        collector["prepare"](lock_path, lock_sha, prepare)
    return result


def _original(collector, admin, role, path, digest):
    parse, verified = collector["parse"], collector["verified"]
    folder = collector["P7"]
    book = parse(verified(folder / role / "questions.json", collector["BOOKS"][role]))
    ballot = parse(verified(path, digest))
    mapping = admin["packets"][role]
    if (
        book["role"] != role
        or book["mode"] != "must"
        or book["version"] != mapping["version"]
        or "draft" in ballot
    ):
        raise ValueError("Expected the original formal P7 package and return")
    reviewer, answers = checked_submission(folder, role, ballot)
    if collector["instant"](ballot["submitted_at"]) > dt.datetime.now(dt.timezone.utc):
        raise ValueError("Formal P7 return is dated in the future")
    mapping = mapping["blind_to_task"]
    if (
        len(answers) != FORMAL_COUNTS[role]
        or len(answers) != len(mapping)
        or len(mapping) != len(book["cases"])
        or set(mapping) != set(ballot["answers"])
    ):
        raise ValueError("Incomplete or duplicated formal P7 task mapping")
    records = {}
    for question in book["cases"]:
        blind = question["id"]
        task = mapping[blind]
        answer = ballot["answers"][blind]
        normalized = checked_p7_answer(answer, question)
        if normalized != collector["checked_answer"](answer, question):
            raise ValueError("Original P7 validators disagree")
        records[task] = (question, answer, normalized)
    return reviewer, records


def compare(collector_path, ballot_paths, pins, target):
    """Compare received originals by frozen task ID before any adjudication."""
    collector = _load_collector(collector_path)
    roles = tuple(FORMAL_COUNTS)
    if (
        tuple(collector["ROLES"]) != roles
        or ballot_paths.keys() != FORMAL_COUNTS.keys()
        or pins.keys() != FORMAL_COUNTS.keys()
    ):
        raise ValueError("Expected both formal P7 original returns and digests")
    if not all(p.is_file() for p in ballot_paths.values()):
        raise FileNotFoundError("Both formally received P7 originals are required")
    root = collector["BASE"].resolve()
    private = root / "review" / "数据管理员"
    if (
        private.resolve() != private
        or target.parent.resolve() != private
        or target.name in {"", ".", ".."}
    ):
        raise ValueError(
            "Use a new directory directly inside the formal coordinator folder"
        )
    target = private / target.name
    if target.exists() or target.is_symlink():
        raise FileExistsError("The private comparison directory already exists")
    admin = collector["parse"](
        collector["verified"](collector["P7"] / "admin.json", collector["ADMIN_SHA"])
    )
    first_role, second_role = roles
    person_a, a = _original(
        collector, admin, first_role, ballot_paths[first_role], pins[first_role]
    )
    person_b, b = _original(
        collector, admin, second_role, ballot_paths[second_role], pins[second_role]
    )
    if person_a == person_b or not b.keys() <= a.keys():
        raise ValueError(
            "Two independent reviewers and the registered overlap are required"
        )
    disagreements, notes_only = {}, {}
    insufficient = 0
    for task in sorted(b):
        qa, original_a, norm_a = a[task]
        qb, original_b, norm_b = b[task]
        if qa["request"] != qb["request"] or qa["choices"] != qb["choices"]:
            raise ValueError("Formal P7 overlapping questions differ")
        fields = [
            key for key in ("state", "must", "literal") if norm_a[key] != norm_b[key]
        ]
        notes_differ = original_a["note"] != original_b["note"]
        insufficient += "证据不足" in (norm_a["state"], norm_b["state"])
        if fields or notes_differ:
            rows = disagreements if fields else notes_only
            rows[task] = {
                "differing_selection_fields": fields,
                "notes_differ": notes_differ,
                first_role: {"blind_id": qa["id"], "answer": original_a},
                second_role: {"blind_id": qb["id"], "answer": original_b},
            }
    counts = {
        "full_return": len(a),
        "double_return": len(b),
        "overlap": len(b),
        "selection_disagreements": len(disagreements),
        "note_only_differences": len(notes_only),
        "overlap_with_insufficient_evidence": insufficient,
    }
    result = {
        "schema": "formal-p7-prelock-comparison-v1",
        "sources_sha256": {
            "collector": COLLECTOR_SHA,
            "admin": collector["ADMIN_SHA"],
            "questionnaires": collector["BOOKS"],
            "original_returns": pins,
        },
        "counts": counts,
        "selection_disagreements": disagreements,
        "note_only_differences": notes_only,
    }
    # Validate and stage everything before claiming the directory. Linking the
    # completed file cannot overwrite an existing coordinator artifact.
    with TemporaryDirectory(dir=private) as temp:
        staged = Path(temp) / "comparison.private.json"
        staged.write_bytes(
            (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
        )
        target.mkdir(mode=0o700)
        try:
            os.link(staged, target / staged.name)
        except OSError:
            target.rmdir()
            raise
    return counts


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["compare"]:
        cli = argparse.ArgumentParser(
            description="Compare both original P7 returns before custody adjudication"
        )
        cli.add_argument("collector", type=Path)
        for role in ("a", "b"):
            cli.add_argument(role, type=Path)
            cli.add_argument(role + "_sha256")
        cli.add_argument("private_directory", type=Path)
        args = cli.parse_args(argv[1:])
        result = compare(
            args.collector,
            {"P7-all-A": args.a, "P7-double-B": args.b},
            {"P7-all-A": args.a_sha256, "P7-double-B": args.b_sha256},
            args.private_directory,
        )
        print(json.dumps(result))
        return
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("collector", type=Path)
    cli.add_argument("lock", type=Path)
    cli.add_argument("lock_sha256")
    cli.add_argument("--prepare", type=Path, metavar="NEW_PRIVATE_DIRECTORY")
    args = cli.parse_args(argv)
    print(
        json.dumps(
            validate(args.collector, args.lock, args.lock_sha256, prepare=args.prepare)
        )
    )


if __name__ == "__main__":
    main()
