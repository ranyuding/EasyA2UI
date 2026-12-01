"""Check the private priority index without accessing any review archive."""

from base64 import b64encode
from hashlib import sha256
from pathlib import Path

import pytest
from six_arms import formal_review_priority_handoff as handoff


def identity(task, artifact, image):
    return (
        task,
        "input",
        "request",
        "source",
        "registry",
        artifact,
        sha256(image).hexdigest(),
    )


def img(payload):
    return "data:image/png;base64," + b64encode(payload).decode()


def counts(captures):
    return {"both_checkpoints": {"unique_case_artifact_and_image": captures}}


def test_review_targets_reuses_exact_same_task_arm_only_and_keeps_direct_fallback():
    final, first = handoff.FINAL, handoff.FIRST
    own_final, own_first = ("own", "L4", final), ("own", "L4", first)
    other_final, wrong_arm = ("arm", "L4", final), ("arm", "L5", first)
    changed_final, changed_first = ("changed", "L5", final), ("changed", "L5", first)
    without_image = ("missing", "L5", first)
    same = identity("own", "layout-1", b"view-1")
    cross_arm = identity("arm", "layout-2", b"view-2")
    pending = {
        final: {
            own_final: same,
            other_final: cross_arm,
            changed_final: identity("changed", "layout-3", b"old frame"),
        },
        first: {
            own_first: same,
            wrong_arm: cross_arm,
            changed_first: identity("changed", "layout-3", b"new frame"),
            without_image: None,
        },
    }
    assert handoff.review_targets(pending, counts(5)) == (
        {own_final, other_final, changed_final},
        {own_first, wrong_arm, changed_first},
        {own_first: own_final},
    )
    with pytest.raises(ValueError, match="audited exact-image reuse count"):
        handoff.review_targets(pending, counts(4))


@pytest.mark.parametrize("fault", [None, "tampered_pixels", "swapped_images"])
def test_selected_pages_verify_original_side_and_capture_hash(monkeypatch, fault):
    phase = handoff.FIRST
    a_image, b_image = b"synthetic capture A", b"synthetic capture B"
    target = "selected", "L4", phase
    a_sealed = identity("selected", "artifact-A", a_image)
    b_sealed = identity("selected", "artifact-B", b_image)
    archive = "review-original.zip"
    items = {
        "A7": {"task": "missing", "map": {"A": "L4", "B": "L5"}},
        "B2": {
            "task": "selected",
            "map": {"A": "L4", "B": "L5"},
            "source_sha256": a_sealed[3],
            "artifacts": {"A": a_sealed[-2], "B": b_sealed[-2]},
            "images": {"A": a_sealed[-1], "B": b_sealed[-1]},
        },
    }
    if fault == "tampered_pixels":
        a_display, b_display = img(b"changed bytes"), img(b_image)
    elif fault == "swapped_images":
        a_display, b_display = img(b_image), img(a_image)
    else:
        a_display, b_display = img(a_image), img(b_image)
    packet = {
        "items": [
            {
                "code": "A7",
                "options": [
                    {"label": "A", "image": None},
                    {"label": "B", "image": None},
                ],
            },
            {
                "code": "B2",
                "options": [
                    {"label": "B", "image": b_display},
                    {"label": "A", "image": a_display},
                ],
            },
        ]
    }
    monkeypatch.setattr(handoff, "original_packet", lambda *_: (archive, packet, items))
    pending = {("missing", "L4", phase): None, target: a_sealed}
    if fault is None:
        assert handoff.selected_pages(
            Path("unused"), "reviewer_1", phase, {target}, pending
        ) == (
            archive,
            {target: {"page": 2, "side": "A"}},
        )
    else:
        with pytest.raises(ValueError, match="original request and native capture"):
            handoff.selected_pages(
                Path("unused"), "reviewer_1", phase, {target}, pending
            )
