import tempfile
import unittest
from pathlib import Path

from six_arms.packing_projection.dev8_native_frames import (
    anchored_image,
    expected_lines,
    text_key,
)


class NativeFrameTests(unittest.TestCase):
    def test_reading_preserves_explicit_label_and_unit(self):
        content = {
            "title": "Card",
            "items": [
                {"text": "7", "label": "days", "unit": "d"},
                {"text": "68%", "unit": "%"},
            ],
            "actions": [{"label": "Open"}],
        }
        self.assertEqual(expected_lines(content), ["Card", "days 7d", "68%", "Open"])
        self.assertEqual(text_key("今\n日"), text_key("今日"))
        self.assertNotEqual(text_key("今…"), text_key("今日"))

    def test_rejects_card_from_another_window_or_crop(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            Image.new("RGB", (8, 8), "navy").save(p / "screen.jpeg")
            with Image.open(p / "screen.jpeg") as src:
                src.crop((1, 1, 5, 5)).save(p / "card.png")
            rec = {
                "screen_px": [8, 8],
                "terminal": {"cropPx": {"left": 1, "top": 1, "width": 4, "height": 4}},
                "foreground": {"windowId": "1"},
            }
            attr = {
                "id": "a2ui_capture_root",
                "bounds": "[1,1][5,5]",
                "origBounds": "[1,1][5,5]",
                "hostWindowId": "1",
            }
            tree = {"attributes": attr, "children": []}
            self.assertEqual(anchored_image(p, rec, tree), (1, 1, 5, 5))
            attr["hostWindowId"] = "2"
            with self.assertRaisesRegex(ValueError, "another frame"):
                anchored_image(p, rec, tree)
            attr["hostWindowId"] = "1"
            Image.new("RGB", (4, 4), "red").save(p / "card.png")
            with self.assertRaisesRegex(ValueError, "crop differs"):
                anchored_image(p, rec, tree)


if __name__ == "__main__":
    unittest.main()
