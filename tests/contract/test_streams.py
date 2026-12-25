import asyncio
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from core.action_chunk import CANVAS, Slice
from core.executor import Executor
from core.session import Session
from inference.action_dsl import bind
from realtime.speech import SpeechGate
from recorder.audio import AudioTracks, residual_rms
from recorder.windows import windows


class Streams(IsolatedAsyncioTestCase):
    async def test_partial_releases_held_inputs_between_chunks(self):
        for last in ("改成蓝色", "取消", "我来", "嗯"):
            with self.subTest(final=last):
                device = AsyncMock()
                ex = Executor(device, Mock(now=Mock(return_value=1)), policy=CANVAS)
                await ex.observe()
                session = Session(ex)
                gate = SpeechGate(session)
                await session.step(bind(Slice(0, "down", "left"), 1, 1))
                await session.step(bind(Slice(0, "keydown", "w"), 1, 2))
                self.assertEqual(ex.held, {"key:w", "left"})
                await gate.accept(7, "", speaker="user", final=False)
                self.assertFalse(ex.held)
                self.assertEqual(
                    [x.args for x in device.send.await_args_list[-2:]],
                    [("keyup", "w"), ("up", "left")],
                )
                self.assertEqual(session.owner, "paused")
                with self.assertRaises(PermissionError):
                    await session.resume()
                await gate.accept(7, last, speaker="user", final=True)
                self.assertEqual(session.owner, "human" if last == "我来" else "paused")
                if last in ("取消", "我来"):
                    with self.assertRaises(PermissionError):
                        await session.resume()
                else:
                    self.assertEqual(session.epoch, 1)
                await session.resume(
                    new_goal=last == "取消", human_release=last == "我来"
                )
                await session.close()

    async def test_empty_partial_revokes_before_delayed_action(self):
        ex = Executor(AsyncMock(), Mock(now=Mock(return_value=1)))
        await ex.observe()
        session = Session(ex)
        gate = SpeechGate(session)
        queued = asyncio.create_task(
            session.step(bind(Slice(990, "hotkey", "Enter"), 1, 1))
        )
        await asyncio.sleep(0)
        self.assertTrue(ex.in_flight)
        await gate.accept(8, "", speaker="user", final=False)
        receipt = await asyncio.wait_for(queued, timeout=0.5)
        self.assertEqual(receipt["stop_reason"], "interrupt")
        self.assertEqual(receipt["executed_count"], 0)
        self.assertFalse(ex.in_flight)
        await gate.accept(8, "算了", speaker="user", final=False)
        await gate.accept(8, "算了", speaker="user", final=True)
        with self.assertRaises(PermissionError):
            await session.resume()
        await session.resume(new_goal=True)
        self.assertEqual(session.epoch, 1)
        await session.close()

    async def test_already_queued_submit_blocked(self):
        device = AsyncMock()
        ex = Executor(device, Mock(now=Mock(return_value=1)))
        await ex.observe()
        session = Session(ex)
        gate = SpeechGate(session)
        op = asyncio.create_task(
            session.step(
                {
                    "frame_id": 1,
                    "plan_id": 1,
                    "actions": [{"op": "hotkey", "value": "Enter", "at_ms": 50}],
                }
            )
        )
        await asyncio.sleep(0)
        await gate.accept(1, "改成", final=False, speaker="user")
        self.assertEqual((await op)["executed_count"], 0)
        device.send.assert_not_awaited()
        await gate.accept(1, "改成蓝色", final=True, speaker="user")
        await session.resume()
        self.assertEqual(
            await gate.accept(2, "嗯，对", final=True, speaker="user"), "backchannel"
        )
        await gate.accept(3, "我来", final=False, speaker="user")
        await gate.accept(3, "我来操作", final=True, speaker="user")
        self.assertEqual(session.owner, "human")
        self.assertEqual(session.epoch, 2)
        await session.resume(human_release=True)
        await session.close()

    async def test_voice(self):
        adapter = AsyncMock()
        s = Session(Executor(adapter, Mock()))
        gate = SpeechGate(s)
        send = gate.accept
        self.assertEqual(await send(1, "停", speaker="agent", final=True), "ignore")
        self.assertEqual(await send(2, "嗯", speaker="user", final=True), "backchannel")
        self.assertFalse(s.ex.stop.is_set())
        await send(3, "停", speaker="user", final=False)
        await send(3, "停", speaker="user", final=True)
        self.assertEqual(s.ex.plan, 2)
        await s.resume()
        await send(4, "我来", speaker="user", final=True)
        with self.assertRaises(PermissionError):
            await s.resume()
        await s.resume(human_release=True)
        self.assertEqual(s.owner, "agent")
        await s.close()

    def test_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks = AudioTracks(Path(tmp), Mock(), ["agent"])
            with self.assertRaises(PermissionError):
                tracks.append("user", 0, bytes(32))
            tracks.append("agent", 0, bytes(32))
            tracks.append("agent", 4, bytes(32))
            meta = tracks.close()
            self.assertEqual(meta["missing"], ["user", "system"])
            self.assertEqual(meta["segments"]["agent"][1]["gap_ms"], 3)
            self.assertEqual(residual_rms([1, 2], [2, 4]), 0)

    def test_short_tap_and_hold(self):
        rows = [
            {"seq": i, "timestamp_ms": t, "op": op, "key": "KeyW"}
            for i, (t, op) in enumerate(
                [(0, "down"), (1, "keydown"), (2, "keyup"), (200, "move"), (245, "up")],
                1,
            )
        ]
        first, last = windows(rows, source="human")
        self.assertEqual(first["held_after"], last["held_before"])
        self.assertEqual(len(first["events"]), 3)
        self.assertEqual(last["mask"], [1, 1, 0, 0, 0, 0])
        self.assertEqual(last["events"][0]["slice"], 0)

    def test_gap(self):
        rows = [
            {"seq": 1, "timestamp_ms": 0, "op": "down"},
            {"seq": 2, "timestamp_ms": 80, "op": "gap"},
        ]
        (sample,) = windows(rows, source="human")
        self.assertIsNone(sample["held_after"])
        self.assertEqual(sum(sample["mask"]), 2)
