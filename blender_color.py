"""Exercise a corrected material goal on a fresh Blender GUI using mouse input."""

import argparse
import asyncio
import json
import platform
from pathlib import Path
from uuid import uuid4

from core.action_chunk import MATERIAL, Slice
from core.executor import Executor
from core.session import Session
from inference.action_dsl import bind
from realtime.frames import Feed
from realtime.speech import SpeechGate
from recorder.batches import batch_dir, capture_tags, collecting
from recorder.evidence import require
from recorder.input_stream import Trace
from tasks.blender.material import (
    AWAY,
    BLUE,
    CENTER,
    PREVIEW,
    RED,
    SWATCH,
    TAB,
    click_allowed,
    cube,
    state,
    verify,
    wheel,
)
from tasks.blender.verify import front

BASE = Path(__file__).resolve().parent


def coords(px):
    return (px[0] * 1000 / 1279, px[1] * 1000 / 799)


async def exercise(session, case, pace, dialogue=None):
    ex = session.ex
    adapter = ex.adapter

    async def act(op, value):
        result = await session.step(bind(Slice(0, op, value), ex.plan, ex.frame))
        require(
            result["status"] == "ACK" and result["executed_count"] == 1, "input stopped"
        )

    async def until(predicate, name, timeout=8):
        try:
            async with asyncio.timeout(timeout):
                while True:
                    await asyncio.sleep(0.16)
                    if predicate(adapter.image()):
                        await ex.observe()
                        if predicate(adapter.last):
                            return
        except TimeoutError as e:
            raise RuntimeError(
                f"not ready: {name}, observed {state(adapter.image())}"
            ) from e

    async def point(px):
        await act("move", coords(px))
        await asyncio.sleep(0.3)
        await until(lambda im: click_allowed(im, px), f"target {px}")

    async def click(px):
        await point(px)
        await act("click", coords(px))

    async def check(name, goal, popup):
        def matches(im):
            s = state(im)
            return (
                s["selected"]
                and s["preview"]
                and s["wheel"] == popup
                and s["color"] == goal
            )

        await until(matches, name, timeout=60 if name == "ready" else 12)
        ex.log.emit(
            "material_check",
            name=name,
            frame_id=ex.frame,
            plan_id=ex.plan,
            **state(adapter.last),
        )
        await asyncio.sleep(pace)

    await ex.observe()
    await act("hotkey", "Escape")
    await asyncio.sleep(0.4)
    await act("move", coords(CENTER))
    await asyncio.sleep(0.25)
    await act("hotkey", "KP_1")
    await until(front, "front view")
    for _ in range(5):
        await act("hotkey", "KP_Add")
    await until(lambda im: cube(im) and state(im)["box"][2] >= 170, "zoomed cube")
    await click(TAB)
    await until(lambda im: click_allowed(im, PREVIEW), "material panel")
    await click(PREVIEW)
    await check("ready", "neutral", False)
    await click(SWATCH)
    # The preview can be visible while Blender is still busy drawing it.
    # Wait for the actual wheel, without repeating the swatch click.
    opened = ex.log.now()
    await until(wheel, "palette", timeout=45)
    ex.log.emit(
        "palette_ready",
        frame_id=ex.frame,
        plan_id=ex.plan,
        wait_ms=ex.log.now() - opened,
    )
    await point(RED)
    if case == "after":
        await act("click", coords(RED))
    original = "red" if case == "after" else "neutral"
    await check("requested", original, True)
    old = ex.plan
    pending = (
        bind(Slice(750, "click", coords(RED)), old, ex.frame)
        if case == "before"
        else None
    )
    if dialogue:
        kind = await dialogue.correct(pending)
    else:
        gate = SpeechGate(session, keep_text=False)
        async with asyncio.TaskGroup() as group:
            if pending is not None:
                queued = group.create_task(session.step(pending))
                await asyncio.sleep(0.10)
            kind = await gate.accept(1, "改成蓝色", speaker="user", final=True)
            if collecting(adapter.root):
                ex.log.emit(
                    "goal", goal="改成蓝色", plan_id=ex.plan, source="script_text"
                )
    require(
        kind == "correction" and session.owner == "paused", "correction not honored"
    )
    if not dialogue and case == "before":
        require(queued.result()["executed_count"] == 0, "red click sent")

    def confirm_release(phase):
        ok = not ex.held and adapter.released()
        ex.log.emit("release_check", phase=phase, released=ok)
        require(ok, "held input")

    confirm_release("stopped")
    await asyncio.sleep(pace + 0.15)
    await session.resume()
    rejected = await session.step(bind(Slice(0, "click", coords(RED)), old, ex.frame))
    require(rejected["status"] == "STALE_PLAN", "old request accepted")
    await check("resumed", original, True)
    if dialogue:
        await dialogue.say("confirm")
    await click(BLUE)
    await until(lambda im: state(im)["color"] == "blue", "updated material")
    await asyncio.sleep(0.4 + pace)
    await act("move", coords(AWAY))
    await check("finished", "blue", False)
    confirm_release("finished")


async def run(root, exe, case, pace=0, *, dialogue=None):
    require(
        case in ("before", "after") and platform.system() == "Linux",
        "Linux and a correction scenario required",
    )
    from adapters.blender_linux import isolated_blender

    (root / "frames").mkdir(parents=True)
    meta = {
        "episode_id": uuid4().hex,
        "task": "blender_color",
        "case": case,
        "seed": 0,
        "width": 1280,
        "height": 800,
        "platform": "Linux",
        "scale": 1,
        "clock": "monotonic_ms",
        "audio_tracks": [],
        "source": "fixture",
        "mode": "fixture",
        "adapter": "Xvfb+XTEST",
        "reset_scope": "fresh_home_factory_startup",
        "speech_source": "injected_transcript",
        **capture_tags(root),
    }
    if dialogue:
        meta.update(
            record_video=True,
            audio_tracks=["user", "agent"],
            speech_source="digital_wav",
            capture_profile="duplex/1",
        )
    (root / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
    trace = Trace(root)
    try:
        async with isolated_blender(
            exe, root, material=True, separate_capture=dialogue is not None
        ) as adapter:
            async with asyncio.timeout(45):
                while adapter.image().resize((80, 50)).getcolors(40) is not None:
                    await asyncio.sleep(0.2)
            await asyncio.sleep(0.35)
            session = Session(Executor(adapter, trace, policy=MATERIAL))
            try:
                from recorder.duplex_media import record

                capture = (
                    record(session, root, dialogue)
                    if dialogue
                    else Feed(adapter, trace, fps=6).record(root / "screen.mp4")
                )
                trace.emit("reset", scope=meta["reset_scope"], plan_id=1)
                async with capture:
                    await exercise(session, case, pace, dialogue)
            finally:
                await session.close()
    finally:
        trace.close()
    result = verify(root, case)
    print(json.dumps(result), flush=True)
    return result


async def main(batch, args):
    for case in ["before", "after"] if args.case == "all" else [args.case]:
        await run(batch / case, args.blender, case, 0.85 if args.showcase else 0.05)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--case", choices=("before", "after", "all"), default="all")
    parser.add_argument("--showcase", action="store_true")
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    with batch_dir(BASE, "blender_color", args.collect) as batch:
        asyncio.run(main(batch, args))
