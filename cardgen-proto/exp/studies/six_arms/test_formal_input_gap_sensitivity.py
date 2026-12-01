from six_arms.formal_input_gap_sensitivity import paired_resources


def test_paired_resources_keep_timing_when_metering_is_missing():
    tasks = ["a", "b"]
    times = {
        ("a", "L5"): {"elapsed_ms": 20.001},
        ("a", "L6"): {"elapsed_ms": 18.0},
        ("b", "L5"): {"elapsed_ms": 10.2},
        ("b", "L6"): {"elapsed_ms": 11.2},
    }
    metered = {("a", "L5"): 100, ("a", "L6"): 23, ("b", "L5"): None, ("b", "L6"): 400}
    assert paired_resources(tasks, times, metered, "L5", "L6") == {
        "executor_time_pairs": 2,
        "executor_median_ms_saved": 0.5005,
        "token_pairs_with_all_requests_metered": 1,
        "total_tokens_median_saved": 77,
    }
