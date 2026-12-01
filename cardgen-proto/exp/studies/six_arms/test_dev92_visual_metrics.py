from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import dev92_visual_metrics

    return dev92_visual_metrics


def text(box, ref=None, **fields):
    return {"role": "Text", "box": box, "text": "display", "ref": ref, **fields}


def button(box):
    return {"role": "Button", "box": box, "text": "open"}


def frame(*leaves):
    return {"canvas": [100, 100], "leaves": list(leaves)}


def test_canvas_bounds_are_separate_from_text_clipping_and_wrapping(study):
    measured = frame(
        text([0, 0, 101, 10], lines=2, text_clipped=False),
        text([5, 3, 20, 10], lines=1, text_clipped=True),
        text([12, 20, 30, 4], lines=3, text_clipped=False),
        text([110, 80, 4, 4], lines=1, text_clipped=False),
    )
    m = study.measure(measured)
    assert m["leaves_outside_canvas"] == 2
    assert m["clipped_text_leaves"] == 1
    assert m["extra_text_lines"] == 3
    assert m["occupied_height_fraction"] == pytest.approx(0.17)
    assert m["largest_internal_empty_band"] == 7
    assert m["reading_order_inversions"] is None
    measured["leaves"][1].pop("text_clipped")
    measured["leaves"][0]["lines"] = None
    m = study.measure(measured)
    assert m["clipped_text_leaves"] is None and m["extra_text_lines"] is None
    assert m["leaves_outside_canvas"] == 2


def test_overlap_requires_visible_intersection_and_excludes_button_text(study):
    measured = frame(
        button([10, 0, 30, 25]),
        button([35, 20, 28, 25]),
        button([63, 20, 30, 25]),
        button([60, 99, 30, 25]),
        button([60, 105, 30, 10]),
        text([13, 5, 18, 14]),
    )
    m = study.measure(measured, min_touch=(25, 20))
    assert m["overlapping_button_pairs"] == 1
    assert m["buttons_below_declared_size"] == 2
    assert m["minimum_button_height"] == m["minimum_button_width"] == 0
    assert study.measure(measured)["buttons_below_declared_size"] is None


def test_reading_order_requires_anchors_and_unambiguous_rows(study):
    first = text([20, 0, 10, 10], "first")
    second = text([0, 0, 10, 12], "second")
    third = text([0, 30, 20, 15], "third")
    order = ["first", "second", "third"]
    assert (
        study.measure(frame(second, first, third), expected_order=order)[
            "reading_order_inversions"
        ]
        == 1
    )
    assert (
        study.measure(frame(second, first), expected_order=order)[
            "reading_order_inversions"
        ]
        is None
    )
    second["box"][1] = 5
    assert (
        study.measure(frame(second, first, third), expected_order=order)[
            "reading_order_inversions"
        ]
        is None
    )
    assert (
        study.measure(frame(first, first, third), expected_order=order)[
            "reading_order_inversions"
        ]
        is None
    )


def test_missing_boxes_keep_inapplicable_unknown_and_preserve_other_measurements(study):
    a = text(None, lines=1)
    m = study.measure(frame(a, button([2, 2, 0, 10])))
    assert m["leaves_outside_canvas"] is None
    assert m["clipped_text_leaves"] is None
    assert m["extra_text_lines"] == 0
    assert m["overlapping_button_pairs"] == 0
    assert m["minimum_button_width"] == 0
    assert study.measure(frame(button([5, 0, 0, 5])))["zero_area_leaves"] == 1
    empty = study.measure(frame())
    assert empty["text_leaves"] == 0 and empty["leaves_outside_canvas"] is None
    assert all(x is None for x in study.measure(None).values())


def test_signed_pairing_and_missing_denominators(study):
    good, bad = frame(button([0, 0, 30, 30])), frame(button([0, 90, 30, 30]))
    pairs = [
        {"task_id": "one", "left": bad, "right": good},
        {"task_id": "two", "left": None, "right": bad},
        {"task_id": "three", "left": good, "right": None},
        {"task_id": "four", "left": None, "right": None},
    ]
    report = study.summarize_pairs(pairs)
    assert report["assigned_pairs"] == 4
    counts = report["metrics"]["leaves_outside_canvas"]
    assert counts["paired_left_median"] == 1 and counts["paired_right_median"] == 0
    assert counts["paired_median_right_minus_left"] == -1 and counts["right_lower"] == 1
    assert [
        counts[k]
        for k in (
            "paired",
            "left_only_measured",
            "right_only_measured",
            "both_unmeasured",
        )
    ] == [1, 1, 1, 1]
    assert counts["lower_is_favorable"] is True
    assert report["metrics"]["occupied_height_fraction"]["lower_is_favorable"] is None
    assert report["metrics"]["clipped_text_leaves"]["paired"] == 0
    with pytest.raises(ValueError, match="exactly once"):
        study.summarize_pairs([pairs[0], pairs[0]])
    with pytest.raises(ValueError, match="canvas"):
        study.summarize_pairs([{**pairs[0], "right": {**good, "canvas": [20, 10]}}])
    with pytest.raises(ValueError, match="frozen sources"):
        study.summarize_pairs(
            [{**pairs[0], "right": {**good, "input_sha256": "other"}}]
        )
