import pytest
from six_arms.dev8_common_selectors import score


def test_a_missing_reply_can_bound_feasibility_without_identifying_a_choice():
    options = ["a", "b"]
    assert score(options, {"a", "b"}, None) == (True, "choice_invariant")
    assert score(options, set(), None) == (False, "choice_invariant")
    assert score(options, {"a"}, None) == (None, "unknown")
    assert score([], set(), None) == (False, "empty_menu")


def test_only_offered_verified_selections_are_attributed_to_the_model():
    assert score(["a", "b"], {"a"}, "b") == (False, "exact_reply")
    with pytest.raises(ValueError, match="Unavailable choice"):
        score(["a", "b"], {"a"}, "c")
