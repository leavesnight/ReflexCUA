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
from inference.action_dsl import Decoder, bind
from realtime.speech import SpeechGate
from realtime.stdio import Lines, PipeWorker, write_message
from recorder.batches import batch_dir
from recorder.input_stream import Trace


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


class Bridge:
    def __init__(self, session, root, *, agent_only=False):
        self.session = session
        self.gate = SpeechGate(session, keep_text=False)
        self.root = root
        self.sequence = 0
        self.agent_only = agent_only

    def observation(self):
        ex = self.session.ex
        result = {
            "frame_id": ex.frame,
            "plan_id": ex.plan,
            "owner": self.session.owner,
            "goal_epoch": self.session.epoch,
            "timestamp_ms": ex.frame_ms,
            "next_sequence": self.sequence + 1,
            "pending_speech": bool(self.session.pending_speech),
            "paused": ex.stop.is_set(),
            "reset_required": bool(ex.faulted),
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
        if self.agent_only and op not in ("step", "observe", "dsl"):
            raise PermissionError("supervisor control")
        info = {}
        if op == "step":
            info = await self.session.step(arg)
        elif op == "dsl":
            if (
                not isinstance(arg, dict)
                or set(arg) != {"seq", "plan_id", "frame_id", "line"}
                or any(
                    type(arg[key]) is not int for key in ("seq", "plan_id", "frame_id")
                )
                or type(arg["line"]) is not str
                or arg["seq"] != self.sequence + 1
            ):
                raise ValueError("invalid DSL envelope or sequence")
            ex = self.session.ex
            if (
                ex.stop.is_set()
                or self.session.owner != "agent"
                or ex.plan != arg["plan_id"]
                or ex.frame != arg["frame_id"]
                or ex.frame_plan != ex.plan
            ):
                raise PermissionError("stale DSL context")
            decoder = Decoder(ex.policy, max_lines=1)
            commands = decoder.feed(arg["line"].encode("utf8"))
            decoder.finish()
            action = commands[0][1]
            self.sequence += 1
            if action is None:
                info = {"status": "VERIFY_REQUIRED"}
            else:
                info = await self.session.step(
                    bind(action, arg["plan_id"], arg["frame_id"])
                )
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
                or any(0xD800 <= ord(c) <= 0xDFFF for c in arg["text"])
            ):
                raise ValueError("invalid transcription")
            info["intent"] = await self.gate.accept(**arg)
        elif op == "interrupt" and arg in ("pause", "takeover"):
            info = await self.session.interrupt(arg, "operator", arg == "takeover")
        elif op == "resume" and arg in (
            "continue",
            "human_release",
            "new_goal",
            "human_release_new_goal",
        ):
            if not self.session.ex.stop.is_set():
                raise ValueError("not paused")
            await self.session.resume(
                human_release=arg.startswith("human_release"),
                new_goal=arg.endswith("new_goal"),
            )
        else:
            raise ValueError("unsupported request")
        return {**info, **self.observation()}


async def supervise(bridge, read, write, *, hold_timeout=2.0):
    """Expire unattended cross-chunk holds, even with a stalled reader."""
    renewed = asyncio.Event()
    session = bridge.session
    ex = session.ex

    async def watch():
        while True:
            await renewed.wait()
            renewed.clear()
            if not ex.held or ex.stop.is_set():
                continue
            try:
                async with asyncio.timeout(hold_timeout):
                    await renewed.wait()
            except TimeoutError:
                if ex.held and not session.closed and not ex.stop.is_set():
                    await session.interrupt("unattended input", "system")
                    write({"id": None, "event": "hold_expired", **bridge.observation()})

    async with asyncio.TaskGroup() as group:
        watchdog = group.create_task(watch())
        try:
            await dispatch(bridge, read, write, renewed, group)
        finally:
            watchdog.cancel()


async def dispatch(bridge, read, write, renewed, group):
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
            write(
                {
                    "id": index,
                    "error": type(error).__name__,
                    "paused": True,
                    "reset_required": bool(bridge.session.ex.faulted),
                }
            )
        else:
            if answer.get("status") == "ACK":
                renewed.set()
            write({"id": index, **answer})

    try:
        index = 0
        while line := await read():
            index += 1
            if len(line) > 65536:
                write({"id": index, "error": "line too long"})
                break
            try:
                request = json.loads(line, object_pairs_hook=unique_object)
            except (ValueError, RecursionError):
                write({"id": index, "error": "invalid JSON"})
                continue
            if request == {"close": True} and isinstance(request["close"], bool):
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
            if isinstance(request, dict) and set(request).intersection(
                {"step", "dsl", "observe", "resume"}
            ):
                pending = group.create_task(respond(index, request))
                await asyncio.sleep(0)
            else:
                await respond(index, request)
    finally:
        await bridge.session.close()
        if pending and not pending.done():
            await pending


async def buffered(bridge, read, send, *, output_timeout=3.0):
    """Keep a slow supervisor's stdout away from the urgent control path."""
    output = asyncio.Queue(maxsize=16)
    writer = PipeWorker(send)

    async def drain():
        while (obj := await output.get()) is not None:
            async with asyncio.timeout(output_timeout):
                await writer(obj)

    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(drain())
            await supervise(bridge, read, output.put_nowait)
            await output.put(None)
    finally:
        writer.close()


async def serve(root, agent_only=False):
    (root / "frames").mkdir()
    url = (Path(__file__).resolve().parent / "tasks/quote/index.html").as_uri()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        page = await browser.new_page(viewport=SIZE, offline=True)
        trace = Trace(root)
        try:
            await page.goto(url)
            ex = Executor(Browser(page, root, expected_url=url, trace=trace), trace)
            await ex.observe()
            bridge = Bridge(Session(ex), root, agent_only=agent_only)

            reader = PipeWorker(Lines(sys.stdin.fileno()).read)
            try:
                await buffered(
                    bridge, reader, lambda obj: write_message(sys.stdout.fileno(), obj)
                )
            finally:
                reader.close()
        finally:
            trace.close()
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true")
    parser.add_argument(
        "--agent-only", action="store_true", help="Disable supervisor commands on stdin"
    )
    args = parser.parse_args()
    with batch_dir(
        Path(__file__).resolve().parent, "bridge", args.collect, output=sys.stderr
    ) as batch:
        asyncio.run(serve(batch, args.agent_only))
