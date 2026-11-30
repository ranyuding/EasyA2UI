import copy
from pathlib import Path

import pytest


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import reviewed_delivery as review
    from six_arms.preregistered.endpoint import assess

    subject = {
        "task_id": "example",
        "arm": "L5",
        "checkpoint": "raw_first",
        "input_sha256": "a" * 64,
        "artifact_sha256": "b" * 64,
        "screenshot_sha256": "c" * 64,
    }
    row = {
        **subject,
        "execution": {"status": "native_captured", "evidence_ref": "capture"},
        "provenance": {"capture": {"screenshot_sha256": subject["screenshot_sha256"]}},
        "primary_evidence": {},
    }
    people = {
        "visual_1": "person-a",
        "visual_2": "person-b",
        "business_1": "person-c",
        "business_2": "person-d",
    }

    def vote(role, status, item="readable_text", **changes):
        return {
            **subject,
            "item": item,
            "status": status,
            "role": role,
            "reviewer": people[role],
            "note": "synthetic observation",
            "source_sha256": format(list(people).index(role) + 1, "064x"),
            **changes,
        }

    def score(votes, decisions=(), scopes=(), registry=None, initial=None):
        current = copy.deepcopy(row if initial is None else initial)
        key = tuple(current[k] for k in ("task_id", "arm", "checkpoint"))
        audit, pairs = review.reconciled_rows(
            {key: current},
            votes,
            people if registry is None else registry,
            decisions,
            scopes,
        )
        primary = assess(current)["primary"]
        return audit, pairs, primary, current

    return subject, people, vote, score, row


def test_originals_missing_agree_or_conflict(setup):
    subject, _, vote, score, _ = setup
    a, b = vote("visual_1", "pass"), vote("visual_2", "fail")
    assert score([])[2]["status"] == "unknown"
    assert score([a])[0][0]["resolution"] == "missing_second_ballot"
    audit, pairs, primary, current = score([a, a, b])
    assert audit[0]["resolution"] == "pending_adjudication"
    assert pairs[0]["seats"] == 1
    assert primary["status"] == "unknown" and not current["primary_evidence"]
    judge = {
        **subject,
        "item": a["item"],
        "status": "fail",
        "reviewer": "third-person",
        "note": "synthetic adjudication",
        "source_sha256": "d" * 64,
        "ballot_sha256": [b["source_sha256"], a["source_sha256"]],
    }
    audit, _, primary, current = score([b, a], [judge])
    assert primary["status"] == "fail"
    assert (
        current["primary_evidence"][a["item"]]["source_kind"]
        == "independent_adjudication"
    )
    assert [r["status"] for r in audit[0]["originals"]] == ["pass", "fail"]
    b = {**b, "status": "pass"}
    assert (
        score([a, b])[2]["status"] == "unknown"
    )  # interaction and other criteria remain missing
    with pytest.raises(ValueError, match="disagreeing"):
        score([a, b], [judge])


def test_not_applicable_needs_frozen_subject_evidence(setup):
    s, _, vote, score, _ = setup
    item = "specialized_presentation"
    votes = [vote(role, "not_applicable", item) for role in ("visual_1", "visual_2")]
    scope = {
        **s,
        "item": item,
        "applies": False,
        "reason": "verified synthetic scope",
        "source_sha256": "e" * 64,
    }
    audit, _, _, current = score(votes)
    assert (
        audit[0]["resolution"] == "missing_applicability_evidence"
        and "applicability" not in current
    )
    _, _, primary, current = score(votes, scopes=[scope])
    assert primary["checks"][item]["status"] == "not_applicable"
    assert set(current["applicability"]) == {item}
    assert primary["checks"]["actual_action_destinations"]["status"] == "unknown"
    with pytest.raises(ValueError):
        score([vote("business_1", "not_applicable", "independent_business")])
    with pytest.raises(ValueError):
        score(votes, scopes=[{**scope, "checkpoint": "after_common_repair"}])


def test_rejects_wrong_role_artifact_or_adjudicator(setup):
    s, people, vote, score, base = setup
    a, b = (
        vote("business_1", "fail", "entity_roles_priority"),
        vote("business_2", "pass", "entity_roles_priority"),
    )
    judge = {
        **s,
        "item": a["item"],
        "status": "fail",
        "reviewer": people["business_1"],
        "note": "synthetic adjudication",
        "source_sha256": "f" * 64,
        "ballot_sha256": [a["source_sha256"], b["source_sha256"]],
    }
    for bad in (
        {**a, "item": "actual_action_destinations"},
        {**a, "role": "visual_1"},
        {**a, "artifact_sha256": "a" * 64},
        {**a, "screenshot_sha256": "d" * 64},
    ):
        with pytest.raises(ValueError):
            score([bad])
    with pytest.raises(ValueError):
        score([a, b], [judge])
    with pytest.raises(ValueError):
        score([a, b], [{**judge, "reviewer": "third", "ballot_sha256": []}])
    with pytest.raises(ValueError):
        score([a], registry={"business_1": "different person"})
    base["primary_evidence"][a["item"]] = {"status": "pass"}
    with pytest.raises(ValueError, match="already exists"):
        score([a, {**b, "status": "fail"}], initial=base)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("input_sha256", "x" * 64),
        ("artifact_sha256", "a" * 63),
        ("screenshot_sha256", None),
    ],
)
def test_rejects_invalid_subject_digest_even_when_seat_matches(setup, field, bad):
    _, _, vote, score, row = setup
    row[field] = bad
    if field == "screenshot_sha256":
        row["provenance"]["capture"][field] = bad
    with pytest.raises(ValueError, match="digest"):
        score([vote("visual_1", "pass", **{field: bad})], initial=row)


def test_counts_seats_and_independent_original_ballot_units(
    setup, monkeypatch, tmp_path
):
    from six_arms import reviewed_delivery as review

    _, people, vote, _, base = setup
    seats, votes = [], []

    def add(task, arm, checkpoint, second_source=None):
        location = {"task_id": task, "arm": arm, "checkpoint": checkpoint}
        seats.append({**copy.deepcopy(base), **location})
        votes.append(vote("visual_1", "pass", **location))
        second = vote("visual_2", "fail", **location)
        if second_source is not None:
            second["source_sha256"] = second_source
        votes.append(second)

    for arm in ("L5", "L6"):
        for checkpoint in ("raw_first", "after_common_repair"):
            add("one", arm, checkpoint)
    # A common blind booklet can contain another task even for identical image bytes.
    add("two", "L6", "raw_first")
    # An independently returned pair with a different original is its own unit.
    add("one", "L4", "raw_first", second_source="d" * 64)
    monkeypatch.setattr(review.replay, "load_rows", lambda *args: seats)
    monkeypatch.setattr(review.replay, "score_observations", lambda root, rows: {})
    out, _ = review.evaluate(tmp_path, list(reversed(votes)), reviewers=people)
    assert {
        row["checkpoint"]: row["seats"] for row in out["original_ballot_pairs_by_seat"]
    } == {
        "after_common_repair": 2,
        "raw_first": 4,
    }
    assert out["original_ballot_pairs_by_unit"] == [
        {"item": "readable_text", "first": "pass", "second": "fail", "units": 3}
    ]
    # Identical original pairs and subject cannot legitimately acquire new scores on reuse.
    votes[1]["status"] = "pass"
    with pytest.raises(ValueError, match="conflicting scores"):
        review.evaluate(tmp_path, votes, reviewers=people)
