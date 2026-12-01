from fractions import Fraction

import pytest
from six_arms.confirmation_design_sensitivity import (
    PRIMARY_ALPHA,
    SIMULTANEOUS_INTERVALS,
    critical_favorable,
    directed_power,
    worst_case_coordinates,
)


def test_conditional_exact_rejection_boundary():
    assert critical_favorable(5, PRIMARY_ALPHA) == 6
    assert critical_favorable(6, PRIMARY_ALPHA) == 6
    assert critical_favorable(10, PRIMARY_ALPHA) == 9
    adjusted = PRIMARY_ALPHA / SIMULTANEOUS_INTERVALS
    assert critical_favorable(10, adjusted) == 11
    assert critical_favorable(11, adjusted) == 11
    assert critical_favorable(2, Fraction(1, 2)) == 2


def test_six_groups_can_only_reject_with_six_favorable_pairs():
    discordance, favorable = worst_case_coordinates(0.35, 0.66, 0.03)
    observed_favorable = 0.97 * 0.35 * 0.66
    assert directed_power(5, discordance, favorable, PRIMARY_ALPHA) == 0
    assert directed_power(6, discordance, favorable, PRIMARY_ALPHA) == pytest.approx(
        observed_favorable**6
    )
    assert discordance * (2 * favorable - 1) == pytest.approx(0.97 * 0.112 - 0.03)
