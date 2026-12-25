"""Exercise the real pipe transport with a disposable, offline browser context."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import patch

from realtime.stdio import Lines, write_message

MAIN = (
    "import asyncio,sys; from pathlib import Path; from bridge import serve; "
    "asyncio.run(serve(Path(sys.argv[1]), agent_only=True))"
)
DOWN = b'{"step":{"plan_id":1,"frame_id":1,"actions":[{"op":"down","at_ms":0,"value":"left"}]}}\n'
BROWSER = os.getenv("REFLEX_BROWSER_TEST") == "1"


class Framing(TestCase):
    def test_truncated_request_is_never_executed(self):
        reader = Lines(0)
        with patch("os.read", side_effect=[b'{"ob', b'serve":true}\n{"step":{}}', b""]):
            self.assertEqual(reader.read(), b'{"observe":true}\n')
            self.assertEqual(reader.read(), b"")

    def test_short_write(self):
        data = bytearray()

        def short(fd, view):
            data.extend(view[:2])
            return min(len(view), 2)

        with patch("os.write", side_effect=short):
            write_message(1, {"text": "暂停"})
        self.assertEqual(json.loads(data), {"text": "暂停"})
        self.assertTrue(data.endswith(b"\n"))

    @skipUnless(BROWSER, "offline browser required")
    def test_unread_stdout_shuts_down_with_stdin_open(self):
        with (
            TemporaryDirectory() as tmp,
            subprocess.Popen(
                [sys.executable, "-c", MAIN, tmp],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            ) as proc,
        ):
            try:
                proc.stdin.write(DOWN)
                log = Path(tmp) / "events.jsonl"
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if log.exists() and '"type": "ack"' in log.read_text("utf8"):
                        break
                    time.sleep(0.05)
                else:
                    self.fail("initial press not acknowledged")
                stop_deadline = time.perf_counter() + 9
                for _ in range(8):
                    if proc.poll() is not None:
                        break
                    try:
                        proc.stdin.write(b'{"observe":true}\n')
                    except BrokenPipeError:
                        break
                    time.sleep(0.12)
                # Release and control shutdown must not wait on stdout, browser
                # process cleanup or the end of the parent stdin stream.
                while time.perf_counter() < stop_deadline:
                    if '"type": "closed"' in log.read_text("utf8"):
                        break
                    time.sleep(0.04)
                else:
                    self.fail("control session stayed active under backpressure")
                events = [json.loads(row) for row in log.read_text("utf8").splitlines()]
                self.assertEqual(events[-1]["type"], "closed")
                self.assertEqual(
                    [e["button"] for e in events if e["type"] == "cleanup"], ["left"]
                )
                ack = next(e for e in events if e["type"] == "ack")
                released = next(e for e in events if e["type"] == "cleanup")
                self.assertLess(released["timestamp_ms"] - ack["timestamp_ms"], 4000)
                self.assertLess(events[-1]["timestamp_ms"] - ack["timestamp_ms"], 5000)
                self.assertNotEqual(proc.wait(timeout=15), 0)
                self.assertIn(b"TimeoutError", proc.stderr.read())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


@skipUnless(BROWSER, "offline browser required")
class Integration(IsolatedAsyncioTestCase):
    async def test_idle_then_disconnect(self):
        with TemporaryDirectory() as tmp:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                MAIN,
                tmp,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=2**20,
            )

            async def receive():
                return json.loads(await proc.stdout.readline())

            try:
                async with asyncio.timeout(20):
                    self.assertIn("png_base64", await receive())
                    proc.stdin.write(DOWN)
                    self.assertEqual((await receive())["status"], "ACK")
                    paused = await receive()
                    self.assertTrue(paused["paused"])
                    self.assertEqual(paused["event"], "hold_expired")
                    proc.stdin.write(b'{"resume":"continue"}\n')
                    self.assertIn("error", await receive())
                    proc.stdin.close()
                    self.assertEqual(await proc.wait(), 0)
                    events = [
                        json.loads(line)
                        for line in (Path(tmp) / "events.jsonl")
                        .read_text("utf8")
                        .splitlines()
                    ]
                    self.assertEqual(
                        [e["op"] for e in events if e["type"] == "dispatch"], ["down"]
                    )
                    self.assertEqual(
                        [e["button"] for e in events if e["type"] == "cleanup"],
                        ["left"],
                    )
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.communicate()
