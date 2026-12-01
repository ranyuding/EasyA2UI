from six_arms.formal_requested_size import pair_contrasts


def test_size_contrast_uses_each_group_denominator_and_opposite_bounds():
    pair = "L6_minus_L5"
    endpoint = "terminal_joint"
    groups = {
        "2x2": {
            "tasks": 4,
            endpoint: {
                "paired": {
                    pair: {
                        "confirmed_pass_difference": -1,
                        "missingness_bounds_tasks": [-2, 0],
                    }
                }
            },
        },
        "2x4": {
            "tasks": 2,
            endpoint: {
                "paired": {
                    pair: {
                        "confirmed_pass_difference": 1,
                        "missingness_bounds_tasks": [1, 1],
                    }
                }
            },
        },
    }
    assert pair_contrasts(groups, endpoint)[pair] == {
        "observed_wide_minus_small_pp": 75,
        "latent_wide_minus_small_pp_bounds": [50, 100],
    }
