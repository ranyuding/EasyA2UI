from collections import Counter

from six_arms import format_ablation
from six_arms import t08_paired_format as study
from six_arms.harness_v2 import model_stages as model


def test_adjacent_pairs_randomize_order_and_balance_within_size():
    sizes = {str(i): "2x2" if i < 4 else "2x4" for i in range(8)}
    order = study.balanced_order(sizes)
    assert order == study.balanced_order(dict(reversed(list(sizes.items()))))
    assert {row["task"] for row in order} == sizes.keys()
    assert all(set(row["arms"]) == set(study.ARMS) for row in order)
    assert Counter((sizes[row["task"]], row["arms"][0]) for row in order) == {
        (size, arm): 2 for size in set(sizes.values()) for arm in study.ARMS
    }


def test_shape_counts_model_written_values_and_explicit_properties():
    sample = '节点 "root" Text\ncontent = {"path":"/food"}\n样值 = {"food":"饭"}'
    assert format_ablation.compile_text(sample)[2]["updateDataModel"]["value"] == {
        "food": "饭"
    }
    assert study.assignment_shape(sample, model) == (4, 1)


def test_paired_summary_keeps_failed_delivery_out_of_pass_denominator():
    def reply(task, arm, read, passed):
        return {
            "task": task,
            "arm": arm,
            "provider_completed": read,
            "ledger": {
                "receipt": {
                    "request_id": f"test-{task}-{arm}" if read else None,
                    "physical_attempts": int(read),
                    "http_ms": 1 if arm == "direct" else 3,
                    "usage": dict(
                        zip(study.TOKEN_FIELDS, [5, 3, 8, 2, 3], strict=True)
                    ),
                }
            },
            "evaluation": {
                "status": "accepted" if passed else "geometry_unresolved",
                "exit": {"status": "no_change"},
                "first_native": None,
            },
            "format": {"format_decoded": read, "compile_ms": None, "wire_shape": None},
            "live_execution_ms": 8,
        }

    rows = [
        reply("a", "direct", True, False),
        reply("a", "controlled_text", True, True),
        reply("b", "direct", False, False),
    ]
    result = study.summarize(rows, planned=2)
    assert result["paired_final_technical"] == {
        "both_pass": 0,
        "controlled_text_only": 1,
        "direct_only": 0,
        "both_fail": 0,
    }
    assert result["unpaired"] == 1
    assert result["provider_intents"] == 3
    assert result["known_physical_attempts"] == 2
    assert result["paired_controlled_minus_direct"]["http_ms"] == {
        "pairs": 1,
        "median": 2,
    }
