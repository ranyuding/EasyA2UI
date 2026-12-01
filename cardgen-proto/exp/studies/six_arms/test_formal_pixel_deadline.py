import pytest
from six_arms.formal_pixel_deadline import classification, collect


def result(**overrides):
    return {
        "state": "measured",
        "node_count": 2,
        "established_any": False,
        "ink_clean": True,
        "both_zero_ink": 0,
    } | overrides


@pytest.mark.parametrize(
    ("record", "status"),
    (
        (result(), "clean"),
        (result(both_zero_ink=2), "pixel_unassessed"),
        (result(state="unsupported"), "pixel_unassessed"),
        (result(node_count=0), "no_text"),
        (result(established_any=True, ink_clean=False), "confirmed_clip"),
        (
            result(state="partial", established_any=True, ink_clean=False),
            "confirmed_clip",
        ),
        (result(state="partial", ink_clean=False), "pixel_unassessed"),
    ),
)
def test_pixel_audit_keeps_unsupported_and_unobserved_distinct_from_clipping(
    record, status
):
    assert classification(record) == status


def test_audit_join_requires_frozen_artifact_and_exact_slot_coverage():
    key = "2x2:sha"
    slot = ("task", "L5", "raw_first")
    absent = ("task", "L4", "raw_first")
    index = [
        {"task": "task", "arm": "L5", "stage": "raw_first", "size": "2x2", "key": key},
        {"task": "task", "arm": "L4", "stage": "raw_first", "size": "2x2", "key": None},
    ]
    rendered = {key: result()}
    exact = {slot: ("2x2", key), absent: ("2x2", None)}
    assert collect([(index, rendered)], exact)[0] == {
        slot: "clean",
        absent: "no_artifact",
    }
    with pytest.raises(ValueError, match="full grid"):
        collect([(index[:1], rendered)], exact)
    changed = exact | {slot: ("2x2", "2x2:other")}
    with pytest.raises(ValueError, match="different artifacts"):
        collect([(index, rendered)], changed)
