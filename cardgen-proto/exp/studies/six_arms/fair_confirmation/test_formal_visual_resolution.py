"""Resolve synthetic independently authenticated returns without access to real ballots."""

from copy import deepcopy

import pytest
from six_arms.fair_confirmation.formal_visual_resolution import SCHEMA, VisualResolution
from six_arms.t06_preflight import canonical, sha256

SUBJECT = {
    "case_id": "synth-case",
    "source_sha256": "1" * 64,
    "artifact_sha256": "2" * 64,
}
FINAL = {"arm": "L4", "checkpoint": "final"}
FIRST = {"arm": "L4", "checkpoint": "first"}
REVIEWS = {
    "plan_sha256": "6" * 64,
    "run_sha256": "7" * 64,
    "requirements_sha256": "8" * 64,
}
CAPTURE = {
    "capture_manifest_sha256": "3" * 64,
    "capture_image_sha256": "4" * 64,
    "capture_tree_sha256": "5" * 64,
}
KEY = (SUBJECT["case_id"], "L4", "final", "visual", None)
EARLY = (SUBJECT["case_id"], "L4", "first", "visual", None)


def ballot(
    person, status="pass", *, targets=(FINAL,), allow=False, sub=None, capture=None
):
    proof = {
        **(capture or CAPTURE),
        "reviewer_id": person,
        "vote": {"status": status, "allow_exact_reuse": allow},
        "submission_sha256": sha256((sub or person).encode()),
    }
    record = {
        **SUBJECT,
        "targets": list(targets),
        "dimension": "visual",
        "item": None,
        "status": status,
        "scope_evidence": {} if len(targets) > 1 else None,
        "evidence": {"kind": "independent_review", "sha256": sha256(canonical(proof))},
    }
    return record, proof


def adjudication(
    *votes, status="fail", reviewer="third", target=FINAL, mutate=lambda d: None
):
    row = {
        **SUBJECT,
        **target,
        "status": "verified_capture",
        "screenshot_sha256": CAPTURE["capture_image_sha256"],
        "tree_sha256": CAPTURE["capture_tree_sha256"],
    }
    captures = (
        None,
        CAPTURE["capture_manifest_sha256"],
        {(SUBJECT["case_id"], target["arm"], target["checkpoint"]): row},
    )
    proof = {
        "schema": SCHEMA,
        **REVIEWS,
        **SUBJECT,
        **target,
        "capture_manifest_sha256": captures[1],
        "screenshot_sha256": row["screenshot_sha256"],
        "tree_sha256": row["tree_sha256"],
        "status": status,
        "reviewer_id": reviewer,
        "independent": True,
        "reason": "A visible button is clipped.",
        "vote_evidence_sha256": sorted(v[0]["evidence"]["sha256"] for v in votes),
    }
    mutate(proof)
    raw = canonical(proof)
    record = {
        **SUBJECT,
        "targets": [target],
        "dimension": "visual",
        "item": None,
        "status": status,
        "scope_evidence": None,
        "evidence": {"kind": "independent_adjudication", "sha256": sha256(raw)},
    }
    return record, raw, REVIEWS, captures


def test_no_votes_no_scores_single_vote_stays_unknown_and_repeat_does_not_count():
    r = VisualResolution()
    assert r.resolve()[0] == {}
    assert not any(r.resolve()[1].values())
    v = ballot("Judge-1")
    r.add_vote(*v)
    r.add_vote(*v)
    scored, counts = r.resolve()
    assert (
        scored == {KEY: "unknown"}
        and counts["single_vote"] == sum(counts.values()) == 1
    )


@pytest.mark.parametrize(
    ("left", "right", "verdict", "why"),
    [
        ("pass", "pass", "pass", "agreement"),
        ("fail", "fail", "fail", "agreement"),
        ("pass", "fail", "unknown", "disagreement"),
        ("pass", "unknown", "unknown", "disagreement"),
        ("unknown", "unknown", "unknown", "both_unknown"),
    ],
)
def test_only_two_agreeing_independent_votes_determine_visual_state(
    left, right, verdict, why
):
    r = VisualResolution()
    r.add_vote(*ballot("Judge-A", left))
    r.add_vote(*ballot("Judge-B", right))
    scored, counts = r.resolve()
    assert scored == {KEY: verdict} and counts[why] == sum(counts.values()) == 1


def test_same_reviewer_alias_or_same_submission_cannot_supply_another_vote():
    r = VisualResolution()
    r.add_vote(*ballot("Judge-A"))
    with pytest.raises(ValueError):
        r.add_vote(*ballot("judge-a", sub="different"))
    with pytest.raises(ValueError):
        r.add_vote(*ballot("Judge-B", sub="Judge-A"))
    assert r.resolve()[0][KEY] == "unknown"
    r.add_vote(*ballot("Judge-B"))
    with pytest.raises(ValueError):
        r.add_vote(*ballot("Judge-C"))


def test_reuse_requires_each_reviewers_consent_and_resolves_by_checkpoint():
    r = VisualResolution()
    with pytest.raises(ValueError):
        r.add_vote(*ballot("A", targets=(FIRST, FINAL), allow=False))
    r.add_vote(*ballot("A", targets=(FIRST, FINAL), allow=True))
    r.add_vote(*ballot("B", targets=(FINAL,), allow=False))
    assert r.resolve()[0] == {KEY: "pass", EARLY: "unknown"}
    other = ballot("B", targets=(FIRST,), allow=False)
    r.add_vote(*other)
    assert r.resolve()[0] == {KEY: "pass", EARLY: "pass"}


def test_different_native_frame_or_source_must_never_be_pooled():
    r = VisualResolution()
    r.add_vote(*ballot("A"))
    with pytest.raises(ValueError):
        r.add_vote(*ballot("B", capture={**CAPTURE, "capture_tree_sha256": "0" * 64}))
    b = ballot("B")
    b[0]["artifact_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        r.add_vote(*b)
    assert r.resolve()[1]["single_vote"] == 1


def test_independent_adjudication_pins_two_disagreeing_originals_and_can_be_loaded_first():
    a, b = ballot("A", "fail"), ballot("B", "pass")
    r = VisualResolution()
    third = adjudication(a, b)
    r.add_adjudication(*third)
    r.add_adjudication(*third)
    for vote in (a, b):
        r.add_vote(*vote)
    scored, counts = r.resolve()
    assert (
        scored == {KEY: "fail"} and counts["adjudicated"] == sum(counts.values()) == 1
    )
    with pytest.raises(ValueError):
        r.add_adjudication(*adjudication(a, b, status="pass"))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(requirements_sha256="0" * 64),
        lambda d: d.update(plan_sha256="0" * 64),
        lambda d: d.update(run_sha256="0" * 64),
        lambda d: d.update(screenshot_sha256="0" * 64),
        lambda d: d.update(source_sha256="0" * 64),
        lambda d: d.update(arm="L5"),
        lambda d: d.update(checkpoint="first"),
        lambda d: d.update(capture_manifest_sha256="0" * 64),
        lambda d: d.update(tree_sha256="0" * 64),
        lambda d: d.update(case_id="wrong"),
        lambda d: d.update(artifact_sha256="0" * 64),
        lambda d: d.update(reason=""),
        lambda d: d.update(independent=False),
        lambda d: d["vote_evidence_sha256"].reverse(),
    ],
)
def test_adjudication_ignores_no_subject_mismatch_or_missing_attestation(mutate):
    a, b = ballot("A", "fail"), ballot("B")
    with pytest.raises(ValueError):
        VisualResolution().add_adjudication(*adjudication(a, b, mutate=mutate))


def test_adjudication_cannot_replace_missing_or_agreeing_votes_or_its_own_judgment():
    for first, second, who in [
        ("pass", "pass", "third"),
        ("unknown", "unknown", "third"),
        ("pass", "fail", "a"),
    ]:
        a, b = ballot("A", first), ballot("B", second)
        r = VisualResolution()
        r.add_vote(*a)
        r.add_adjudication(*adjudication(a, b, reviewer=who))
        with pytest.raises(ValueError):
            r.resolve()
        r.add_vote(*b)
        with pytest.raises(ValueError):
            r.resolve()


def test_no_propagating_third_person_across_aligned_or_unrelated_tickets():
    a, b = (
        ballot("A", "fail", targets=(FIRST, FINAL), allow=True),
        ballot("B", "pass", targets=(FIRST, FINAL), allow=True),
    )
    r = VisualResolution()
    for v in (a, b):
        r.add_vote(*v)
    r.add_adjudication(*adjudication(a, b, target=FIRST, status="pass"))
    assert r.resolve()[0] == {KEY: "unknown", EARLY: "pass"}
    other = adjudication(a, ballot("other", "fail"))
    r.add_adjudication(*other)
    with pytest.raises(ValueError):
        r.resolve()


def test_changed_adjudication_source_bytes_and_multiple_targets_rejected():
    args = list(adjudication(ballot("A", "fail"), ballot("B")))
    with pytest.raises(ValueError):
        VisualResolution().add_adjudication(args[0], args[1] + b" ", *args[2:])
    args[0] = deepcopy(args[0])
    args[0]["targets"].append(FIRST)
    with pytest.raises(ValueError):
        VisualResolution().add_adjudication(*args)
