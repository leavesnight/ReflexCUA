import asyncio
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from adapters.base import DesktopAdapter, ImmediateInput, point
from core.action_chunk import CANVAS, Slice, pixel, validate
from core.executor import Executor
from core.session import Session
from recorder.chunk_export import export, replay
from recorder.input_stream import Trace


class Fake:
    size = (960, 640)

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

    async def test_immediate_input_stops_before_next_slice_on_overrun(self):
        class Burst(ImmediateInput, Fake):
            def send_now(self, op, value):
                self.sent.append((op, value))
                if op == "down":
                    time.sleep(0.012)

        self.ex.adapter = Burst()
        self.ex.send_timeout = 0.005
        with self.assertRaises(TimeoutError):
            await self.ex.step(
                1,
                1,
                [
                    Slice(0, "down", "left"),
                    Slice(0, "move", (300, 400)),
                    Slice(0, "up", "left"),
                ],
            )
        self.assertEqual(self.ex.adapter.sent, [("down", "left"), ("up", "left")])
        self.assertEqual(self.ex.faulted, "send")
        self.assertFalse(self.ex.held)
        with self.assertRaises(RuntimeError):
            await self.ex.resume()

    async def test_early_event_loop_wakeup_does_not_dispatch_early(self):
        original = asyncio.wait_for
        calls = 0

        async def early(aw, timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                aw.close()
                raise TimeoutError
            return await original(aw, timeout)

        with patch("asyncio.wait_for", early):
            count = await self.ex.step(1, 1, [Slice(38, "click", (123, 456))])
        self.assertEqual(count, 1)
        self.assertGreaterEqual(calls, 2)
        self.trace.close()
        events = map(json.loads, self.path.read_text("utf8").splitlines())
        click = next(e for e in events if e["type"] == "dispatch")
        self.assertGreaterEqual(click["timestamp_ms"], click["due_ms"])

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
        self.assertEqual(chunk["cancelled_from"], 1)
        self.assertEqual(replay(chunk), (Slice(0, "down", "left"),))
        rows = [json.loads(l) for l in self.path.read_text("utf8").splitlines()]
        self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))

    async def test_step_coordinates_and_receipt(self):
        session = Session(self.ex)
        self.assertIsInstance(self.fake, DesktopAdapter)
        self.assertEqual(point((1000, 1000), (1280, 800)), (1279, 799))
        request = {
            "plan_id": 1,
            "frame_id": 1,
            "actions": [{"at_ms": 0, "op": "move", "value": [1000, 1000]}],
        }
        result = await session.step(request)
        self.assertEqual(result["chunk_id"], 1)
        self.assertIsNone(result["cancelled_from"])
        self.assertEqual(result["stop_reason"], "complete")
        rejected = await session.step(request)
        self.assertEqual(rejected["cancelled_from"], 0)
        self.assertIsNone(rejected["chunk_id"])
        await session.close()
        self.trace.close()
        rows = [json.loads(s) for s in self.path.read_text("utf8").splitlines()]
        dispatch = next(r for r in rows if r["type"] == "dispatch")
        self.assertEqual(dispatch["pixel_xy"], [959, 639])
        self.assertEqual(dispatch["value"], [1000, 1000])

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

    async def test_send_deadline_retires_session(self):
        self.ex.send_timeout = 0.035

        async def hang(op, value):
            self.fake.sent.append((op, value))
            if op == "down":
                await asyncio.Event().wait()

        self.fake.send = hang
        with self.assertRaises(TimeoutError):
            async with asyncio.timeout(1):
                await self.ex.step(
                    1, 1, [Slice(0, "down", "left"), Slice(1, "move", (1, 2))]
                )
        self.assertEqual(self.ex.faulted, "send")
        self.assertEqual(self.fake.sent, [("down", "left"), ("up", "left")])
        self.assertFalse(self.ex.held)
        with self.assertRaisesRegex(RuntimeError, "reset required"):
            await self.ex.resume()
        self.trace.close()
        self.assertEqual(list(export(self.path)), [])

    async def test_stuck_capture_during_interrupt(self):
        self.ex.capture_timeout = 0.05

        async def hang(path):
            self.fake.ready.set()
            await asyncio.Event().wait()

        self.fake.capture = hang
        task = asyncio.create_task(self.ex.step(1, 1, [Slice(0, "down", "left")]))
        async with asyncio.timeout(1):
            await self.fake.ready.wait()
            await self.ex.interrupt("pause")
            with self.assertRaises(TimeoutError):
                await task
        self.assertEqual(self.ex.faulted, "capture")
        self.assertFalse(self.ex.held)
        self.assertEqual(self.fake.sent[-1], ("up", "left"))

    async def test_stuck_release_attempts_remaining_inputs(self):
        self.ex.policy = CANVAS
        self.ex.send_timeout = 0.025
        await self.ex.step(1, 1, [Slice(0, "keydown", "w"), Slice(0, "down", "left")])

        async def blocked(op, value):
            self.fake.sent.append((op, value))
            if value == "w":
                await asyncio.Event().wait()

        self.fake.send = blocked
        with self.assertRaises(ExceptionGroup):
            async with asyncio.timeout(1):
                await self.ex.interrupt("pause")
        self.assertEqual(self.ex.faulted, "release")
        self.assertEqual(self.ex.held, {"key:w"})
        self.assertEqual(self.fake.sent[-1], ("up", "left"))

    async def test_queued_resume_must_not_override_takeover(self):
        await self.ex.interrupt("pause")
        async with self.ex.lock:
            resume = asyncio.create_task(self.ex.resume())
            await asyncio.sleep(0)
            interrupt = asyncio.create_task(self.ex.interrupt("takeover"))
            await asyncio.sleep(0)
        with self.assertRaises(RuntimeError):
            await resume
        await interrupt
        self.assertTrue(self.ex.stop.is_set())
        self.assertEqual(self.ex.frame, 1)

    async def test_speech_arriving_during_resume_keeps_input_frozen(self):
        await self.ex.interrupt("pause")

        async def capture(path):
            self.ex.pending_speech.add(3)

        self.fake.capture = capture
        with self.assertRaises(RuntimeError):
            await self.ex.resume()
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
