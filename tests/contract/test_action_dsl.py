import asyncio
import json
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import Mock

from playwright.async_api import async_playwright

from bridge import Bridge
from core.action_chunk import QUOTE, RENAME, Slice
from core.executor import Executor
from core.session import Session
from inference.action_dsl import Decoder, parse_line
from inference.stream import first_action
from rename import run


@asynccontextmanager
async def endpoint(handler):
    async def serve(reader, writer):
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(s.split(b":")[1])
                for s in header.lower().splitlines()
                if s.startswith(b"content-length")
            )
            data = json.loads(await reader.readexactly(length))
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
            await handler(reader, writer, data)
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        yield ("stream-test", server.sockets[0].getsockname()[1])


def sse(**delta):
    return b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode() + b"\n\n"


class Actions(IsolatedAsyncioTestCase):
    def test_decoder(self):
        buf = Decoder(RENAME)
        data = 'T "终稿"\nK select_all\nC 1000 0\nW 42\nEND\n'.encode()
        items = [x for value in data for x in buf.feed(bytes([value]))]
        self.assertEqual(
            items,
            [
                (1, Slice(0, "type", "终稿")),
                (2, Slice(0, "hotkey", "Control+a")),
                (3, Slice(0, "click", (1000, 0))),
                (4, Slice(42, "wait")),
                (5, None),
            ],
        )
        buf.finish()
        for raw in (
            "C 1001 0",
            "C 22 -1",
            "K Alt+F4",
            'T "终稿"',
            "W 1001",
            "C 1 2\nW 10",
            "T 1",
            "END xyz",
            "ls",
            'T "1\\n2"',
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_line(raw)
        for raw in (b"END\nC 2 3\n", b"\xff\n", b"X" * 300, b"C 4 5"):
            with self.assertRaises(ValueError):
                d = Decoder()
                d.feed(raw)
                d.finish()

    async def test_partial_stop_cancels_request(self):
        stop = asyncio.Event()
        closed = asyncio.Event()

        async def block(r, w, data):
            w.write(sse(content="C 625 "))
            await w.drain()
            stop.set()
            await r.read()
            closed.set()

        async with endpoint(block) as address:
            with self.assertRaises(InterruptedError):
                await first_action(*address, {}, QUOTE, stop=stop)
            await asyncio.wait_for(closed.wait(), 2)

    async def test_tool_or_partial(self):
        for body in (
            sse(content="C 2 3"),
            sse(tool_calls=[{}], content="C 0 0\n"),
            sse(content='C 0 0\nT "3"\n'),
        ):

            async def bad(r, w, data, reply=body):
                w.write(reply)
                await w.drain()

            async with endpoint(bad) as address:
                with self.assertRaises(ValueError):
                    await first_action(*address, {}, QUOTE)

    async def test_bridge_sequence_and_speech(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frames").mkdir()
            sent = []

            class Device:
                async def capture(self, path):
                    (root / path).write_bytes(b"x")

                async def send(self, op, value):
                    sent.append((op, value))

            ex = Executor(Device(), Mock(now=Mock(return_value=1)))
            await ex.observe()
            bridge = Bridge(Session(ex), root)

            async def command(seq, frame, line):
                return await bridge.request(
                    {"dsl": {"seq": seq, "plan_id": 1, "frame_id": frame, "line": line}}
                )

            self.assertEqual((await command(1, 1, 'T "90"\n'))["status"], "ACK")
            with self.assertRaises(ValueError):
                await command(1, 2, "K enter\n")
            with self.assertRaises(PermissionError):
                await command(2, 1, "C 50 50\n")
            self.assertEqual(
                (await command(2, 2, "END\n"))["status"], "VERIFY_REQUIRED"
            )
            gate = bridge.gate
            await gate.accept(2, "改成", speaker="user", final=False)
            with self.assertRaises(PermissionError):
                await command(3, 2, "K enter\n")
            await gate.accept(2, "算了", speaker="user", final=True)
            with self.assertRaises(PermissionError):
                await bridge.request({"resume": "continue"})
            await bridge.request({"resume": "new_goal"})
            self.assertEqual(sent, [("type", "90")])

    @skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "opt-in offline Chromium")
    async def test_stream_to_gui(self):
        requests = []

        async def infer(r, w, data):
            requests.append(data)
            candidates = json.loads(data["messages"][-1]["content"])["candidates"]
            pick = next(c["instruction"] for c in candidates if c["color"] == "blue")
            w.write(sse(content=pick[:3]) + sse(content=pick[3:] + "\n"))
            await w.drain()

        with tempfile.TemporaryDirectory() as tmp:
            async with endpoint(infer) as address, async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    result = await run(
                        browser,
                        Path(tmp) / "test",
                        seed=11,
                        endpoint=address,
                        video=False,
                    )
                finally:
                    await browser.close()
            self.assertTrue(result["task_success"])
            self.assertEqual(len(requests), 1)
            self.assertNotIn("tools", requests[0])
            self.assertNotIn("image", str(requests[0]))
