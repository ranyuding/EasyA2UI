from copy import deepcopy

import pytest
from six_arms import format_ablation as text
from six_arms.harness_v2 import model_stages as native
from six_arms.harness_v2.trial import inspect_card


def test_both_prompts_use_the_same_business_input_and_equivalent_example():
    src = native._EXAMPLE_SOURCE
    regular = native.build_messages("one_shot", src)
    ablation = text.build_messages("one_shot", src)
    assert regular[1] == ablation[1]
    aim = ablation[0]["content"]
    assert native._example_native() not in aim
    example = aim.split("同一终产物的文字示例：\n")[1].split("\n本次阶段：")[0]
    model_output = native.parse_output("one_shot", native._example_native(), src)
    assert text.parse_output("one_shot", example, src) == model_output
    assert inspect_card(text.compile_text(example), src) == inspect_card(
        model_output, src
    )


def test_round_trip_preserves_child_order_text_numbers_bindings_actions_and_unknown_keys():
    src = native._EXAMPLE_SOURCE
    messages = native.parse_output("one_shot", native._example_native(), src)
    nodes = messages[1]["updateComponents"]["components"]
    nodes[0]["children"].reverse()
    nodes[1]["content"] = '值 = ""\t"\n样值 = {}'
    nodes[1]["styles"] = {}
    nodes[2]["custom"] = [False, None, {}, [], 0, 0.25]
    nodes[-1]["onClick"][0]["args"] = {"path": "/x~1y/0", "options": [1, 2]}
    assert native._json(text.compile_text(text.encode_text(messages))) == native._json(
        messages
    )


@pytest.mark.parametrize(
    "update",
    [
        lambda s: s.rsplit("\n", 1)[0],
        lambda s: "标题好看一些\n" + s,
        lambda s: s.replace("样式 width = 150", "样式 width = 150\n样式 width = 200"),
        lambda s: s.replace("样式 width = 150", '样式 width = "150"\nstyles = {}'),
        lambda s: s.replace('"root" Column', '"caption" Column'),
        lambda s: s.replace('{"garden":{"value":18}}', '{"value":1,"value":2}'),
    ],
)
def test_invalid_or_ambiguous_text_rejects_without_repair(update):
    messages = native.parse_output(
        "one_shot", native._example_native(), native._EXAMPLE_SOURCE
    )
    with pytest.raises(native.ProtocolError):
        text.compile_text(update(text.encode_text(messages)))


def test_omitted_geometric_properties_and_handler_changes_reach_shared_evaluator_unchanged():
    src = native._EXAMPLE_SOURCE
    initial = native.parse_output("one_shot", native._example_native(), src)
    changed = deepcopy(initial)
    nodes = changed[1]["updateComponents"]["components"]
    del nodes[0]["styles"]["width"]
    nodes[-1]["onClick"][0]["args"] = {"unknown": True}
    restored = text.compile_text(text.encode_text(changed))
    assert restored == changed
    checks = inspect_card(restored, src)
    assert checks["errors"] and checks == inspect_card(changed, src)
