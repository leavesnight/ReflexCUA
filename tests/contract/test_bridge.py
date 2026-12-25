import asyncio
import json
import tempfile
import threading
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from bridge import Bridge, buffered, supervise
from core.executor import Executor
from core.session import Session


class Fake:
    def __init__(self, root):
        self.root = root
        self.sent = []

    async def capture(self, path):
        (self.root / path).write_bytes(b"snapshot")

    async def send(self, op, value):
        self.sent.append((op, value))


class Protocol(IsolatedAsyncioTestCase):
    async def test_slow_stdout_does_not_delay_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frames").mkdir()
            device = Fake(root)
            ex = Executor(device, Mock(now=Mock(return_value=1)))
            await ex.observe()
            bridge = Bridge(Session(ex), root)
            start = threading.Event()
            release = threading.Event()
            responses = []
            requests = iter(
                [
                    b'{"step":{"plan_id":1,"frame_id":1,"actions":[{"op":"click","at_ms":700,"value":[500,655]}]}}',
                    b'{"interrupt":"pause"}',
                    b'{"close":true}',
                ]
            )

            async def read():
                await asyncio.to_thread(start.wait, 2)
                return next(requests)

            def write(obj):
                start.set()
                release.wait(2)
                responses.append(obj)

            task = asyncio.create_task(buffered(bridge, read, write))
            try:
                await asyncio.wait_for(ex.stop.wait(), 0.5)
                self.assertFalse(device.sent)
            finally:
                release.set()
                await task
            self.assertEqual({r["id"] for r in responses}, {0, 1, 2})

    async def test_agent_surface(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frames").mkdir()
            device = Fake(root)
            ex = Executor(device, Mock(now=Mock(return_value=1)))
            await ex.observe()
            bridge = Bridge(Session(ex), root, agent_only=True)
            for cmd in [
                {"interrupt": "pause"},
                {"resume": "new_goal"},
                {"asr": {}},
                {"exec": {}},
            ]:
                with self.assertRaises(PermissionError):
                    await bridge.request(cmd)
            self.assertIn("png_base64", await bridge.request({"observe": True}))

    async def test_inflight_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frames").mkdir()
            device = Fake(root)
            ex = Executor(device, Mock(now=Mock(return_value=1)))
            await ex.observe()
            requests = iter(
                [
                    {
                        "step": {
                            "plan_id": 1,
                            "frame_id": 1,
                            "actions": [
                                {"at_ms": 0, "op": "down", "value": "left"},
                                {"at_ms": 700, "op": "move", "value": [90, 90]},
                            ],
                        }
                    },
                    {
                        "asr": {
                            "turn": 1,
                            "text": "我来",
                            "speaker": "user",
                            "final": True,
                        }
                    },
                    {"resume": "continue"},
                    {"resume": "human_release"},
                    {"eval": "not a command"},
                    {"close": True},
                ]
            )

            async def read():
                return json.dumps(next(requests))

            replies = {}
            await supervise(
                Bridge(Session(ex), root), read, lambda x: replies.update({x["id"]: x})
            )
            self.assertEqual(device.sent, [("down", "left"), ("up", "left")])
            self.assertEqual(replies[1]["executed_count"], 1)
            self.assertNotIn("png_base64", replies[2])
            self.assertIn("error", replies[3])
            self.assertIn("png_base64", replies[4])
            self.assertIn("error", replies[5])
