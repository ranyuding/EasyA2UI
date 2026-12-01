import pytest
from six_arms.dev92_native_button_labels import summarize


def test_uses_visible_readings_and_deduplicates_repeated_native_crops():
    old = {
        "task": "same-test",
        "label": "查看详情",
        "reference_width_vp": 56,
        "width_vp": 72,
        "rgb_crop_sha256": "clip",
    }
    new = {**old, "width_vp": 89, "rgb_crop_sha256": "clear"}
    result = summarize([old, old, new], {"clip"}, {"clear"})
    assert result["button_observations"] == 3
    assert result["distinct_requests"] == 1
    assert result["distinct_rgb_crops"] == 2
    assert result["visual_verdicts_distinct_rgb_crops"] == {"ellipsis": 1, "clear": 1}
    assert result["visual_verdicts_including_repeats"] == {"ellipsis": 2, "clear": 1}
    assert [row["headroom_vp"] for row in result["distinct_crops_by_width"]] == [16, 33]


def test_requires_a_visual_reading_for_exactly_every_observed_crop():
    with pytest.raises(ValueError, match="precisely"):
        summarize([{"rgb_crop_sha256": "unseen"}], set(), set())
    with pytest.raises(ValueError, match="Conflicting"):
        summarize([], {"conflict"}, {"conflict"})
