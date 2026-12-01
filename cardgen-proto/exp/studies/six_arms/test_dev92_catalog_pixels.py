from hashlib import sha256

import pytest
from six_arms.dev92_catalog_pixels import artifact_verdict, audit_new


def node(name, **updates):
    return {
        "node": name,
        "layout_identity": True,
        "tile_ok": True,
        "window_covered": True,
        "nonspace": True,
        "expanded_visible_ink": 1,
        "visible_ink": 1,
        "vertical_pixel": False,
        "horizontal_pixel": False,
        **updates,
    }


def test_clean_requires_every_text_and_confirmed_cut_survives_partial_coverage():
    assert artifact_verdict([], set()) == "unassessed"
    assert artifact_verdict([node("x")], {"x", "y"}) == "unassessed"
    assert artifact_verdict([node("x"), node("y")], {"x", "y"}) == "clean"
    assert (
        artifact_verdict([node("x", vertical_pixel=True, visible_ink=0)], {"x", "y"})
        == "clipped"
    )


@pytest.mark.parametrize(
    "field",
    [
        "layout_identity",
        "tile_ok",
        "window_covered",
        "nonspace",
        "expanded_visible_ink",
    ],
)
def test_unverified_pixel_difference_is_unknown(field):
    assert (
        artifact_verdict([node("x", horizontal_pixel=True, **{field: False})], {"x"})
        == "unassessed"
    )


def test_unexpected_or_duplicate_nodes_invalidate_the_measurement():
    with pytest.raises(ValueError, match="identities"):
        artifact_verdict([node("x"), node("x")], {"x", "y"})
    with pytest.raises(ValueError, match="identities"):
        artifact_verdict([node("foreign")], {"x"})


def test_input_must_match_size_and_seal_before_opening_custody(tmp_path):
    key = "2x4:" + sha256(b"raw").hexdigest()
    with pytest.raises(ValueError, match="identity"):
        audit_new(
            tmp_path, tmp_path / "out", [{"key": key, "size": "2x2", "a2ui": b"raw"}]
        )
    assert not (tmp_path / "out").exists()
