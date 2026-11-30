import itertools
import json

import pytest

if __package__:
    from . import formal_additional_entry_evidence as evidence
else:
    import formal_additional_entry_evidence as evidence


def native(*nodes):
    rows = [
        {"createSurface": {"surfaceId": "s", "catalogId": "catalog"}},
        {
            "updateComponents": {
                "surfaceId": "s",
                "root": "r",
                "components": list(nodes),
            }
        },
        {"updateDataModel": {"surfaceId": "s", "value": {}, "path": "/"}},
    ]
    return b"\n".join(json.dumps({**row, "version": "v0.9"}).encode() for row in rows)


def test_an_unrecorded_or_unrecognized_entry_cannot_be_counted_as_absent():
    plain = {"id": "r", "component": "Text", "content": "A"}
    for node in (
        {**plain, "onTap": {}},
        {**plain, "styles": {"onClick": {}}},
        {**plain, "component": "Link"},
        {**plain, "component": "Button"},
    ):
        assert not evidence.accounts_for_entries(
            native(node), [], "required_entry_absent"
        )
    assert evidence.accounts_for_entries(native(plain), [], "required_entry_absent")


def test_both_requested_routes_must_have_their_own_receipt():
    payload = {"call": "clickToDeeplink", "args": {"intentName": "Music"}}
    nodes = [{"id": i, "component": "Button", "onClick": [payload]} for i in ("a", "b")]
    observed = [
        {"target_id": n["id"], "payload": payload, "request_scope": "explicit_open"}
        for n in nodes
    ]
    assert evidence.accounts_for_entries(native(*nodes), observed, "explicit_open")
    assert not evidence.accounts_for_entries(
        native(*nodes), observed[:1], "explicit_open"
    )
    observed[1]["request_scope"] = "unknown"
    assert not evidence.accounts_for_entries(native(*nodes), observed, "explicit_open")


def test_known_sleep_navigation_is_distinct_from_alarm_setup():
    clock = {"call": "clickToDeeplink", "args": {"intentName": "Clock"}}
    sleep = {
        "call": "clickToDeeplink",
        "args": {
            "intentName": "Health",
            "uri": "huaweischeme://healthapp/router/sleepDetail",
        },
    }
    nodes = [
        {"id": i, "component": "Button", "onClick": [p]}
        for i, p in (("a", clock), ("b", sleep))
    ]
    observed = [
        {"target_id": "a", "payload": clock, "request_scope": evidence.CONDITIONAL},
        {"target_id": "b", "payload": sleep, "request_scope": "other"},
    ]
    assert evidence.accounts_for_entries(native(*nodes), observed, evidence.CONDITIONAL)
    sleep["args"]["uri"] = "unidentified-route"
    assert not evidence.accounts_for_entries(
        native(*nodes), observed, evidence.CONDITIONAL
    )


def test_duplicate_and_unresolved_evidence_do_not_add_vetoes():
    tasks = {"a", "b", "c"}
    phase = "raw_first"
    states = dict.fromkeys(
        itertools.product(tasks, evidence.entries.ARMS, [phase]), "unknown"
    )
    states["a", "L6", phase] = "fail"
    entries = {
        ("a", "L6"): "explicit_open",
        ("b", "L5"): evidence.CONDITIONAL,
        ("b", "L6"): "required_entry_absent",
        ("c", "L5"): "explicit_open",
    }
    r = evidence.reconcile(states, tasks, phase, entries, {("c", "L5")})
    assert r["already_counted_by_scope"] == {"explicit_open": 1}
    assert r["direct"]["total"] == {"pass": 0, "fail": 2, "unknown": 16}
    assert r["including_failed_prerequisite"]["total"]["fail"] == 3
    assert r["including_failed_prerequisite"]["additional_tasks"] == 1
    states["b", "L5", phase] = "pass"
    with pytest.raises(ValueError, match="contradicts"):
        evidence.reconcile(states, tasks, phase, entries, set())


def test_public_counts_for_both_checkpoints_and_cohorts():
    cohorts = json.loads(evidence.TABLE.read_bytes())["cohorts"]
    for size, phase in itertools.product((217, 219), evidence.entries.POINTS):
        row = cohorts[f"{size}/{phase}"]
        assert row["already_counted_by_scope"] == {"explicit_open": 6}
        assert row["unresolved_additional_routes"] == 0
        for k, additional, tasks in (
            ("direct", 7, 5),
            ("including_failed_prerequisite", 11, 9),
        ):
            s = row[k]
            assert (
                s["additional_seats"] == additional and s["additional_tasks"] == tasks
            )
            assert sum(s["total"].values()) == size * 6
            assert s["total"]["fail"] == (366 if size == 219 else 365) + additional
            assert s["total"]["pass"] == 0
            assert s["arms"]["L6"]["fail"] == 114
            assert s["arms"]["L5"]["fail"] == (81 if k == "direct" else 85)
