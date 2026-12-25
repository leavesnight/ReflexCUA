import asyncio
import os
import tempfile
from io import BytesIO
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import Mock

from PIL import Image
from playwright.async_api import async_playwright

from core.action_chunk import QUOTE, RENAME, Slice, validate
from core.router import Result, Router
from core.timing import History, Schedule
from perception.roi import Region, Vision
from rename import CASES, run


class Planning(IsolatedAsyncioTestCase):
    def test_verified_feedback_is_local_to_goal(self):
        h = History(minimum=2, window=3)
        h.bind(("focus", 1))
        late = [
            {"type": "route_start", "timestamp_ms": 0},
            {"type": "fallback_needed", "low_ms": 400},
            {"type": "candidate", "level": 3, "tile": 2, "elapsed_ms": 250},
            {"type": "outcome", "level": 3, "result": "success"},
            {"type": "handback", "timestamp_ms": 445},
        ]
        early = [
            late[0],
            {"type": "outcome", "level": 1, "result": "success"},
            late[-1],
        ]

        def mode():
            return h.schedule(verified=True, reversible=True)

        for _ in range(2):
            h.feedback(late, verified=True)
        self.assertEqual(mode().delay_ms, 150)
        h.feedback(early, verified=True)
        h.feedback(early, verified=True)
        self.assertEqual(mode().mode, "after_miss")
        h.feedback(early, verified=True)
        self.assertEqual(mode().reason, "low rate")
        h.bind(("focus", 2))
        self.assertEqual(mode().reason, "cold")
        h.feedback(late, verified=True)
        h.feedback(late, verified=False)
        self.assertEqual(len(h.samples), 0)
        with self.assertRaises(ValueError):
            h.feedback(late + [{"type": "interrupt"}], verified=True)

    def test_authorization(self):
        for action in (Slice(0, "type", "终稿"), Slice(0, "hotkey", "F2")):
            validate([action], RENAME)
            with self.assertRaises(ValueError):
                validate([action], QUOTE)
        for value in ("123", "任意文本", "终稿\n"):
            with self.assertRaises(ValueError):
                validate([Slice(0, "type", value)], RENAME)

    def test_schedule(self):
        history = History(minimum=3, window=5)

        def check():
            return history.schedule(verified=True, reversible=True)

        self.assertEqual(check().mode, "serial")
        for p in [70, 400, 150]:
            history.add(600, p, True)
        self.assertEqual(check(), Schedule("parallel", 200, "high rate"))
        self.assertEqual(
            history.schedule(verified=True, reversible=False).mode, "serial"
        )
        self.assertEqual(
            history.schedule(verified=True, reversible=True, capacity=False).mode,
            "serial",
        )
        history.add(500, 12, False)
        history.add(500, 12, False)
        self.assertEqual(check().mode, "after_miss")
        history.add(500, 12, False)
        history.add(500, 12, False)
        self.assertEqual(check().mode, "serial")

    async def test_delayed(self):
        calls = []

        def gen(i):
            async def planner(scene, excluded):
                calls.append(i)
                return i

            return planner

        async def inspect():
            return "ready"

        async def commit(level, tile):
            return Result.MISS if level < 3 else Result.OK

        planners = {i: gen(i) for i in (1, 2, 3)}
        r = Router(Mock(), planners)
        self.assertEqual(
            await asyncio.wait_for(
                r.route(
                    "ready",
                    inspect,
                    commit,
                    retry_safe=True,
                    speculate=Schedule("parallel", 60000),
                ),
                1,
            ),
            3,
        )
        self.assertEqual(calls, [1, 2, 3])
        calls.clear()
        r = Router(Mock(), planners, preplan_ttl_s=0)
        await r.route(
            "ready", inspect, commit, retry_safe=True, speculate=Schedule("after_miss")
        )
        self.assertEqual(calls, [1, 3, 2, 3])

    def test_roi(self):
        img = Image.new("RGB", (96, 64))

        def capture():
            raw = BytesIO()
            img.save(raw, format="PNG")
            return Vision(raw.getvalue(), 1)

        previous = capture()
        img.putpixel((20, 40), (255, 255, 255))
        current = capture()
        region = Region(20, 40, 10, 20)
        self.assertEqual(current.observe_diff(previous), (20, 40, 21, 41))
        self.assertIsNone(current.observe_diff(previous, ignore=[region]))
        self.assertEqual(current.observe_roi(region).size, (10, 20))
        self.assertEqual(
            region.project(1000, 1000, img.size), (1000 * 29 / 95, 1000 * 59 / 63)
        )
        with self.assertRaises(ValueError):
            current.observe_roi(Region(0, 41, 1, 24))


@skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "opt-in offline Chromium")
class RenameGUI(IsolatedAsyncioTestCase):
    async def test_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    for i, case in enumerate(CASES):
                        with self.subTest(case=case):
                            outcome = await run(
                                browser,
                                Path(tmp) / case,
                                case,
                                i,
                                speculate=i % 2 == 0 and case != "direct",
                                video=False,
                            )
                            self.assertTrue(outcome["passed"], outcome)
                finally:
                    await browser.close()
