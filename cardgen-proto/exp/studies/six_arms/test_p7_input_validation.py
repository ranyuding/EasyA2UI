"""Synthetic P7 original and adjudication examples. No participant files."""

import datetime as dt
import hashlib
import json
from pathlib import Path

import p7_input_validation as p7
import pytest
from p7_input_validation import _preflight, checked_p7_answer, validate


@pytest.fixture
def case():
    return {
        "request": {
            "originalQuery": "显示周一的温度",
            "userQuery": "温度低于 5°C 时提醒",
            "title": "出门提醒",
            "description": "早上八点出门",
            "candidateEventCandidates": ["打开相机"],
        },
        "choices": [["D1", "/demo/temperature"], ["A1", "查看预报"]],
    }


def decision(**fields):
    return {"state": "已判定", "must": [], "literal": [], "note": "", **fields}


def test_verbatim_selection_preserves_all_four_sources_and_original_answer(case):
    items = ["周一", "5°C", "早上八点", "出门提醒"]
    answer = decision(must=["D1", "A1"], literal=items.copy(), note="意见另存")
    canonical = checked_p7_answer(answer, case)
    assert canonical == {
        "state": "已判定",
        "must": ["A1", "D1"],
        "literal": sorted(items),
    }
    assert answer["must"] == ["D1", "A1"] and answer["literal"] == items


@pytest.mark.parametrize(
    "fragments",
    [
        ["显示明天的天气"],
        ["周一", "周一"],
        ["查看预报"],  # Candidate label only.
        ["打开相机"],  # Candidate metadata only.
        ["我认为要展示"],
        ["5℃"],  # Similar typography, different source characters.
        ["温度\n温度"],  # Last and first words from different request fields.
        [" "],
        [None],
        "周一",
    ],
)
def test_invalid_literal_cannot_enter_business_packet_or_resolution(case, fragments):
    with pytest.raises(ValueError):
        checked_p7_answer(decision(literal=fragments, note="我认为要展示"), case)


@pytest.mark.parametrize("state", ["无必显项", "证据不足"])
def test_empty_and_unknown_keep_distinct_states_and_require_a_reason(case, state):
    assert checked_p7_answer(decision(state=state, note="合成的独立判断"), case) == {
        "state": state,
        "must": [],
        "literal": [],
    }
    with pytest.raises(ValueError):
        checked_p7_answer(decision(state=state), case)
    with pytest.raises(ValueError):
        checked_p7_answer(decision(state=state, must=["D1"], note="理由"), case)


@pytest.mark.parametrize("selected", [["X"], ["D1", "D1"], [None], []])
def test_candidate_selection_must_be_frozen_unique_and_consistent(case, selected):
    with pytest.raises(ValueError):
        checked_p7_answer(decision(must=selected), case)


def test_candidate_only_answer_is_valid_when_request_has_no_literal(case):
    assert checked_p7_answer(decision(must=["A1"]), case)["literal"] == []
    case["choices"].append(["A1", "另一候选"])
    with pytest.raises(ValueError, match="candidate"):
        checked_p7_answer(decision(must=["A1"]), case)


def save(path, value):
    raw = json.dumps(value, ensure_ascii=False).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("bad_source", [None, "original", "adjudication"])
def test_preflight_validates_both_originals_and_the_resolution(
    tmp_path, case, bad_source
):
    role_a, role_b = "P7-all-A", "P7-double-B"
    admin = {"package_file_sha256": {}, "packets": {}}
    returns = {}
    for role in (role_a, role_b):
        question = {"id": "q", **case}
        filename = role + "/questions.json"
        admin["package_file_sha256"][filename] = save(
            tmp_path / filename, {"cases": [question], "mode": "must"}
        )
        admin["packets"][role] = {"version": "v1", "blind_to_task": {"q": "task"}}
        literal = "查看预报" if role == role_b and bad_source == "original" else "周一"
        answer = (
            decision(must=["A1"]) if role == role_a else decision(literal=[literal])
        )
        name = role + ".json"
        returns[role] = {
            "file": name,
            "sha256": save(
                tmp_path / name,
                {
                    "role": role,
                    "version": "v1",
                    "reviewer": role,
                    "independent": True,
                    "submitted_at": "2020-01-01T00:00:00Z",
                    "answers": {"q": answer},
                },
            ),
        }
    save(tmp_path / "admin.json", admin)
    resolved = decision(
        literal=["周一", "周一"] if bad_source == "adjudication" else ["周一"]
    )
    lock_path = tmp_path / "lock.json"
    lock_sha = save(
        lock_path,
        {"returns": returns, "disagreements": {"task": {"decision": resolved}}},
    )

    def verified(path, sha):
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == sha
        return data

    collector = {
        "load_lock": lambda *_: ({"task": case}, {}),
        "parse": json.loads,
        "verified": verified,
        "ROLES": (role_a, role_b),
        "P7": tmp_path,
    }
    if bad_source:
        with pytest.raises(ValueError):
            _preflight(collector, lock_path, lock_sha)
    else:
        assert _preflight(collector, lock_path, lock_sha) == {
            "tasks": 1,
            "original_selections": 2,
            "adjudications": 1,
        }


def test_unrecognized_collector_is_never_loaded(tmp_path):
    path = tmp_path / "unexpected.py"
    path.write_text('raise RuntimeError("loaded")', encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        validate(path, tmp_path / "absent-lock", "0" * 64)


@pytest.fixture
def formal_returns(tmp_path, monkeypatch, case):
    # Use the exact formal sizes, distinct blind IDs/order and a wholly synthetic vault.
    root = tmp_path / "vault"
    folder = root / "review" / "P7正式" / "formal"
    owner = root / "review" / "数据管理员"
    owner.mkdir(parents=True)
    books, paths, pins = {}, {}, {}
    ballots = {}
    admin = {"packets": {}, "package_file_sha256": {}}
    for i, (role, count) in enumerate(p7.FORMAL_COUNTS.items()):
        version = "synthetic-" + role
        cases, mapping, answers = [], {}, {}
        for n in reversed(range(count)) if i else range(count):
            blind = f"blind{i}-{n}"
            mapping[blind] = f"task{n}"
            cases.append({"id": blind, **case})
            answer = decision(must=["D1", "A1"])
            if i and n == 0:
                answer["must"].reverse()
            elif i and n == 1:
                answer["note"] = "独立备注"
            elif n == 2:
                answer = decision(state="证据不足", note="看不清")
                if i:
                    answer = decision(state="无必显项", note="没有必显")
            elif n == 3:
                answer = decision(literal=["周一" if i else "出门提醒"])
            elif n == 4:
                answer = decision(state="证据不足", note="共同理由")
            answers[blind] = answer
        questions = role + "/questions.json"
        books[role] = save(
            folder / questions,
            {"role": role, "mode": "must", "version": version, "cases": cases},
        )
        admin["package_file_sha256"][questions] = books[role]
        admin["packets"][role] = {"blind_to_task": mapping, "version": version}
        ballots[role] = {
            "role": role,
            "version": version,
            "reviewer": "Rater-" + str(i),
            "independent": True,
            "submitted_at": "2020-01-01T00:00:00Z",
            "answers": answers,
        }
        paths[role] = tmp_path / "received" / (role + ".json")
        pins[role] = save(paths[role], ballots[role])

    def verified(path, expected):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("Digest mismatch")
        return raw

    collector = {
        "BASE": root,
        "P7": folder,
        "ROLES": tuple(p7.FORMAL_COUNTS),
        "BOOKS": books,
        "ADMIN_SHA": save(folder / "admin.json", admin),
        "verified": verified,
        "parse": json.loads,
        "instant": dt.datetime.fromisoformat,
        "checked_answer": lambda a, _: {
            "state": a["state"],
            "must": sorted(a["must"]),
            "literal": sorted(a["literal"]),
        },
    }
    monkeypatch.setattr(p7, "_load_collector", lambda _: collector)
    return collector, paths, pins, owner / "new", ballots


def test_prelock_private_differences_and_aggregate_cli(formal_returns, capsys):
    collector, paths, pins, target, _ = formal_returns
    role_a, role_b = collector["ROLES"]
    args = [
        "compare",
        "synthetic.py",
        str(paths[role_a]),
        pins[role_a],
        str(paths[role_b]),
        pins[role_b],
        str(target),
    ]
    p7.main(args)
    public = json.loads(capsys.readouterr().out)
    assert public == {
        "full_return": 219,
        "double_return": 20,
        "overlap": 20,
        "selection_disagreements": 2,
        "note_only_differences": 1,
        "overlap_with_insufficient_evidence": 2,
    }
    outputs = list(target.iterdir())
    assert outputs == [target / "comparison.private.json"]
    result = json.loads(outputs[0].read_bytes())
    assert result["counts"] == public
    assert result["sources_sha256"]["original_returns"] == pins
    assert result["sources_sha256"]["questionnaires"] == collector["BOOKS"]
    assert result["sources_sha256"]["admin"] == collector["ADMIN_SHA"]
    assert set(result["selection_disagreements"]) == {"task2", "task3"}
    row = result["selection_disagreements"]["task2"]
    assert row["differing_selection_fields"] == ["state"] and row["notes_differ"]
    assert row[role_a] == {
        "blind_id": "blind0-2",
        "answer": decision(state="证据不足", note="看不清"),
    }
    assert row[role_b] == {
        "blind_id": "blind1-2",
        "answer": decision(state="无必显项", note="没有必显"),
    }
    assert result["selection_disagreements"]["task3"]["differing_selection_fields"] == [
        "literal"
    ]
    assert set(result["note_only_differences"]) == {"task1"}
    assert "decision" not in row
    archived = outputs[0].read_bytes()
    with pytest.raises(FileExistsError):
        p7.main(args)
    assert outputs[0].read_bytes() == archived


@pytest.mark.parametrize(
    "issue",
    [
        "missing_return",
        "wrong_pin",
        "same_person",
        "bad_literal",
        "partial",
        "wrong_book_hash",
        "wrong_admin",
        "wrong_role",
        "future",
        "draft",
        "shared_directory",
    ],
)
def test_prelock_fails_closed_without_publishing(formal_returns, issue):
    collector, paths, pins, target, ballots = formal_returns
    a, b = collector["ROLES"]
    if issue == "missing_return":
        paths[b].unlink()
    elif issue == "wrong_pin":
        pins[b] = "0" * 64
    elif issue == "wrong_book_hash":
        collector["BOOKS"][b] = "0" * 64
    elif issue == "wrong_admin":
        collector["ADMIN_SHA"] = "0" * 64
    elif issue == "shared_directory":
        target = collector["P7"] / "new"
    else:
        if issue == "same_person":
            ballots[b]["reviewer"] = "  " + ballots[a]["reviewer"].upper()
        elif issue == "bad_literal":
            ballots[b]["answers"]["blind1-1"]["literal"] = ["标注者的意见"]
        elif issue == "partial":
            del ballots[b]["answers"]["blind1-1"]
        elif issue == "wrong_role":
            ballots[b]["role"] = a
        elif issue == "future":
            ballots[b]["submitted_at"] = "2999-12-31T00:00:00Z"
        elif issue == "draft":
            ballots[b]["draft"] = True
        pins[b] = save(paths[b], ballots[b])
    with pytest.raises((ValueError, FileNotFoundError)):
        p7.compare(Path("synthetic.py"), paths, pins, target)
    assert not target.exists()
