from six_arms.dev10_visible_text import complete_reading


def test_whole_controls_allow_wrap_order_and_compatible_glyphs():
    controls = [{"text": "电量 ８０％"}, {"text": "查看设置"}]
    assert complete_reading(controls, ["查看设置", "电量", "80%"])
    assert not complete_reading(controls, ["查看设…", "电量", "80%"])


def test_preserve_units_multiplicity_and_field_wording():
    controls = [{"text": "6200步"}, {"text": "步数"}, {"text": "步数"}]
    assert not complete_reading(controls, ["6200", "步数", "步数"])
    assert not complete_reading(controls, ["6200步", "步数"])
    assert not complete_reading(controls, ["6200步", "步步数数"])
