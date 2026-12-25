import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from core.executor import Executor
from core.session import Session
from realtime.speech import SpeechGate
from recorder.audio import AudioTracks, residual_rms
from recorder.windows import windows


class Streams(IsolatedAsyncioTestCase):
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
