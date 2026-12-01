import json
from types import SimpleNamespace

import pytest
from six_arms.matched_geometry_repeats import Draw, Pair, compare, replay


def test_only_the_geometry_wire_can_come_from_the_donor():
    calls = []
    content, tree, source = {"facts": [1]}, {"id": "root"}, {"size": "small"}
    expected = [{"role": "user", "content": "fixed upstream"}]

    def parse(stage, wire, src, selected, upstream):
        assert src is source and selected is content
        assert (
            upstream
            == {"geometry": tree, "theme": "from_reply", "emit": "theme_wire"}[stage]
        )
        calls.append((stage, wire))
        return wire

    engine = SimpleNamespace(
        model=SimpleNamespace(
            build_messages=lambda *args: expected, parse_output=parse
        ),
        _program_wire=lambda stage, *args: stage + "_wire",
        _finish=lambda product, src, run: run.update(status=product),
        STAGE_ERRORS=(ValueError,),
    )
    donor = SimpleNamespace(
        prompt=json.dumps(expected).encode(), wire=b"from_reply", product="from_reply"
    )
    assert replay(engine, source, content, tree, {}, donor)["status"] == "emit_wire"
    assert calls == [
        ("geometry", "from_reply"),
        ("theme", "theme_wire"),
        ("emit", "emit_wire"),
    ]
    donor.prompt = b"[]"
    with pytest.raises(ValueError, match="prompt"):
        replay(engine, source, content, tree, {}, donor)


def test_pairing_keeps_absent_artifacts_and_unresolved_checks_separate():
    statuses = {"raw_first": "missing", "after_common_repair": "fail"}
    changed = {"raw_first": "missing", "after_common_repair": "pass"}
    original = Draw(statuses, "first-wire", None, None, 3, 5)
    donor = Draw(changed, "other-wire", None, "new-artifact", 3.5, 5.5)
    result = compare([Pair("group", original, donor, changed, 1)])
    assert result["raw_first"]["identical_artifact_pairs"] == 0
    assert result["raw_first"]["L4_and_donor_decisions"] == {"missing/missing": 1}
    assert result["after_common_repair"]["L4_fail_to_donor_pass"] == 1
    assert result["after_common_repair"]["L4_pass_to_donor_fail"] == 0
    assert result["timing_ms"]["paired_donor_minus_L4_http_median"] == 0.5
