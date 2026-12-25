"""Run a reversible Blender action sequence entirely through an isolated X display."""

import argparse
import asyncio
import json
import platform
from pathlib import Path
from uuid import uuid4

from core.action_chunk import BLENDER, Slice
from core.executor import Executor
from core.session import Session
from realtime.frames import Feed
from recorder.batches import batch_dir, capture_tags
from recorder.input_stream import Trace
from tasks.blender.verify import front, outline, verify

BASE = Path(__file__).resolve().parent
ORBIT = [
    Slice(0, "down", "middle"),
    *[
        Slice(t, "move", (398 + i * 42, 470 - i * 28))
        for i, t in enumerate((120, 240, 445, 560), 1)
    ],
    Slice(680, "up", "middle"),
]


async def task(session, pace):
    ex = session.ex

    async def act(op, v):
        if await ex.step(ex.plan, ex.frame, [Slice(0, op, v)]) != 1:
            raise RuntimeError("action rejected")

    async def checkpoint(name, delay):
        await asyncio.sleep(delay)
        await ex.observe()
        box = outline(ex.adapter.last)
        ex.log.emit(
            "checkpoint", name=name, frame_id=ex.frame, plan_id=ex.plan, box=box
        )
        if name in ("front", "restored", "undone") and not front(ex.adapter.last):
            raise RuntimeError(f"unexpected Blender layout at {name}: {box}")
        await asyncio.sleep(pace)

    await ex.observe()
    await act("hotkey", "Escape")
    await asyncio.sleep(0.35)
    await ex.observe()
    await act("move", (398, 470))
    await asyncio.sleep(0.2)
    await act("hotkey", "KP_1")
    await checkpoint("front", 1.0)
    old = ex.plan
    async with asyncio.TaskGroup() as group:
        job = group.create_task(ex.step(old, ex.frame, ORBIT, late_ms=95))
        await asyncio.sleep(0.335)
        await session.interrupt("停，先不要再转了")
    up = ex.adapter.middle_is_up()
    ex.log.emit("release_check", middle_up=up)
    if not up or ex.held or not 1 < job.result() < len(ORBIT):
        raise RuntimeError("orbit not safely interrupted")
    await checkpoint("orbit", 0.65)
    ex.log.emit(
        "goal",
        source="script_text",
        goal="恢复正视图，把立方体放大到两倍，然后撤销缩放。",
        plan_id=ex.plan,
    )
    await session.resume()
    if await ex.step(old, ex.frame, [Slice(0, "move", (500, 300))]):
        raise RuntimeError("stale plan accepted")
    await act("hotkey", "KP_1")
    await checkpoint("restored", 1.0)
    for key in ("s", "2", "Return"):
        await act("hotkey", key)
        await asyncio.sleep(0.25)
    await checkpoint("scaled", 0.75)
    box = outline(ex.adapter.last)
    if not box or not all(154 <= side <= 175 for side in box[2:]):
        raise RuntimeError("resize not confirmed")
    await act("hotkey", "Control+z")
    await checkpoint("undone", 0.85)


async def run(root, exe, pace=0):
    if platform.system() != "Linux":
        raise RuntimeError("requires a Linux guest with Xvfb")
    from adapters.blender_linux import SIZE, isolated_blender

    (root / "frames").mkdir(parents=True)
    meta = {
        "episode_id": "blender-" + uuid4().hex[:10],
        "task": "blender",
        "case": "orbit",
        "width": SIZE[0],
        "height": SIZE[1],
        "platform": "Linux",
        "seed": 0,
        "clock": "monotonic_ms",
        "audio_tracks": [],
        "source": "fixture",
        "mode": "fixture",
        "scale": 1,
        "adapter": "Xvfb+XTEST",
        "reset_scope": "fresh_home_factory_startup",
        "pace": pace,
        **capture_tags(root),
    }
    (root / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
    trace = Trace(root)
    try:
        async with isolated_blender(exe, root) as adapter:
            # A mapped OpenGL window can still be a flat grey placeholder.
            async with asyncio.timeout(40):
                while adapter.image().resize((80, 50)).getcolors(40) is not None:
                    await asyncio.sleep(0.2)
            await asyncio.sleep(0.3)
            session = Session(Executor(adapter, trace, policy=BLENDER))
            try:
                async with Feed(adapter, trace, fps=8).record(root / "screen.mp4"):
                    trace.emit("reset", scope=meta["reset_scope"], plan_id=1)
                    await task(session, pace)
            finally:
                await session.close()
    finally:
        trace.close()
    verdict = verify(root)
    print(verdict)
    if not verdict["passed"]:
        raise RuntimeError("Blender verification failed")
    return verdict


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--showcase", action="store_true")
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    with batch_dir(BASE, "blender", args.collect) as root:
        asyncio.run(run(root, args.blender, 1 if args.showcase else 0.25))
