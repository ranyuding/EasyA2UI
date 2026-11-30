import json

from six_arms.fixed_tree_browser import content_and_tree, summarize


def test_geometry_comparison_preserves_bindings_and_click_targets():
    def card(width=40, path="/count", action="open"):
        packets = [
            {"createSurface": {"surfaceId": "s"}},
            {
                "updateComponents": {
                    "components": [
                        {
                            "component": "Text",
                            "content": {"path": path},
                            "styles": {"width": width},
                        },
                        {"component": "Button", "onClick": action},
                    ]
                }
            },
            {"updateDataModel": {"value": {"count": 1}}},
        ]
        return "\n".join(map(json.dumps, packets))

    original = content_and_tree(card())
    assert original == content_and_tree(card(width=100))
    assert original != content_and_tree(card(path="/another"))
    assert original != content_and_tree(card(action="close"))


def test_paired_denominator_excludes_missing_empty_and_unmeasurable():
    def obs(n, cut=0):
        return {
            "state": "measured",
            "measured_text_nodes": n,
            "clipped_text_nodes": cut,
            "above4_nodes": 0,
            "caller_canvas_differs": False,
        }

    observations = {
        "x": obs(1),
        "y": obs(1, 1),
        "z": obs(0),
        "u": {"state": "unassessed"},
    }
    pairs = [
        {"final": {"model": a, "program": b, "font_comparison": "all_text_sizes_equal"}}
        for a, b in [("x", "y"), (None, "x"), ("z", "x"), ("x", "u")]
    ]
    report = summarize(pairs, observations, "final")
    assert report["emitted_pairs"] == {
        "both": 3,
        "model_only": 0,
        "program_only": 1,
        "neither": 0,
    }
    assert report["both_measured_nonempty"] == 1
    assert (
        report["paired_measured_flags"]["no_either_measured_defect"]["model_only"] == 1
    )
    assert report["by_side"]["program"]["no_either_measured_defect"] == 2
