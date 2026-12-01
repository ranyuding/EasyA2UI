from six_arms.formal_deadline_native import before, point_comparison
from six_arms.formal_deadline_yield import whole_second


def test_inclusive_deadline_and_missing_measurement():
    def observed(ms, passed):
        return before(
            {
                "second": whole_second(ms) if ms is not None else None,
                "technical": passed,
            },
            "technical",
            5,
        )

    assert observed(5000, True)
    assert not observed(5000.01, True)
    assert not observed(None, True)
    assert not observed(4000, False)


def test_native_point_keeps_all_tasks_and_resamples_whole_families():
    tasks = {"a": {"family": "X"}, "b": {"family": "X"}, "c": {"family": "Y"}}
    grid = {
        (t, arm): {"second": s, "native_control": native}
        for t, arm, s, native in (
            ("a", "L1", 4, True),
            ("a", "L5", 6, True),
            ("b", "L1", 4, False),
            ("b", "L5", 4, True),
            ("c", "L1", None, True),
            ("c", "L5", 5, True),
        )
    }
    p = point_comparison(tasks, grid, 5, "L1", "L5")
    assert (
        p["obtained_both"],
        p["left_only"],
        p["right_only"],
        p["neither_observed"],
    ) == (0, 1, 2, 0)
    assert p["difference"] == 1 / 3
    assert p["clusters"] == [[0, 2, 1], [1, 1, 1]]
