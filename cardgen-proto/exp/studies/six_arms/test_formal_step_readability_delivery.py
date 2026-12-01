from six_arms.formal_step_readability_delivery import strict_labels


def test_complete_ordinary_step_label_with_numeric_free_alternatives():
    assert strict_labels(
        "步数：6,200", [("Text", "当前状态：正常"), ("Button", "拨打电话")]
    )
    assert strict_labels("步数：6200", [("Button", "打开健康应用")])


def test_other_counts_and_complex_alternatives_remain_unresolved():
    for other in (
        "6,200 步",
        "六千二百步",
        "6.2k",
        "six thousand two hundred",
        "天气17°",
        "累计一段路程",
    ):
        assert not strict_labels("步数：6200", [("Text", other)])
    assert not strict_labels("运动时间：6200", [])
