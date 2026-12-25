import copy
import os
import sys
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless

from PIL import Image, ImageDraw

from blender_color import run
from recorder.dataset import examples
from recorder.evidence import read_episode
from recorder.review import episode
from tasks.blender.material import BLUE, SWATCH, click_allowed, measure, state


def scene():
    im = Image.new("RGB", (1280, 800))
    draw = ImageDraw.Draw(im)
    draw.rectangle((426, 285, 630, 489), fill=(48, 47, 192), outline=(254, 160, 40))
    im.putpixel((1218, 660), (26, 24, 231))
    draw.rectangle((990, 32, 1004, 48), fill=(71, 114, 179))
    return im


class Material(IsolatedAsyncioTestCase):
    def test_surface_swatch_disagreement(self):
        im = scene()
        self.assertEqual(state(im)["color"], "blue")
        self.assertTrue(state(im)["selected"])
        im.putpixel((1218, 660), (231, 21, 22))
        self.assertEqual(state(im)["color"], "unknown")
        im = scene()
        im.putpixel((509, 408), (130, 125, 125))
        self.assertEqual(state(im)["color"], "unknown")

    def test_missing_palette_blocks_click(self):
        im = scene()
        self.assertFalse(click_allowed(im, BLUE))
        self.assertFalse(click_allowed(im, SWATCH))
        for pt, value in (
            ((1134, 374), (15, 227, 230)),
            ((1070, 408), (0, 211, 0)),
            ((1190, 471), (210, 0, 231)),
        ):
            im.putpixel(pt, value)
        self.assertTrue(click_allowed(im, BLUE))
        self.assertFalse(click_allowed(im, (1194, 399)))
        im.putpixel((1070, 408), (75, 75, 75))
        self.assertFalse(click_allowed(im, BLUE))

    @skipUnless(
        sys.platform == "linux" and os.getenv("REFLEX_BLENDER"),
        "Blender 3.6 on isolated Xvfb",
    )
    async def test_changes_before_and_after(self):
        for case, red in (("before", 0), ("after", 1)):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = await run(root, Path(os.environ["REFLEX_BLENDER"]), case)
                self.assertEqual(result["red_clicks"], red)
                self.assertEqual(result["blue_clicks"], 1)
                self.assertEqual(result["stale_dispatches"], 0)
                self.assertEqual(episode(root, {})["accepted"], 0)
                self.assertFalse(examples(root)[1])
                _, rows, _ = read_episode(root)
                mutated = copy.deepcopy(rows)
                next(
                    r
                    for r in mutated
                    if r["type"] == "dispatch"
                    and r["op"] == "click"
                    and r["plan_id"] == 2
                )["frame_id"] = 1
                with self.assertRaisesRegex(ValueError, "stale material target"):
                    measure(root, case, mutated)
                for field, value in (("frame_id", 1), ("face_rgb", [0, 0, 0])):
                    mutated = copy.deepcopy(rows)
                    next(
                        m
                        for m in mutated
                        if m["type"] == "material_check" and m["name"] == "resumed"
                    )[field] = value
                    with self.assertRaises(ValueError):
                        measure(root, case, mutated)
