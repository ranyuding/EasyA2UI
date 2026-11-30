"""Offline semantic fixtures. The small fixture expander does not measure geometry."""

import copy
import unittest

from six_arms.portable_packing import options
from six_arms.portable_packing_fidelity import check


def fixture(peers=False):
    items = [
        {
            "id": "speed",
            "entity": "spindle",
            "role": "primary",
            "label": "Speed",
            "text": "26",
            "unit": "rpm",
            "path": "/spindle/rate",
        },
        {
            "id": "fluid",
            "entity": "reservoir",
            "role": "support",
            "label": "Fluid",
            "text": "Oil",
            "path": "/tank/fluid",
        },
        {
            "id": "level",
            "entity": "reservoir",
            "role": "support",
            "label": "Level",
            "text": "Full",
            "path": "/tank/level",
        },
    ]
    content = {"size": "2x2", "title": "Bench", "items": items, "actions": []}
    source = {
        "sample_data": {
            "spindle": {"rate": 26},
            "tank": {"fluid": "Oil", "level": "Full"},
        }
    }
    eligible = [{"id": "S-title-dual-content", "commercial_rows": []}]
    if peers:
        items.insert(
            1,
            {
                "id": "load",
                "entity": "spindle",
                "role": "primary",
                "label": "Load",
                "text": "45",
                "unit": "%",
                "path": "/spindle/load",
            },
        )
        source["sample_data"]["spindle"]["load"] = 45
        action = {"event": "openPanel", "payload": {"station": "${/station/code}"}}
        source["action_handlers"] = {"open": action}
        content["actions"] = [{"id": "open", "label": "Inspect", "entity": "spindle"}]
        eligible = [
            {
                "id": "S-title-content-action",
                "commercial_rows": [
                    ["button", "PillButton", {"label": "Inspect", "onClick": [action]}]
                ],
            }
        ]
    return content, source, eligible


def synthetic_native(candidate, source):
    nodes = []
    for row in candidate["commercial_rows"]:
        if len(row) == 2:
            continue
        nid, kind, props = row[:3]
        if kind in {"Layout", "Group"}:
            nodes.append({"id": nid, "component": "Column", "children": row[3]})
        elif kind == "PillButton":
            nodes.append({"id": nid, "component": "Button", **props})
        elif kind == "SingleLineTitle":
            nodes.append({"id": nid, "component": "Text", "content": props["title"]})
        elif kind == "EmphasisText":
            children = []
            for field in ("mainText", "secondaryText"):
                if field in props:
                    child = nid + "_" + field
                    children.append(child)
                    nodes.append(
                        {"id": child, "component": "Text", "content": props[field]}
                    )
            nodes.append({"id": nid, "component": "Column", "children": children})
        elif kind == "SecondaryBody":
            children = []
            for index, item in enumerate(props["items"]):
                child = f"{nid}_item{index}"
                children.append(child)
                nodes.append(
                    {"id": child, "component": "Text", "content": item["value"]}
                )
            nodes.append({"id": nid, "component": "Column", "children": children})
        else:
            raise AssertionError(kind)
    return [
        {
            "version": "v0.9",
            "createSurface": {
                "surfaceId": "fixture",
                "catalogId": "ohos.a2ui.extended.catalog.form",
            },
        },
        {
            "version": "v0.9",
            "updateComponents": {
                "surfaceId": "fixture",
                "root": "root",
                "components": nodes,
            },
        },
        {
            "version": "v0.9",
            "updateDataModel": {
                "surfaceId": "fixture",
                "path": "/",
                "value": copy.deepcopy(source["sample_data"]),
            },
        },
    ]


def node(native, ident):
    return next(
        n for n in native[1]["updateComponents"]["components"] if n["id"] == ident
    )


class PortablePackingTest(unittest.TestCase):
    def test_eligibility_and_split_metric(self):
        c, s, menu = fixture()
        self.assertEqual(options(c, s, []), [])
        [o] = options(c, s, menu)
        n = synthetic_native(o, s)
        r = check(c, s, o, n)
        self.assertTrue(r["pass"], r["errors"])
        self.assertTrue(r["primary_support_scopes_verified"])
        self.assertEqual(o["atomic_groups"][0]["components"], ["metric_label", "hero"])
        node(n, "hero_mainText")["content"] = "26rpm"
        self.assertFalse(check(c, s, o, n)["pass"])
        c["size"] = "2x4"
        self.assertEqual(options(c, s, menu), [])

    def test_owner_role_and_record_boundaries(self):
        c, s, menu = fixture(peers=True)
        self.assertEqual(len(options(c, s, menu)), 2)
        for change in (
            {"entity": "other"},
            {"role": "detail"},
            {"path": "/other/level"},
        ):
            modified = copy.deepcopy(c)
            modified["items"][-1].update(change)
            snapshot = copy.deepcopy(s)
            snapshot["sample_data"]["other"] = {"level": "Full"}
            result = options(modified, snapshot, menu)
            self.assertEqual(
                [o["variant_id"] for o in result], ["peer-values-separate"]
            )

    def test_joined_record_and_missing_handler_input(self):
        c, s, menu = fixture(peers=True)
        joined = options(c, s, menu)[1]
        n = synthetic_native(joined, s)
        r = check(c, s, joined, n)
        self.assertTrue(r["pass"], r["errors"])
        self.assertEqual(r["argument_data_missing"], ["/station/code"])
        self.assertFalse(r["action_arguments_ready"])
        changed_content = copy.deepcopy(c)
        changed_content["items"][-1]["entity"] = "other"
        self.assertFalse(check(changed_content, s, joined, n)["pass"])
        s["sample_data"]["station"] = {"code": "west"}
        self.assertFalse(check(c, s, joined, n)["pass"])
        new = options(c, s, menu)[1]
        new_native = synthetic_native(new, s)
        self.assertTrue(check(c, s, new, new_native)["action_arguments_ready"])
        self.assertEqual(n[:2], new_native[:2])
        node(new_native, "button")["onClick"] = []
        self.assertFalse(check(c, s, new, new_native)["pass"])

    def test_mutated_labels_visibility_multiplicity_and_unit(self):
        c, s, menu = fixture()
        [o] = options(c, s, menu)
        for ident, props in [
            ("metric_label_mainText", {"content": "Load"}),
            ("details", {"styles": {"opacity": 0}}),
            ("hero_mainText", {"content": "{{ ${/spindle/rate} + 'kW' }}"}),
            ("details", {"children": ["details_item0", "details_item0"]}),
        ]:
            n = synthetic_native(o, s)
            node(n, ident).update(props)
            self.assertFalse(check(c, s, o, n)["pass"])
        n = synthetic_native(o, s)
        node(n, "root")["children"] = ["title", "details", "primary"]
        # Changing the candidate's declared primary and support assignments also
        # moves its facts outside their designated Compact regions.
        altered = copy.deepcopy(o)
        altered["commercial_rows"][0][3] = ["title", "details", "primary"]
        self.assertFalse(check(c, s, altered, n)["pass"])


if __name__ == "__main__":
    unittest.main()
