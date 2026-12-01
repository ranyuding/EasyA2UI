from copy import deepcopy
from pathlib import Path

import pytest
from portable_layout_smoke import smoke_fonts


@pytest.fixture
def peers(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import titled_peer_content

    return titled_peer_content


def content():
    return {
        "size": "2x2",
        "title": "Ready",
        "items": [
            {
                "id": "v",
                "role": "primary",
                "entity": "probe",
                "text": "4",
                "path": "/v",
            },
            {"id": "s", "role": "primary", "entity": "state", "text": "Ready"},
        ],
        "actions": [],
    }


def test_each_candidate_passes_fidelity_with_a_distinct_title_and_same_text(
    peers, monkeypatch
):
    from six_arms import emit_fidelity

    plan = content()
    program = peers.menus.stage
    measure_path = Path(__file__).with_name("reference_text_measure.py")
    monkeypatch.setattr(program, "MEASURE_FILE", measure_path)
    measure = program._module("measure", measure_path).TextMeasure(*smoke_fonts())
    monkeypatch.setattr(program, "_measure", lambda: measure)
    source = {"candidate_actions": [], "sample_data": {"v": 4}}

    def verify(tree):
        geo = program.program_geometry(tree, plan)
        theme = program.program_theme(geo, plan)
        native = program.program_emit(theme, plan, source)
        return emit_fidelity.audit(plan, theme, native, source), native

    ambiguous, _ = verify(program.program_route(plan))
    assert any(
        f["dimension"] == "order" and f["issue"] == "unknown"
        for f in ambiguous["findings"]
    )
    options = peers.extend_menu([], plan)
    assert [o["id"] for o in options] == [
        "S-title-stacked-peers",
        "S-title-inline-peers",
    ]
    for option in options:
        audit, native = verify(option["tree"])
        assert audit["status"] == "matched"
        texts = [
            c
            for c in native[1]["updateComponents"]["components"]
            if c["component"] == "Text"
        ]
        assert [(c["content"], c["styles"]["fontSize"]) for c in texts] == [
            ("Ready", 12),
            ({"path": "/v"}, 20),
            ("Ready", 20),
        ]


def test_grouping_respects_plan_order_and_never_tests_string_equality(peers):
    plan = content()
    plan["title"] = "A completely different header"
    plan["items"].insert(1, {**plan["items"][0], "id": "other", "path": "/other"})
    original = deepcopy(plan)
    original_menu = [{"id": "prior", "tree": peers.menus.stage.program_route(plan)}]
    menu = peers.extend_menu(original_menu, plan)
    assert [op["id"] for op in menu] == ["prior", "S-title-stacked-peers"]
    assert menu[0] is original_menu[0]
    base_children = original_menu[0]["tree"]["root"]["children"]
    header, body = menu[1]["tree"]["root"]["children"]
    assert header == base_children[0]
    assert body["children"] == base_children[1:]
    assert peers.menus.leaf_sequence(body) == [
        ("text", "v"),
        ("text", "other"),
        ("text", "s"),
    ]
    assert peers.extend_menu(menu, plan) == menu and plan == original


def test_long_value_can_use_full_width_and_is_never_shortened(peers):
    plan = content()
    plan["items"][0]["text"] = "Substantial reading"
    options = peers.extend_menu([], plan)
    assert [o["id"] for o in options] == ["S-title-stacked-peers"]
    assert peers.menus.leaf_sequence(options[0]["tree"]["root"]) == [
        ("text", "title"),
        ("text", "v"),
        ("text", "s"),
    ]


@pytest.mark.parametrize(
    "case", ["mixed_roles", "absent_owner", "one_owner", "action", "no_title", "wide"]
)
def test_nonpeers_and_other_layouts_retain_their_menu(peers, case):
    plan = content()
    if case == "mixed_roles":
        plan["items"][1]["role"] = "support"
    elif case == "absent_owner":
        plan["items"][1]["entity"] = " "
    elif case == "one_owner":
        plan["items"][1]["entity"] = plan["items"][0]["entity"]
    elif case == "action":
        plan["actions"] = [{"id": "start", "label": "Start", "entity": "probe"}]
    elif case == "no_title":
        plan["title"] = ""
    else:
        plan["size"] = "2x4"
    prior = []
    assert peers.extend_menu(prior, plan) is prior
