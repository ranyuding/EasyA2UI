"""Exercise pure routing, original menu isolation and counted compiler calls."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from six_arms import commercial_skeleton_census as census
from six_arms.dev10_skeleton_policy import select


class PolicyTests(unittest.TestCase):
    def test_selector_requires_exact_wire_and_consistent_choice(self):
        historical = [{"arm": "L5b", "messages": b"first,second", "id": "first"}]
        self.assertEqual(
            select("L5b", ["first", "second"], b"second,first", historical)[1],
            "unobserved",
        )
        self.assertEqual(
            select("L5c", ["first", "second"], b"first,second", historical)[:2],
            ("first", "exact_replay"),
        )
        historical.append({"arm": "L5c", "messages": b"first,second", "id": "second"})
        self.assertEqual(
            select("L5c", ["first", "second"], b"first,second", historical)[1],
            "unobserved",
        )
        self.assertEqual(select("L5c", ["second"], b"", []), ("second", "sole", None))
        self.assertEqual(select("L5b", ["second"], b"", [])[1], "unobserved")

    def test_failed_default_still_uses_its_own_variant_with_another_success(self):
        first = {"id": "a", "commercial_rows": []}
        second = {"id": "b", "commercial_rows": []}
        alt = dict(second, variant_id="compact", commercial_rows=[["content"]])
        catalog = SimpleNamespace(_compiler=lambda: lambda: b"native")

        def trial(_, __, option):
            catalog._compiler()()
            raw = b"{}\n"
            ok = option is not second
            return {
                "errors": [] if ok else ["capacity"],
                "warnings": [],
                "fidelity": {"all_handlers_exact": True},
            }, raw

        modules = {
            "catalog14": catalog,
            "commercial_endpoint": SimpleNamespace(trial=trial),
            "packing": SimpleNamespace(options=lambda c, s: [alt]),
            "fidelity": SimpleNamespace(
                check=lambda *args: {
                    "pass": True,
                    "errors": [],
                    "argument_data_missing": [],
                }
            ),
            "pilot": SimpleNamespace(choice_desc=lambda x: {"id": x["id"]}, wire=repr),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(
                census,
                "_default_scope",
                return_value={"errors": [], "missing_arguments": []},
            ),
        ):
            full = census.catalogue([first, second], {}, {})
            picked = census.catalogue([first, second], {}, {}, only="b")
            with self.assertRaisesRegex(ValueError, "Unregistered"):
                census.catalogue([first, second], {}, {}, only="c")
        self.assertEqual(
            [(x["id"], x["selected"]) for x in full],
            [("a", "default"), ("b", "compact")],
        )
        self.assertEqual(full[1]["raw"], picked[0]["raw"])
        self.assertEqual(full[1]["description"], {"id": "b"})
        self.assertEqual(
            [t["compiler_invocations"] for t in picked[0]["trials"]], [1, 1]
        )

    def test_default_slot_audit_rejects_swapped_objects_even_when_text_set_matches(
        self,
    ):
        nodes = {
            "root": {"component": "Column"},
            "left": {"component": "Text", "content": "76%"},
            "right": {"component": "Text", "content": "78%"},
        }
        parents = {"root": None, "left": "root", "right": "root"}
        audit = SimpleNamespace(
            _parse=lambda _: ("root", nodes, list(nodes), parents, {}),
            _ancestors=lambda n, p: [n, p[n]] if p[n] else [n],
            _visible=lambda n: True,
            canonical=repr,
        )
        modules = {
            "artifact_audit": audit,
            "catalog14": SimpleNamespace(value=lambda u: u["text"]),
            "fidelity": SimpleNamespace(expression_atoms=lambda e: [e]),
            "pilot": SimpleNamespace(wire=repr, leaves=lambda tree: [tree]),
        }
        content = {
            "items": [{"id": "f1", "text": "76%"}, {"id": "f2", "text": "78%"}],
            "actions": [],
        }
        option = {
            "slots": [{"tree": {"ref": "f1"}}, {"tree": {"ref": "f2"}}],
            "commercial_rows": [["root", "Layout", {}, ["left", "right"]]],
        }
        with patch.dict(sys.modules, modules):

            def observed():
                return census._default_scope(
                    content, {"sample_data": {}}, option, [{}, {}, {}]
                )["errors"]

            self.assertEqual(observed(), [])
            nodes["left"]["content"], nodes["right"]["content"] = "78%", "76%"
            self.assertIn("visible_slot_content", observed())


if __name__ == "__main__":
    unittest.main()
