"""Synthetic projections exercise the public representation and the original type checker."""

import unittest

from six_arms.harness_v2 import program_stages
from six_arms.packing_projection.audit import check_types, projection


class TestProjection(unittest.TestCase):
    def setUp(self):
        self.content = {
            "title": "Bench",
            "items": [
                {
                    "id": "speed",
                    "text": "26",
                    "label": "Speed",
                    "unit": "rpm",
                    "role": "primary",
                },
                {"id": "fluid", "text": "Oil"},
                {"id": "level", "text": "Full"},
            ],
            "actions": [],
        }
        self.option = {
            "title_component": "heading",
            "actions": {},
            "atomic_groups": [
                {"facts": [x["id"]], "components": [x["id"]]}
                for x in self.content["items"]
            ],
        }
        self.nodes = [
            {
                "id": "shell",
                "component": "Column",
                "children": ["heading", "speed", "fluid", "level"],
            },
            *[
                {"id": key, "component": "Text", "content": key}
                for key in ["heading", "speed", "fluid", "level"]
            ],
        ]

    def project(self):
        return projection(
            self.option,
            [{}, {"updateComponents": {"root": "shell", "components": self.nodes}}],
            self.content,
        )

    def test_atomic_projection_fits_original_grammar(self):
        tree, reasons = self.project()
        self.assertEqual(reasons, {})
        self.assertEqual(
            [n["ref"] for n in tree["root"]["children"]],
            ["title", "speed", "fluid", "level"],
        )
        check_types(program_stages, tree, self.content)
        index, _ = program_stages._index(self.content)
        self.assertEqual(
            program_stages._leaf_text({"kind": "text", "ref": "speed"}, index),
            "Speed 26rpm",
        )

    def test_native_caption_and_joined_properties_block_exact_transfer(self):
        self.nodes[0]["children"] = ["heading", "speed", "record"]
        self.nodes[2:] = [
            {"id": "speed", "component": "Column", "children": ["caption", "reading"]},
            {"id": "caption", "component": "Text", "content": "Speed"},
            {"id": "reading", "component": "Text", "content": "26rpm"},
            {"id": "record", "component": "Text", "content": "Oil Full"},
        ]
        self.option["atomic_groups"][1:] = [
            {"facts": ["fluid", "level"], "components": ["record"]}
        ]
        tree, reasons = self.project()
        self.assertEqual(
            reasons,
            {
                "one_ref_needs_separate_text_leaves": 1,
                "multiple_refs_need_one_text_leaf": 1,
            },
        )
        check_types(program_stages, tree, self.content)
        details = tree["root"]["children"][-1]
        self.assertEqual(details["kind"], "row")
        self.assertEqual([v["ref"] for v in details["children"]], ["fluid", "level"])

    def test_disjoint_hosts_cannot_swallow_unassigned_text(self):
        self.option["atomic_groups"][0]["components"] = ["speed", "level"]
        with self.assertRaisesRegex(ValueError, "Unassigned text"):
            self.project()
