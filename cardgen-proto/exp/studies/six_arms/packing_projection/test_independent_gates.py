import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from six_arms.packing_projection.independent_gates import (
    DifferentRequest,
    frozen_transport,
)


class TestSavedChoice(unittest.TestCase):
    def test_candidate_order_changes_the_sealed_request(self):
        def wire(x):
            return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

        def sha(raw):
            return hashlib.sha256(raw).hexdigest()

        pilot = SimpleNamespace(
            wire=wire,
            sha=sha,
            read=lambda p: json.loads(p.read_bytes()),
            model=SimpleNamespace(_load=json.loads),
        )
        payload = {
            "content": {"title": "Bench"},
            "choices": [{"id": "left"}, {"id": "right"}],
        }
        msgs = [
            {"role": "system", "content": "Choose"},
            {"role": "user", "content": wire(payload)},
        ]
        with tempfile.TemporaryDirectory() as where:
            folder = Path(where)
            request = wire(msgs).encode("utf-8")
            (folder / "messages.json").write_bytes(request)
            (folder / "seal.json").write_text(
                wire({"state": "completed", "messages_sha256": sha(request)})
            )
            (folder / "intent.json").write_text(wire({"messages_sha256": sha(request)}))
            (folder / "call.json").write_text(wire({"http_status": 200}))
            (folder / "response.txt").write_text(wire({"id": "right"}))
            trace = {}
            replay = frozen_transport(pilot, folder, trace)
            self.assertEqual(
                replay(None, "Choose", payload, "pick", {}), {"id": "right"}
            )
            self.assertEqual(trace["replay_messages_sha256"], sha(request))
            for other in (
                {
                    "content": payload["content"],
                    "choices": list(reversed(payload["choices"])),
                },
                {"content": {"title": "Different"}, "choices": payload["choices"]},
            ):
                with self.assertRaises(DifferentRequest):
                    replay(None, "Choose", other, "pick", {})
