"""Offline confirmation-route fixtures with real program stages and reference fonts."""

from copy import deepcopy

import pytest
from six_arms.fair_confirmation.acceptance import Requirements
from six_arms.fair_confirmation.paired import summarize
from six_arms.fair_confirmation.runner import (
    ARMS,
    ModelReply,
    TransportUnconfirmed,
    digest,
    execute_case,
    execute_stage,
)
from six_arms.portable_layout_engine import load_engine
from six_arms.portable_layout_smoke import samples


@pytest.fixture(scope="module")
def engine():
    return load_engine()


def fixture_callback(engine, source, content, *, bad_height=False):
    """Script model reply bytes independently of model sampling and transport."""
    structure = engine.program.program_route(content)
    geometry = engine.program.program_geometry(structure, content)
    theme = engine.program.program_theme(geometry, content)
    artifact = engine.program.program_emit(
        theme, content, engine.trial.context_for(source)
    )
    if bad_height:
        artifact[1]["updateComponents"]["components"][1]["styles"]["height"] -= 1
    raw_artifact = engine._native_wire(artifact, "\n").decode()
    replies = {
        "one_shot": raw_artifact,
        "content": engine.trial.signature(content),
        "structure": engine.trial.signature(structure),
        "geometry": engine.trial.signature(geometry),
        "theme": engine.trial.signature(theme),
        "emit": raw_artifact,
    }

    def reply(arm, phase, _messages):
        return ModelReply(
            replies[phase], "fixture", f"{source['size']}/{arm}/{phase}", 1, 1
        )

    return reply


def test_all_six_routes_share_endpoints_but_call_only_their_registered_stages(engine):
    cases = list(samples(engine))
    roster = {}
    outcomes = []
    for source, content in cases:
        content["actions"][0]["entity"] = content["items"][0]["entity"]
        size = source["size"]
        roster[size] = {"group": size, "source_sha256": digest(source)}
        reply = fixture_callback(engine, source, content)
        for arm in ARMS:
            result = execute_case(engine, arm, source, reply)
            assert result["first_technical"] is result["final_technical"] is True, (
                result
            )
            outcomes.append((size, result))
    table = summarize(roster, outcomes)
    assert [row["model_intents"] for row in table["arms"].values()] == [
        2,
        10,
        8,
        6,
        4,
        2,
    ]
    assert table["adjacent"]["L5/L6"]["final_technical"]["right_minus_left"] == [0, 0]
    assert table["adjacent"]["L5/L6"]["final_delivery"]["fully_determined"] == 0


def test_technical_failure_repair_and_transport_keep_distinct_denominators(engine):
    source, content = next(samples(engine))
    bad = execute_case(
        engine, "L1", source, fixture_callback(engine, source, content, bad_height=True)
    )
    assert bad["first_technical"] is False
    assert bad["first_native"] is not None
    assert bad["exit"]["before"]
    assert len(bad["exit"]["rounds"]) <= 2

    def missing_reply(*_):
        raise TransportUnconfirmed()

    missing = execute_case(engine, "L2", source, missing_reply)
    assert missing["status"] == "transport_unconfirmed"
    assert missing["stages"][0]["model_intents"] == 1
    assert "provider_receipt" not in missing["stages"][0]
    assert missing["first_technical"] is missing["final_technical"] is None
    table = summarize(
        {"demo": {"group": "one", "source_sha256": digest(source)}},
        [("demo", bad), ("demo", missing)],
    )
    assert table["adjacent"]["L1/L2"]["first_technical"]["right_minus_left"] == [0, 1]
    assert table["arms"]["L3"]["status"] == {"unexecuted": 1}


def test_structure_gets_same_projection_and_cannot_see_unselected_source(engine):
    source, content = next(samples(engine))
    extra = deepcopy(source)
    extra["query"] += " Extra unselected candidate."
    extra["candidate_paths"].append("/sensor/unused")
    extra["sample_data"]["sensor"]["unused"] = 99
    reply = fixture_callback(engine, source, content)
    original = execute_stage(engine, "L5", "structure", source, reply, content=content)
    added = execute_stage(engine, "L5", "structure", extra, reply, content=content)
    program = execute_stage(engine, "L6", "structure", extra, reply, content=content)
    assert original[1]["prompt_sha256"] == added[1]["prompt_sha256"]
    assert original[1]["stage_input_sha256"] == program[1]["stage_input_sha256"]


def test_nonadjacent_entity_facts_and_owned_actions_share_one_container(engine):
    source, content = list(samples(engine))[1]
    north, south = content["items"]
    supporting = {**north, "id": "ref3", "role": "supporting"}
    content["items"] = [north, south, supporting]
    content["actions"][0]["entity"] = north["entity"]
    artifact, receipt = execute_stage(
        engine, "L6", "structure", source, None, content=content
    )
    assert receipt["status"] == "parsed"
    first = artifact["root"]["children"][1]["children"][0]
    assert [node["ref"] for node in first["children"]] == [north["id"], "ref3", "a1"]
    assert artifact["root"]["children"][1]["children"][1]["ref"] == south["id"]


def test_independent_requirements_do_not_block_or_steer_the_generation(engine):
    source, content = next(samples(engine))
    source["candidate_paths"].append("/sensor/unselected")
    source["sample_data"]["sensor"]["unselected"] = 42
    result = execute_case(
        engine,
        "L6",
        source,
        fixture_callback(engine, source, content),
        requirements=Requirements(required_bindings=("/sensor/unselected",)),
    )
    assert result["first_technical"] is True
    assert result["stages"][0]["independent_requirements"]["status"] == "fail"
    assert result["stages"][-1]["stage"] == "emit"


def test_incorrect_pairing_is_rejected_before_statistics(engine):
    source, content = next(samples(engine))
    row = execute_case(engine, "L6", source, fixture_callback(engine, source, content))
    roster = {"a": {"group": "one", "source_sha256": digest(source)}}
    with pytest.raises(ValueError, match="duplicate seat"):
        summarize(roster, [("a", row), ("a", row)])
    with pytest.raises(ValueError, match="source differs"):
        summarize({"a": {**roster["a"], "source_sha256": "wrong"}}, [("a", row)])
