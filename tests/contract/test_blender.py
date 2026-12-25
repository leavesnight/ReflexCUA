import os
import sys
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless

from PIL import Image, ImageDraw

from blender_task import run
from recorder.dataset import examples
from tasks.blender.verify import front, measure


class Blender(IsolatedAsyncioTestCase):
    def test_visual_negative(self):
        screen = Image.new("RGB", (1280, 800))
        ImageDraw.Draw(screen).rectangle((487, 346, 569, 428), outline="#ff9f42")
        self.assertTrue(front(screen))
        screens = dict.fromkeys(
            ("front", "orbit", "restored", "scaled", "undone"), screen
        )
        self.assertFalse(measure(screens)["verified"])
        screens["restored"] = Image.new("RGB", screen.size)
        with self.assertRaises(ValueError):
            measure(screens)

    @skipUnless(
        sys.platform == "linux" and os.getenv("REFLEX_BLENDER"),
        "isolated Blender 3.6 on Xvfb",
    )
    async def test_orbit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = await run(root, Path(os.environ["REFLEX_BLENDER"]), 0.3)
            self.assertTrue(result["passed"])
            self.assertEqual(result["stale_dispatches"], 0)
            self.assertTrue(result["released"])
            _, samples, excluded = examples(root)
            self.assertEqual(excluded, 1)
            self.assertIn(result["mask"], [s["label"]["mask"] for s in samples])
