import json
import os
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless

from playwright.async_api import async_playwright

from collect import collect, replay
from core.action_chunk import CANVAS, Slice, validate
from recorder.demonstration import assess
from recorder.replay import compile_gesture


def pointer(op, seq, x=20):
    return {
        "op": op,
        "seq": seq,
        "timestamp_ms": (seq - 1) * 120,
        "x": x,
        "y": 30,
        "dx": 0,
        "dy": 0,
        "width": 800,
        "height": 360,
        "buttons": int(op != "up"),
    }


class Gestures(IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = [
            pointer("down", 1),
            pointer("move", 2, 70),
            pointer("move", 3),
            pointer("up", 4),
        ]

    def test_provenance(self):
        result, labels = assess(self.rows, source="human")
        self.assertTrue(result["passed"])
        self.assertEqual(labels[1]["held_before"], ["left"])
        self.assertTrue(all(s["source"] == "human" for s in labels))
        with self.assertRaises(ValueError):
            assess(self.rows, source="unknown")
        self.rows[1]["source"] = "human"
        with self.assertRaises(ValueError):
            assess(self.rows, source="agent")

    def test_quarantine(self):
        for rows in [
            self.rows[:-1],
            self.rows[:-1] + [{"seq": 4, "op": "gap", "timestamp_ms": 260}],
        ]:
            result, labels = assess(rows, source="human")
            self.assertFalse(result["passed"])
            self.assertFalse(labels)
        self.rows[2]["x"] = -2
        with self.assertRaises(ValueError):
            compile_gesture(self.rows, (80, 120), source="human")

    def test_scroll_policy(self):
        ok = [Slice(0, "wheel", (0, -120))]
        validate(ok, CANVAS)
        with self.assertRaises(ValueError):
            validate(ok)
        with self.assertRaises(ValueError):
            validate([Slice(0, "wheel", (0, 1201))], CANVAS)

    @skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "offline canvas")
    async def test_capture_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    info = await collect(browser, root, human=False)
                    self.assertTrue(info["passed"])
                    self.assertFalse((root / "human-windows.jsonl").exists())
                    self.assertEqual(info["events"], 10)
                    events = [
                        json.loads(line)
                        for line in (root / "motion.jsonl").read_text().splitlines()
                    ]
                    self.assertEqual(
                        [r["key"] for r in events if r["op"] == "keydown"],
                        ["KeyW", "KeyD"],
                    )
                    self.assertTrue(any(e["op"] == "wheel" for e in events))
                    check = await replay(browser, root, root / "replay")
                    self.assertTrue(check["passed"])
                finally:
                    await browser.close()
