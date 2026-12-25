import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from core.action_chunk import CANVAS, Slice, pixel, validate
from core.executor import Executor
from recorder.chunk_export import export, replay
from recorder.input_stream import Trace


class Fake:
    def __init__(self):
        self.sent = []
        self.ready = asyncio.Event()

    async def send(self, op, v):
        self.sent.append((op, v))
        self.ready.set()

    async def capture(self, path):
        pass


class Contract(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "events.jsonl"
        self.trace = Trace(self.path.parent)
        self.addCleanup(self.trace.close)
        self.fake = Fake()
        self.ex = Executor(self.fake, self.trace)
        await self.ex.observe()

    def test_invalid(self):
        for action in [
            Slice(0, "shell", "cmd"),
            Slice(0, "click", (1001, 0)),
            Slice(-1, "move", (0, 0)),
            Slice(0, "hotkey", "Alt+Tab"),
        ]:
            with self.assertRaises(ValueError):
                validate([action])
        self.assertEqual(pixel(1000, 960), 959)

    async def test_stale(self):
        click = [Slice(0, "click", (0, 0))]
        await self.ex.interrupt("stop")
        self.assertEqual(await self.ex.step(2, 1, click), 0)
        await self.ex.resume()
        self.assertEqual(await self.ex.step(1, 2, click), 0)
        self.assertEqual(await self.ex.step(2, 1, click), 0)
        self.assertEqual(self.fake.sent, [])

    async def test_stop(self):
        job = asyncio.create_task(
            self.ex.step(1, 1, [Slice(0, "down", "left"), Slice(900, "move", (0, 0))])
        )
        await asyncio.wait_for(self.fake.ready.wait(), 1)
        await self.ex.interrupt("stop")
        self.assertEqual(await job, 1)
        self.assertEqual(self.fake.sent, [("down", "left"), ("up", "left")])
        self.trace.close()
        (chunk,) = export(self.path)
        self.assertEqual(chunk["mask"], [1, 0])
        self.assertEqual(replay(chunk), (Slice(0, "down", "left"),))
        rows = [json.loads(l) for l in self.path.read_text("utf8").splitlines()]
        self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))

    async def test_late(self):
        async def slow(op, value):
            self.fake.sent.append((op, value))
            await asyncio.sleep(0.05)

        self.fake.send = slow
        actions = [Slice(0, "move", (1, 1)), Slice(1, "move", (2, 2))]
        self.assertEqual(await self.ex.step(1, 1, actions, late_ms=20), 1)
        self.assertTrue(self.ex.stop.is_set())

    async def test_resume_race(self):
        await self.ex.interrupt("stop")

        async def slow_capture(path):
            self.fake.ready.set()
            await asyncio.sleep(0.03)

        self.fake.capture = slow_capture
        task = asyncio.create_task(self.ex.resume())
        await asyncio.wait_for(self.fake.ready.wait(), 1)
        await self.ex.interrupt("stop again")
        with self.assertRaises(RuntimeError):
            await task
        self.assertTrue(self.ex.stop.is_set())

    async def test_unknown(self):
        async def fault(op, v):
            if op == "down":
                raise OSError("ack missing")
            self.fake.sent.append((op, v))

        self.fake.send = fault
        with self.assertRaises(OSError):
            await self.ex.step(1, 1, [Slice(0, "down", "left")])
        self.assertEqual(self.fake.sent, [("up", "left")])
        self.assertTrue(self.ex.stop.is_set())
        self.trace.close()
        self.assertEqual(list(export(self.path)), [])

    async def test_observation_failure_releases(self):
        async def fault(path):
            raise OSError("surface gone")

        self.fake.capture = fault
        with self.assertRaises(OSError):
            await self.ex.step(1, 1, [Slice(0, "down", "left")])
        self.assertEqual(self.fake.sent, [("down", "left"), ("up", "left")])
        self.assertTrue(self.ex.stop.is_set())

    async def test_reject_whole_block_before_dispatch(self):
        with self.assertRaises(ValueError):
            await self.ex.step(
                1, 1, [Slice(0, "down", "left"), Slice(30, "up", "right")]
            )
        self.assertEqual(self.fake.sent, [])

    async def test_held_keys_across_chunks(self):
        self.ex.policy = CANVAS
        block = [
            Slice(0, "keydown", "Shift"),
            Slice(2, "keydown", "w"),
            Slice(3, "down", "middle"),
        ]
        self.assertEqual(await self.ex.step(1, 1, block), 3)
        with self.assertRaises(ValueError):
            await self.ex.step(1, 2, [Slice(0, "keydown", "w")])
        self.assertEqual(await self.ex.step(1, 2, [Slice(0, "keyup", "w")]), 1)
        await self.ex.interrupt("stop")
        self.assertEqual(self.ex.held, set())
        self.assertEqual(
            self.fake.sent[-3:], [("keyup", "w"), ("keyup", "Shift"), ("up", "middle")]
        )

    async def test_partial_release_failure(self):
        self.ex.policy = CANVAS
        await self.ex.step(1, 1, [Slice(0, "keydown", "w"), Slice(0, "down", "middle")])

        async def send(op, value):
            if value == "w":
                raise OSError("lost")
            self.fake.sent.append((op, value))

        self.fake.send = send
        with self.assertRaises(ExceptionGroup):
            await self.ex.interrupt("stop")
        self.assertTrue(self.ex.stop.is_set())
        self.assertEqual(self.ex.held, {"key:w"})
        self.assertEqual(self.fake.sent[-1], ("up", "middle"))

    async def test_capture_failure_not_trainable(self):
        async def fault(path):
            raise OSError("lost")

        self.fake.capture = fault
        with self.assertRaises(OSError):
            await self.ex.step(1, 1, [Slice(0, "move", (1, 1))])
        self.trace.close()
        self.assertEqual(list(export(self.path)), [])
