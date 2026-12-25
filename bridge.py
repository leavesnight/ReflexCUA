"""Line-delimited JSON bridge for a trusted supervisor and an isolated quote page."""

import argparse
import asyncio
import base64
import json
import os
import sys
from pathlib import Path

from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright

from adapters.browser import SIZE, Browser
from core.executor import Executor
from core.session import Session
from realtime.speech import SpeechGate
from recorder.batches import batch_dir
from recorder.input_stream import Trace


class Bridge:
    def __init__(self, session, root):
        self.session = session
        self.gate = SpeechGate(session)
        self.root = root

    def observation(self):
        ex = self.session.ex
        result = {
            "frame_id": ex.frame,
            "plan_id": ex.plan,
            "owner": self.session.owner,
            "paused": ex.stop.is_set(),
            "width": SIZE["width"],
            "height": SIZE["height"],
        }
        if not result["paused"] and ex.frame_plan == ex.plan:
            png = (self.root / "frames" / f"{ex.frame:04}.png").read_bytes()
            result["png_base64"] = base64.b64encode(png).decode("ascii")
        return result

    async def request(self, row):
        if type(row) is not dict or len(row) != 1:
            raise ValueError("one command required")
        op, arg = next(iter(row.items()))
        info = {}
        if op == "step":
            info = await self.session.step(arg)
        elif op == "observe" and arg is True:
            if not self.session.ex.stop.is_set():
                await self.session.ex.observe()
        elif (
            op == "asr"
            and type(arg) is dict
            and set(arg) == {"turn", "text", "speaker", "final"}
        ):
            if (
                type(arg["turn"]) is not int
                or type(arg["final"]) is not bool
                or type(arg["text"]) is not str
                or len(arg["text"]) > 256
            ):
                raise ValueError("invalid transcription")
            info["intent"] = await self.gate.accept(**arg)
        elif op == "interrupt" and arg in ("pause", "takeover"):
            await self.session.interrupt(arg, "operator", arg == "takeover")
        elif op == "resume" and arg in ("continue", "human_release"):
            if not self.session.ex.stop.is_set():
                raise ValueError("not paused")
            await self.session.resume(human_release=arg == "human_release")
        else:
            raise ValueError("unsupported request")
        return {**info, **self.observation()}


async def supervise(bridge, read, write):
    """Answer controls during an outstanding step. Only one step may be active."""
    write({"id": 0, **bridge.observation()})
    pending = None

    async def respond(index, request):
        try:
            answer = await bridge.request(request)
        except (ValueError, PermissionError) as error:
            write({"id": index, "error": str(error)})
        except (RuntimeError, OSError, BrowserError) as error:
            await bridge.session.interrupt("request failed", "system")
            write({"id": index, "error": type(error).__name__, "paused": True})
        else:
            write({"id": index, **answer})

    try:
        index = 0
        while line := await read():
            index += 1
            if len(line) > 65536:
                write({"id": index, "error": "line too long"})
                break
            try:
                request = json.loads(line)
            except (ValueError, RecursionError):
                write({"id": index, "error": "invalid JSON"})
                continue
            if request == {"close": True}:
                break
            if (
                pending
                and not pending.done()
                and not (
                    isinstance(request, dict)
                    and set(request) in ({"interrupt"}, {"asr"})
                )
            ):
                write({"id": index, "error": "busy"})
                continue
            if isinstance(request, dict) and "step" in request:
                pending = asyncio.create_task(respond(index, request))
                await asyncio.sleep(0)
            else:
                await respond(index, request)
    finally:
        await bridge.session.close()
        if pending:
            await pending


async def serve(root):
    (root / "frames").mkdir()
    url = (Path(__file__).resolve().parent / "tasks/quote/index.html").as_uri()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        page = await browser.new_page(viewport=SIZE, offline=True)
        trace = Trace(root)
        try:
            await page.goto(url)
            ex = Executor(Browser(page, root, expected_url=url), trace)
            await ex.observe()
            bridge = Bridge(Session(ex), root)

            async def read():
                return await asyncio.to_thread(sys.stdin.buffer.readline, 65537)

            def send(obj):
                print(json.dumps(obj, separators=(",", ":")), flush=True)

            await supervise(bridge, read, send)
        finally:
            trace.close()
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    with batch_dir(
        Path(__file__).resolve().parent, "bridge", args.collect, output=sys.stderr
    ) as batch:
        asyncio.run(serve(batch))
