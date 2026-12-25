"""Stretch the X axis once. Cancel a second drag and inspect all three views."""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from core.action_chunk import POINTER, Slice
from core.executor import Executor
from core.session import Session
from realtime.frames import Feed
from realtime.speech import SpeechGate
from recorder.batches import batch_dir, capture_tags
from recorder.evidence import require
from recorder.input_stream import Trace
from tasks.blender.stretch import (
    DISMISS,
    DRAG,
    FRONT,
    SCALE,
    SELECT,
    SIDE,
    SIZE,
    TOP,
    handle_width,
    projection,
    splash,
    state,
)

BASE = Path(__file__).resolve().parent


def normalize(xy):
    return tuple(px * 1000 / (size - 1) for px, size in zip(xy, SIZE, strict=True))


def gesture(at):
    # One burst on this private desktop. The full path is still observable.
    return [
        Slice(at, "move", normalize(DRAG[0])),
        Slice(at, "down", "left"),
        *(Slice(at, "move", normalize(xy)) for xy in DRAG[1:]),
        Slice(at, "up", "left"),
    ]


async def exercise(session, pace):
    ex = session.ex
    dev = ex.adapter

    def request(actions, *, plan=None):
        return {
            "frame_id": ex.frame,
            "plan_id": plan or ex.plan,
            "actions": [asdict(s) for s in actions],
        }

    async def send(actions):
        answer = await session.step(request(actions))
        require(
            answer["status"] == "ACK"
            and answer["executed_count"] == len(actions)
            and not ex.held
            and not dev.pressed,
            "incomplete action",
        )

    async def click(xy):
        await send([Slice(0, "click", normalize(xy))])

    async def wait_for(predicate, timeout=7):
        try:
            async with asyncio.timeout(timeout):
                while True:
                    await asyncio.sleep(0.16)
                    if predicate(dev.image()):
                        await ex.observe()
                        if predicate(dev.last):
                            return
        except TimeoutError as e:
            raise RuntimeError(
                f"missing expected state at frame {ex.frame}, observed {state(dev.image())}"
            ) from e

    async def check(name, view, *, long=False):
        await wait_for(lambda im: projection(state(im), view, long=long))
        ex.log.emit(
            "projection",
            name=name,
            plan_id=ex.plan,
            frame_id=ex.frame,
            **state(dev.last),
        )
        await asyncio.sleep(pace)

    await wait_for(splash, timeout=45)
    async with Feed(dev, ex.log, fps=8).record(dev.root / "screen.mp4"):
        await asyncio.sleep(0.45)
        await ex.observe()
        await click(DISMISS)
        await wait_for(lambda im: state(im)["view"] == "perspective")
        await asyncio.sleep(0.25 + pace)
        await click(TOP)
        await check("initial", "top")
        await click(SCALE)
        await wait_for(lambda im: 78 <= (handle_width(im) or 0) <= 84)
        await asyncio.sleep(0.35 + pace)
        dev.prepare_drag()
        await send(gesture(0))
        await asyncio.sleep(0.5 + pace)
        await wait_for(lambda im: 135 <= (handle_width(im) or 0) <= 166)
        old = ex.plan
        gate = SpeechGate(session, keep_text=False)
        async with asyncio.TaskGroup() as tg:
            queued = tg.create_task(session.step(request(gesture(850))))
            await asyncio.sleep(0.22)
            require(ex.in_flight, "second stretch not queued")
            await gate.accept(1, "停一下", speaker="user", final=True)
        require(
            queued.result()["executed_count"] == 0 and not ex.held and not dev.pressed,
            "second drag sent",
        )
        ex.log.emit("release_check", phase="stopped", adapter_up=not dev.pressed)
        await asyncio.sleep(pace + 0.2)
        await session.resume()
        stale = await session.step(request(gesture(0), plan=old))
        require(stale["status"] == "STALE_PLAN", "old input accepted")
        await click(SELECT)
        await check("stretched", "top", long=True)
        await click(FRONT)
        await check("front", "front", long=True)
        await click(SIDE)
        await check("side", "side")
        await asyncio.sleep(0.3 + pace)


async def run(root, exe, pace=0.1):
    if sys.platform != "win32":
        raise RuntimeError("requires Windows")
    from adapters.blender_windows import isolated
    from tasks.blender.stretch import verify

    (root / "frames").mkdir(parents=True)
    meta = {
        "episode_id": uuid4().hex,
        "task": "blender_stretch",
        "case": "stretch",
        "seed": 0,
        "width": SIZE[0],
        "height": SIZE[1],
        "platform": "Windows",
        "scale": 1.5,
        "clock": "monotonic_ms",
        "audio_tracks": [],
        "speech_source": "injected_transcript",
        "source": "fixture",
        "mode": "fixture",
        "adapter": "Win32 private desktop",
        "reset_scope": "fresh_profile_factory_startup",
        **capture_tags(root),
    }
    (root / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
    trace = Trace(root)
    try:
        async with isolated(exe, root) as dev:
            session = Session(Executor(dev, trace, policy=POINTER))
            try:
                trace.emit("reset", scope=meta["reset_scope"], plan_id=1)
                await exercise(session, pace)
            finally:
                await session.close()
    finally:
        trace.close()
    result = verify(root)
    print(json.dumps(result), flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--showcase", action="store_true")
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    with batch_dir(BASE, "blender_stretch", args.collect) as batch:
        asyncio.run(run(batch, args.blender, 1.5 if args.showcase else 0.12))
