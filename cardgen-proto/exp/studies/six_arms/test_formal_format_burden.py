from pathlib import Path

import pytest


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import formal_format_burden
    from six_arms.harness_v2 import model_stages

    return formal_format_burden, model_stages


def test_jsonl_has_three_roots_and_repeated_fields_count(modules):
    metrics, model = modules
    raw = '{"k":{"x":[]},"a":[{"x":1}]}\n{"k":1}\n{}'
    assert metrics.wire_shape(raw, "emit", model) == (5, 3)
    assert metrics.wire_shape("[{}, {}, {}]", "emit", model) is None
    assert metrics.wire_shape('{"x":1,"x":1}', "theme", model) is None
    assert metrics.wire_shape("NaN", "theme", model) is None
    # Syntactically measurable even though the tree contract rejects this answer.
    assert metrics.wire_shape('{"unknown": 2}', "theme", model) == (1, 1)


def test_transport_absence_and_unreadable_output_have_separate_denominators(modules):
    metrics, _ = modules
    s = metrics.summarize([None, (10, None), (20, (8, 5)), (30, (4, 3))])
    assert (s["intents"], s["replies_with_usage"], s["shape_observed"]) == (4, 3, 2)
    assert s["input_tokens_sum"] == 60
    assert s["input_tokens_p50"] == 20
    assert s["reply_key_occurrences_p50"] == 6
    assert s["reply_container_depth_p50"] == 4
    assert metrics.summarize([None])["reply_container_depth_p50"] is None


def test_common_example_does_not_define_schema(modules):
    metrics, model = modules
    native = metrics.contract("one_shot", model)
    assert native["required_top_keys_per_doc"] == [2, 2, 2]
    assert native["core_scope"] == "explicit_native_names_lower_bound"
    assert metrics.contract("content", model)["declared_core_key_names"] == 13
    assert metrics.wire_shape(
        model._json(model._EXAMPLE_CONTENT), "content", model
    ) == (14, 3)
