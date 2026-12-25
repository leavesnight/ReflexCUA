import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, skipUnless

from blender_stretch import gesture, run
from core.action_chunk import POINTER, Slice, validate
from recorder.dataset import examples
from recorder.evidence import read_episode
from tasks.blender.stretch import measure, projection


class Stretch(IsolatedAsyncioTestCase):
    def test_no_keys_or_other_projection(self):
        validate(gesture(850), POINTER)
        for block in ([Slice(0, "hotkey", "Enter")], [Slice(0, "type", "1")]):
            with self.assertRaises(ValueError):
                validate(block, POINTER)
        s = {
            "view": "front",
            "select": True,
            "scale": False,
            "box": (453, 335, 148, 81),
        }
        self.assertTrue(projection(s, "front", long=True))
        self.assertFalse(projection(s, "side", long=True))
        for overrides in (
            {"scale": True},
            {"box": (486, 335, 81, 81)},
            {"box": (310, 335, 445, 81)},
            {"select": False},
        ):
            self.assertFalse(projection({**s, **overrides}, "front", long=True))

    @skipUnless(
        sys.platform == "win32" and os.getenv("REFLEX_BLENDER"),
        "private Windows desktop with Blender 5.2",
    )
    async def test_three_projections(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = await run(root, Path(os.environ["REFLEX_BLENDER"]))
            self.assertTrue(result["passed"])
            self.assertEqual(result["drag_count"], 1)
            self.assertEqual(result["cancelled_slices"], 10)
            self.assertEqual(result["stale_dispatches"], 0)
            self.assertFalse(examples(root)[1])
            _, rows, _ = read_episode(root)
            shots = [m for m in rows if m["type"] == "projection"]
            shots[-1]["frame_id"] = shots[-2]["frame_id"]
            with self.assertRaises(ValueError):
                measure(root, rows)
